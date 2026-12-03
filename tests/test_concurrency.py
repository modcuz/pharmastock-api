"""Two pharmacists dispensing the same medicine at the same moment must never oversell.

Row locking (SELECT ... FOR UPDATE) only exists on real databases, so this test runs
against PostgreSQL in CI and is skipped on the default in-memory SQLite.
"""

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest

from app.database import SessionLocal, engine
from app.errors import InsufficientStockError
from app.models import Medicine, Role, User
from app.schemas import BatchCreate
from app.services import inventory

pytestmark = pytest.mark.skipif(engine.dialect.name != "postgresql", reason="needs PostgreSQL row locks")

TODAY = date(2026, 1, 15)


def test_concurrent_dispensing_never_oversells():
    with SessionLocal() as db:
        user = User(email="p@example.com", full_name="P", hashed_password="x", role=Role.PHARMACIST)
        med = Medicine(name="Insulin", form="injection", strength="100 IU/ml", reorder_level=0)
        db.add_all([user, med])
        db.commit()
        inventory.receive_batch(
            db, med.id, BatchCreate(batch_number="B1", quantity=10, expiry_date=date(2027, 1, 1)), user, TODAY
        )
        user_id, med_id = user.id, med.id

    barrier = threading.Barrier(8)

    def attempt(_):
        with SessionLocal() as db:
            u = db.get(User, user_id)
            barrier.wait()
            try:
                inventory.dispense(db, med_id, 3, u, TODAY)
                return True
            except InsufficientStockError:
                return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(attempt, range(8)))

    assert results.count(True) == 3  # 3 x 3 = 9 of 10 units
    with SessionLocal() as db:
        assert inventory.on_hand(db, med_id, TODAY) == 1
