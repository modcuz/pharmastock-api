"""Core stock logic: receiving, dispensing (FEFO), adjustments and disposal.

Every quantity change writes a StockMovement row, so the full history of a batch
can always be reconstructed for audits.
"""

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.errors import ConflictError, InsufficientStockError, InvalidOperationError, NotFoundError
from app.models import Batch, Medicine, MovementType, StockMovement, User
from app.schemas import Allocation, BatchCreate, DispenseResult


def _usable(medicine_id: int, today: date):
    """Batches that can be dispensed: not disposed, not expired, with stock left."""
    return (
        Batch.medicine_id == medicine_id,
        Batch.is_disposed.is_(False),
        Batch.quantity > 0,
        Batch.expiry_date >= today,
    )


def get_medicine(db: Session, medicine_id: int) -> Medicine:
    medicine = db.get(Medicine, medicine_id)
    if medicine is None:
        raise NotFoundError(f"Medicine {medicine_id} not found")
    return medicine


def get_batch(db: Session, batch_id: int) -> Batch:
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise NotFoundError(f"Batch {batch_id} not found")
    return batch


def on_hand(db: Session, medicine_id: int, today: date) -> int:
    total = db.scalar(select(func.coalesce(func.sum(Batch.quantity), 0)).where(*_usable(medicine_id, today)))
    return int(total or 0)


def on_hand_by_medicine(db: Session, today: date) -> dict[int, int]:
    rows = db.execute(
        select(Batch.medicine_id, func.sum(Batch.quantity))
        .where(Batch.is_disposed.is_(False), Batch.quantity > 0, Batch.expiry_date >= today)
        .group_by(Batch.medicine_id)
    ).all()
    return {medicine_id: int(total) for medicine_id, total in rows}


def is_low(on_hand_qty: int, reorder_level: int) -> bool:
    return reorder_level > 0 and on_hand_qty <= reorder_level


def receive_batch(db: Session, medicine_id: int, data: BatchCreate, user: User, today: date) -> Batch:
    medicine = get_medicine(db, medicine_id)
    if not medicine.is_active:
        raise InvalidOperationError("Cannot receive stock for an inactive medicine")
    if data.expiry_date < today:
        raise InvalidOperationError("Cannot receive a batch that has already expired")

    batch = Batch(
        medicine_id=medicine_id,
        batch_number=data.batch_number,
        expiry_date=data.expiry_date,
        quantity=data.quantity,
        initial_quantity=data.quantity,
        unit_cost_cents=data.unit_cost_cents,
        supplier=data.supplier,
    )
    db.add(batch)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(f"Batch '{data.batch_number}' already exists for this medicine") from exc

    db.add(
        StockMovement(
            batch_id=batch.id,
            movement_type=MovementType.RECEIVE,
            quantity_change=data.quantity,
            reason=f"Received from {data.supplier}" if data.supplier else "Received",
            user_id=user.id,
        )
    )
    db.commit()
    return batch


def dispense(
    db: Session, medicine_id: int, quantity: int, user: User, today: date, reason: str | None = None
) -> DispenseResult:
    """Dispense using First-Expiry-First-Out so the oldest usable stock leaves the shelf first.

    Batch rows are locked (SELECT ... FOR UPDATE on PostgreSQL) so two pharmacists
    dispensing the same medicine at once can never oversell a batch.
    """
    medicine = get_medicine(db, medicine_id)
    if not medicine.is_active:
        raise InvalidOperationError("Cannot dispense an inactive medicine")

    batches = db.scalars(
        select(Batch).where(*_usable(medicine_id, today)).order_by(Batch.expiry_date, Batch.id).with_for_update()
    ).all()

    available = sum(b.quantity for b in batches)
    if available < quantity:
        db.rollback()
        raise InsufficientStockError(
            f"Only {available} {medicine.unit}(s) of {medicine.name} available",
            available=available,
            requested=quantity,
        )

    allocations: list[Allocation] = []
    remaining = quantity
    for batch in batches:
        if remaining == 0:
            break
        take = min(batch.quantity, remaining)
        batch.quantity -= take
        remaining -= take
        db.add(
            StockMovement(
                batch_id=batch.id,
                movement_type=MovementType.DISPENSE,
                quantity_change=-take,
                reason=reason,
                user_id=user.id,
            )
        )
        allocations.append(
            Allocation(batch_id=batch.id, batch_number=batch.batch_number, expiry_date=batch.expiry_date, quantity=take)
        )

    db.commit()
    return DispenseResult(
        medicine_id=medicine_id,
        quantity=quantity,
        allocations=allocations,
        remaining_on_hand=available - quantity,
    )


def adjust_batch(db: Session, batch_id: int, quantity_change: int, reason: str, user: User) -> Batch:
    """Correct a batch after a physical stock count (breakage, miscount, found stock)."""
    batch = db.scalars(select(Batch).where(Batch.id == batch_id).with_for_update()).first()
    if batch is None:
        raise NotFoundError(f"Batch {batch_id} not found")
    if batch.is_disposed:
        raise InvalidOperationError("Cannot adjust a disposed batch")
    new_quantity = batch.quantity + quantity_change
    if new_quantity < 0:
        db.rollback()
        raise InvalidOperationError(
            f"Adjustment would make quantity negative (current {batch.quantity})", current=batch.quantity
        )
    batch.quantity = new_quantity
    db.add(
        StockMovement(
            batch_id=batch.id,
            movement_type=MovementType.ADJUST,
            quantity_change=quantity_change,
            reason=reason,
            user_id=user.id,
        )
    )
    db.commit()
    return batch


def dispose_batch(db: Session, batch_id: int, reason: str, user: User) -> Batch:
    """Remove a whole batch from stock (expired, recalled, damaged)."""
    batch = db.scalars(select(Batch).where(Batch.id == batch_id).with_for_update()).first()
    if batch is None:
        raise NotFoundError(f"Batch {batch_id} not found")
    if batch.is_disposed:
        raise ConflictError("Batch is already disposed")
    removed = batch.quantity
    batch.quantity = 0
    batch.is_disposed = True
    db.add(
        StockMovement(
            batch_id=batch.id,
            movement_type=MovementType.DISPOSE,
            quantity_change=-removed,
            reason=reason,
            user_id=user.id,
        )
    )
    db.commit()
    return batch
