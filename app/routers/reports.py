from datetime import UTC, date, datetime, time, timedelta

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import func, select

from app.deps import CurrentUser, DbSession, Today
from app.models import Batch, Medicine, MovementType, StockMovement
from app.schemas import ExpiringItem, StockItem, WastageReport
from app.services import inventory

router = APIRouter(prefix="/reports", tags=["reports"])


@router.get("/expiring", response_model=list[ExpiringItem])
def expiring(
    db: DbSession,
    _: CurrentUser,
    today: Today,
    days: int = Query(default=60, ge=0, le=730, description="Look-ahead window in days"),
    include_expired: bool = True,
):
    """Batches expiring within `days`, soonest first, with the money at risk."""
    query = (
        select(Batch, Medicine)
        .join(Medicine, Batch.medicine_id == Medicine.id)
        .where(
            Batch.is_disposed.is_(False),
            Batch.quantity > 0,
            Batch.expiry_date <= today + timedelta(days=days),
        )
        .order_by(Batch.expiry_date, Batch.id)
    )
    if not include_expired:
        query = query.where(Batch.expiry_date >= today)
    return [
        ExpiringItem(
            batch_id=b.id,
            batch_number=b.batch_number,
            medicine_id=m.id,
            medicine_name=f"{m.name} {m.strength} {m.form}",
            expiry_date=b.expiry_date,
            days_left=(b.expiry_date - today).days,
            quantity=b.quantity,
            value_cents=b.quantity * b.unit_cost_cents,
        )
        for b, m in db.execute(query)
    ]


@router.get("/stock", response_model=list[StockItem])
def stock_levels(db: DbSession, _: CurrentUser, today: Today):
    """Usable stock per active medicine with an ok / low / out status - a reorder list."""
    stock = inventory.on_hand_by_medicine(db, today)
    items = []
    for m in db.scalars(select(Medicine).where(Medicine.is_active.is_(True)).order_by(Medicine.name)):
        qty = stock.get(m.id, 0)
        state = "out" if qty == 0 else ("low" if inventory.is_low(qty, m.reorder_level) else "ok")
        items.append(
            StockItem(
                medicine_id=m.id,
                name=m.name,
                strength=m.strength,
                form=m.form,
                on_hand=qty,
                reorder_level=m.reorder_level,
                status=state,
            )
        )
    order = {"out": 0, "low": 1, "ok": 2}
    return sorted(items, key=lambda i: (order[i.status], i.name))


@router.get("/wastage", response_model=WastageReport)
def wastage(
    db: DbSession,
    _: CurrentUser,
    today: Today,
    start: date | None = None,
    end: date | None = None,
):
    """Units and money lost to disposed (expired/damaged/recalled) stock in a date range."""
    end = end or today
    start = start or end - timedelta(days=30)
    if start > end:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "start must be on or before end")
    start_dt = datetime.combine(start, time.min, tzinfo=UTC)
    end_dt = datetime.combine(end + timedelta(days=1), time.min, tzinfo=UTC)

    units = func.sum(-StockMovement.quantity_change)
    value = func.sum(-StockMovement.quantity_change * Batch.unit_cost_cents)
    rows = db.execute(
        select(Medicine.id, Medicine.name, Medicine.strength, units, value)
        .join(Batch, StockMovement.batch_id == Batch.id)
        .join(Medicine, Batch.medicine_id == Medicine.id)
        .where(
            StockMovement.movement_type == MovementType.DISPOSE,
            StockMovement.created_at >= start_dt,
            StockMovement.created_at < end_dt,
        )
        .group_by(Medicine.id, Medicine.name, Medicine.strength)
        .order_by(value.desc())
    ).all()

    by_medicine = [
        {"medicine_id": mid, "medicine": f"{name} {strength}", "units": int(u or 0), "value_cents": int(v or 0)}
        for mid, name, strength, u, v in rows
    ]
    return WastageReport(
        start=start,
        end=end,
        units_disposed=sum(r["units"] for r in by_medicine),
        value_lost_cents=sum(r["value_cents"] for r in by_medicine),
        by_medicine=by_medicine,
    )
