from fastapi import APIRouter
from sqlalchemy import select

from app.deps import CurrentUser, DbSession, StaffUser, Today
from app.models import StockMovement
from app.schemas import AdjustRequest, BatchOut, DispenseRequest, DispenseResult, DisposeRequest, MovementOut
from app.services import alerts, inventory

router = APIRouter(tags=["stock"])


@router.post("/dispense", response_model=DispenseResult)
def dispense(data: DispenseRequest, db: DbSession, user: StaffUser, today: Today):
    """Dispense a medicine. Stock is taken from the batch that expires first (FEFO)."""
    result = inventory.dispense(db, data.medicine_id, data.quantity, user, today, data.reason)
    alerts.scan(db, today, medicine_id=data.medicine_id)
    return result


@router.post("/batches/{batch_id}/adjust", response_model=BatchOut)
def adjust_batch(batch_id: int, data: AdjustRequest, db: DbSession, user: StaffUser, today: Today):
    """Correct a batch quantity after a physical count (breakage, miscount...)."""
    batch = inventory.adjust_batch(db, batch_id, data.quantity_change, data.reason, user)
    alerts.scan(db, today, medicine_id=batch.medicine_id)
    return batch


@router.post("/batches/{batch_id}/dispose", response_model=BatchOut)
def dispose_batch(batch_id: int, data: DisposeRequest, db: DbSession, user: StaffUser, today: Today):
    """Remove an expired, recalled or damaged batch from stock."""
    batch = inventory.dispose_batch(db, batch_id, data.reason, user)
    alerts.scan(db, today, medicine_id=batch.medicine_id)
    return batch


@router.get("/batches/{batch_id}/movements", response_model=list[MovementOut])
def batch_movements(batch_id: int, db: DbSession, _: CurrentUser):
    """Full audit trail of a batch."""
    inventory.get_batch(db, batch_id)
    return db.scalars(select(StockMovement).where(StockMovement.batch_id == batch_id).order_by(StockMovement.id)).all()
