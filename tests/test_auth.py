def test_first_user_becomes_admin(client):
    r = client.post(
        "/auth/register",
        json={"email": "Owner@Example.com", "full_name": "Owner", "password": "password123", "role": "viewer"},
    )
    assert r.status_code == 201
    assert r.json()["role"] == "admin"
    assert r.json()["email"] == "owner@example.com"


def test_only_admin_can_register_more_users(client, admin, viewer):
    body = {"email": "new@example.com", "full_name": "New", "password": "password123"}
    assert client.post("/auth/register", json=body).status_code == 403
    assert client.post("/auth/register", json=body, headers=viewer).status_code == 403
    assert client.post("/auth/register", json=body, headers=admin).status_code == 201
    assert client.post("/auth/register", json=body, headers=admin).status_code == 409


def test_login_and_me(client, admin):
    r = client.get("/auth/me", headers=admin)
    assert r.status_code == 200
    assert r.json()["email"] == "admin@example.com"


def test_wrong_password_and_bad_token(client, admin):
    r = client.post("/auth/token", data={"username": "admin@example.com", "password": "nope-nope"})
    assert r.status_code == 401
    assert client.get("/auth/me", headers={"Authorization": "Bearer garbage"}).status_code == 401
    assert client.get("/medicines").status_code == 401


def test_viewer_cannot_change_stock(client, viewer, make_medicine):
    med = make_medicine()
    r = client.post(
        f"/medicines/{med['id']}/batches",
        json={"batch_number": "B1", "quantity": 5, "expiry_date": "2027-01-01"},
        headers=viewer,
    )
    assert r.status_code == 403
    assert client.post("/dispense", json={"medicine_id": med["id"], "quantity": 1}, headers=viewer).status_code == 403
    # ...but can read
    assert client.get("/medicines", headers=viewer).status_code == 200
