from typing import Literal

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select

from app.deps import CurrentUser, DbSession, StaffUser, Today
from app.models import Alert, AlertType, utcnow
from app.schemas import AlertOut, ScanResult
from app.services import alerts as alert_service

router = APIRouter(prefix="/alerts", tags=["alerts"])


@router.get("", response_model=list[AlertOut])
def list_alerts(
    db: DbSession,
    _: CurrentUser,
    status_filter: Literal["open", "resolved", "all"] = Query(default="open", alias="status"),
    alert_type: AlertType | None = Query(default=None, alias="type"),
    medicine_id: int | None = None,
):
    query = select(Alert).order_by(Alert.created_at.desc(), Alert.id.desc())
    if status_filter == "open":
        query = query.where(Alert.resolved_at.is_(None))
    elif status_filter == "resolved":
        query = query.where(Alert.resolved_at.is_not(None))
    if alert_type is not None:
        query = query.where(Alert.alert_type == alert_type)
    if medicine_id is not None:
        query = query.where(Alert.medicine_id == medicine_id)
    return db.scalars(query).all()


@router.post("/scan", response_model=ScanResult)
def run_scan(db: DbSession, _: StaffUser, today: Today):
    """Run the alert scan now (it also runs automatically on a schedule)."""
    return ScanResult(new_alerts=alert_service.scan(db, today))


@router.post("/{alert_id}/resolve", response_model=AlertOut)
def resolve_alert(alert_id: int, db: DbSession, _: StaffUser):
    """Acknowledge an alert manually. It reopens on the next scan if the problem persists."""
    alert = db.get(Alert, alert_id)
    if alert is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Alert {alert_id} not found")
    if alert.resolved_at is None:
        alert.resolved_at = utcnow()
        db.commit()
    return alert
