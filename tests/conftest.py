import os
from datetime import date, timedelta

# Configure before the app is imported. CI overrides DATABASE_URL to run against PostgreSQL.
os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ["ENABLE_SCHEDULER"] = "false"
os.environ["ALERT_WEBHOOK_URL"] = ""
os.environ["JWT_SECRET"] = "test-secret-that-is-at-least-32-bytes-long"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, engine  # noqa: E402
from app.deps import get_today  # noqa: E402
from app.main import app  # noqa: E402

TODAY = date(2026, 1, 15)


class Clock:
    """Controls what the API thinks "today" is, so tests can fast-forward time."""

    def __init__(self, today: date):
        self.today = today

    def advance(self, days: int) -> None:
        self.today += timedelta(days=days)


@pytest.fixture(autouse=True)
def db_schema():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture
def clock():
    c = Clock(TODAY)
    app.dependency_overrides[get_today] = lambda: c.today
    yield c
    app.dependency_overrides.pop(get_today, None)


@pytest.fixture
def client(clock):
    return TestClient(app)


def _register_and_login(client, email, password="password123", role=None, admin_headers=None):
    body = {"email": email, "full_name": email.split("@")[0], "password": password}
    if role:
        body["role"] = role
    r = client.post("/auth/register", json=body, headers=admin_headers or {})
    assert r.status_code == 201, r.text
    r = client.post("/auth/token", data={"username": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def admin(client):
    return _register_and_login(client, "admin@example.com")


@pytest.fixture
def pharmacist(client, admin):
    return _register_and_login(client, "pharm@example.com", role="pharmacist", admin_headers=admin)


@pytest.fixture
def viewer(client, admin):
    return _register_and_login(client, "viewer@example.com", role="viewer", admin_headers=admin)


@pytest.fixture
def make_medicine(client, pharmacist):
    def _make(name="Amoxicillin", strength="500 mg", form="capsule", reorder_level=20):
        r = client.post(
            "/medicines",
            json={"name": name, "strength": strength, "form": form, "reorder_level": reorder_level},
            headers=pharmacist,
        )
        assert r.status_code == 201, r.text
        return r.json()

    return _make


@pytest.fixture
def receive(client, pharmacist, clock):
    def _receive(medicine_id, batch_number, quantity, expires_in_days, unit_cost_cents=0):
        r = client.post(
            f"/medicines/{medicine_id}/batches",
            json={
                "batch_number": batch_number,
                "quantity": quantity,
                "expiry_date": (clock.today + timedelta(days=expires_in_days)).isoformat(),
                "unit_cost_cents": unit_cost_cents,
            },
            headers=pharmacist,
        )
        assert r.status_code == 201, r.text
        return r.json()

    return _receive
