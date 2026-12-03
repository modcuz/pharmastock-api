"""Alert engine: low stock, expiring soon and expired batches.

`scan()` is idempotent: it opens an alert only if an identical open one doesn't
exist, and resolves alerts whose condition no longer holds. It runs on a
schedule and right after every stock change.
"""

import logging
from datetime import date, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Alert, AlertType, Batch, Medicine, utcnow
from app.services.inventory import is_low, on_hand_by_medicine

logger = logging.getLogger(__name__)


def _open_alerts(db: Session, medicine_id: int | None) -> dict[tuple, Alert]:
    query = select(Alert).where(Alert.resolved_at.is_(None))
    if medicine_id is not None:
        query = query.where(Alert.medicine_id == medicine_id)
    return {(a.alert_type, a.medicine_id, a.batch_id): a for a in db.scalars(query)}


def scan(
    db: Session,
    today: date,
    medicine_id: int | None = None,
    warning_days: int | None = None,
    notify_new: bool = True,
) -> list[Alert]:
    warning_days = settings.expiry_warning_days if warning_days is None else warning_days
    warning_cutoff = today + timedelta(days=warning_days)

    existing = _open_alerts(db, medicine_id)
    wanted: dict[tuple, str] = {}

    # Batch-level alerts.
    batch_query = (
        select(Batch, Medicine)
        .join(Medicine, Batch.medicine_id == Medicine.id)
        .where(Batch.is_disposed.is_(False), Batch.quantity > 0)
    )
    if medicine_id is not None:
        batch_query = batch_query.where(Batch.medicine_id == medicine_id)

    for batch, medicine in db.execute(batch_query):
        label = f"{medicine.name} {medicine.strength} batch {batch.batch_number}"
        if batch.expiry_date < today:
            wanted[(AlertType.EXPIRED, medicine.id, batch.id)] = (
                f"{label} expired on {batch.expiry_date.isoformat()} - {batch.quantity} {medicine.unit}(s) "
                "must be removed from the shelf"
            )
        elif batch.expiry_date <= warning_cutoff:
            days_left = (batch.expiry_date - today).days
            wanted[(AlertType.EXPIRING_SOON, medicine.id, batch.id)] = (
                f"{label} expires in {days_left} day(s) ({batch.expiry_date.isoformat()}) - "
                f"{batch.quantity} {medicine.unit}(s) left"
            )

    # Medicine-level low-stock alerts.
    stock = on_hand_by_medicine(db, today)
    med_query = select(Medicine).where(Medicine.is_active.is_(True))
    if medicine_id is not None:
        med_query = med_query.where(Medicine.id == medicine_id)
    for medicine in db.scalars(med_query):
        qty = stock.get(medicine.id, 0)
        if is_low(qty, medicine.reorder_level):
            wanted[(AlertType.LOW_STOCK, medicine.id, None)] = (
                f"{medicine.name} {medicine.strength} is low: {qty} {medicine.unit}(s) on hand "
                f"(reorder level {medicine.reorder_level})"
            )

    # Resolve alerts whose condition has cleared.
    now = utcnow()
    for key, alert in existing.items():
        if key not in wanted:
            alert.resolved_at = now

    # Open new alerts.
    new_alerts: list[Alert] = []
    for (alert_type, med_id, batch_id), message in wanted.items():
        current = existing.get((alert_type, med_id, batch_id))
        if current is not None:
            current.message = message  # keep quantities / days-left up to date
            continue
        alert = Alert(alert_type=alert_type, medicine_id=med_id, batch_id=batch_id, message=message)
        db.add(alert)
        new_alerts.append(alert)

    db.commit()
    if notify_new and new_alerts:
        notify(new_alerts)
    return new_alerts


def notify(alerts: list[Alert]) -> None:
    """Send new alerts to a chat webhook (Slack/Teams/Discord-compatible `text` payload)."""
    if not settings.alert_webhook_url:
        return
    text = "\n".join(f"[{a.alert_type.value.upper()}] {a.message}" for a in alerts)
    try:
        httpx.post(settings.alert_webhook_url, json={"text": text, "content": text}, timeout=5)
    except httpx.HTTPError:
        logger.exception("Failed to deliver %d alert(s) to webhook", len(alerts))
