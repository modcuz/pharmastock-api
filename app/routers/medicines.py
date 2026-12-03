from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

from app.deps import AdminUser, CurrentUser, DbSession, StaffUser, Today
from app.models import Batch, Medicine
from app.schemas import BatchCreate, BatchOut, MedicineCreate, MedicineOut, MedicineUpdate
from app.services import alerts, inventory

router = APIRouter(prefix="/medicines", tags=["medicines"])


def _to_out(medicine: Medicine, qty: int) -> MedicineOut:
    out = MedicineOut.model_validate(medicine)
    out.on_hand = qty
    out.is_low_stock = inventory.is_low(qty, medicine.reorder_level)
    return out


@router.post("", response_model=MedicineOut, status_code=status.HTTP_201_CREATED)
def create_medicine(data: MedicineCreate, db: DbSession, _: StaffUser, today: Today):
    medicine = Medicine(**data.model_dump())
    db.add(medicine)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "A medicine with this name, form and strength already exists"
        ) from exc
    alerts.scan(db, today, medicine_id=medicine.id)
    return _to_out(medicine, 0)


@router.get("", response_model=list[MedicineOut])
def list_medicines(
    db: DbSession,
    _: CurrentUser,
    today: Today,
    q: str | None = Query(default=None, description="Search by brand or generic name"),
    low_stock_only: bool = False,
    include_inactive: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    query = select(Medicine).order_by(Medicine.name)
    if not include_inactive:
        query = query.where(Medicine.is_active.is_(True))
    if q:
        pattern = f"%{q.lower()}%"
        query = query.where(or_(Medicine.name.ilike(pattern), Medicine.generic_name.ilike(pattern)))
    stock = inventory.on_hand_by_medicine(db, today)
    results = [_to_out(m, stock.get(m.id, 0)) for m in db.scalars(query)]
    if low_stock_only:
        results = [m for m in results if m.is_low_stock]
    return results[offset : offset + limit]


@router.get("/{medicine_id}", response_model=MedicineOut)
def get_medicine(medicine_id: int, db: DbSession, _: CurrentUser, today: Today):
    medicine = inventory.get_medicine(db, medicine_id)
    return _to_out(medicine, inventory.on_hand(db, medicine_id, today))


@router.patch("/{medicine_id}", response_model=MedicineOut)
def update_medicine(medicine_id: int, data: MedicineUpdate, db: DbSession, _: StaffUser, today: Today):
    medicine = inventory.get_medicine(db, medicine_id)
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(medicine, field, value)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "A medicine with this name, form and strength already exists"
        ) from exc
    alerts.scan(db, today, medicine_id=medicine_id)  # reorder level may have changed
    return _to_out(medicine, inventory.on_hand(db, medicine_id, today))


@router.delete("/{medicine_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_medicine(medicine_id: int, db: DbSession, _: AdminUser, today: Today):
    """Soft-delete: history is kept for audits, but the medicine can't be stocked or dispensed."""
    medicine = inventory.get_medicine(db, medicine_id)
    medicine.is_active = False
    db.commit()
    alerts.scan(db, today, medicine_id=medicine_id)


@router.post("/{medicine_id}/batches", response_model=BatchOut, status_code=status.HTTP_201_CREATED)
def receive_batch(medicine_id: int, data: BatchCreate, db: DbSession, user: StaffUser, today: Today):
    """Record a delivery of stock from a supplier."""
    batch = inventory.receive_batch(db, medicine_id, data, user, today)
    alerts.scan(db, today, medicine_id=medicine_id)
    return batch


@router.get("/{medicine_id}/batches", response_model=list[BatchOut])
def list_batches(medicine_id: int, db: DbSession, _: CurrentUser, include_empty: bool = False):
    inventory.get_medicine(db, medicine_id)
    query = select(Batch).where(Batch.medicine_id == medicine_id).order_by(Batch.expiry_date, Batch.id)
    if not include_empty:
        query = query.where(Batch.quantity > 0, Batch.is_disposed.is_(False))
    return db.scalars(query).all()
