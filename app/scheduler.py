import logging
from datetime import date, datetime

from apscheduler.schedulers.background import BackgroundScheduler

from app.config import settings
from app.database import SessionLocal
from app.services import alerts

logger = logging.getLogger(__name__)


def run_alert_scan() -> None:
    with SessionLocal() as db:
        new = alerts.scan(db, today=date.today())
        logger.info("Alert scan finished: %d new alert(s)", len(new))


def start_scheduler() -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone="UTC")
    scheduler.add_job(
        run_alert_scan,
        "interval",
        minutes=settings.alert_scan_interval_minutes,
        next_run_time=datetime.now(),  # also run once at startup
        id="alert-scan",
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    return scheduler
