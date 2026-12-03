def _open(client, headers, **params):
    return client.get("/alerts", params={"status": "open", **params}, headers=headers).json()


def test_low_stock_alert_opens_and_resolves(client, pharmacist, make_medicine, receive):
    med = make_medicine(reorder_level=20)
    # No stock yet -> low.
    assert [a["alert_type"] for a in _open(client, pharmacist)] == ["low_stock"]

    receive(med["id"], "B1", 100, 365)
    assert _open(client, pharmacist) == []

    client.post("/dispense", json={"medicine_id": med["id"], "quantity": 85}, headers=pharmacist)
    alerts = _open(client, pharmacist)
    assert len(alerts) == 1
    assert alerts[0]["alert_type"] == "low_stock"
    assert "15 unit(s) on hand" in alerts[0]["message"]

    r = client.get("/medicines", params={"low_stock_only": True}, headers=pharmacist)
    assert [m["id"] for m in r.json()] == [med["id"]]


def test_scan_is_idempotent(client, pharmacist, make_medicine, receive):
    med = make_medicine(reorder_level=0)
    receive(med["id"], "B1", 10, 30)  # inside the 60-day warning window
    first = _open(client, pharmacist)
    assert [a["alert_type"] for a in first] == ["expiring_soon"]

    r = client.post("/alerts/scan", headers=pharmacist)
    assert r.json()["new_alerts"] == []
    assert len(_open(client, pharmacist)) == 1

    # The open alert's message tracks the current quantity.
    client.post("/dispense", json={"medicine_id": med["id"], "quantity": 4}, headers=pharmacist)
    alerts = _open(client, pharmacist)
    assert alerts[0]["id"] == first[0]["id"]
    assert "6 unit(s) left" in alerts[0]["message"]


def test_expiring_becomes_expired_then_disposal_clears_it(client, pharmacist, make_medicine, receive, clock):
    med = make_medicine(reorder_level=0)
    b = receive(med["id"], "B1", 40, 5, unit_cost_cents=250)
    assert [a["alert_type"] for a in _open(client, pharmacist)] == ["expiring_soon"]

    clock.advance(6)
    new = client.post("/alerts/scan", headers=pharmacist).json()["new_alerts"]
    assert [a["alert_type"] for a in new] == ["expired"]
    assert [a["alert_type"] for a in _open(client, pharmacist)] == ["expired"]

    r = client.post(f"/batches/{b['id']}/dispose", json={"reason": "Expired - destroyed"}, headers=pharmacist)
    assert r.status_code == 200 and r.json()["is_disposed"] is True
    assert _open(client, pharmacist) == []

    # Disposing twice is a conflict.
    assert client.post(f"/batches/{b['id']}/dispose", json={"reason": "again"}, headers=pharmacist).status_code == 409

    report = client.get(
        "/reports/wastage", params={"start": "2000-01-01", "end": "2099-12-31"}, headers=pharmacist
    ).json()
    assert report["units_disposed"] == 40
    assert report["value_lost_cents"] == 40 * 250


def test_manual_resolve_reopens_if_problem_persists(client, pharmacist, make_medicine):
    make_medicine(reorder_level=10)
    alert = _open(client, pharmacist)[0]
    r = client.post(f"/alerts/{alert['id']}/resolve", headers=pharmacist)
    assert r.json()["resolved_at"] is not None
    assert _open(client, pharmacist) == []

    new = client.post("/alerts/scan", headers=pharmacist).json()["new_alerts"]
    assert [a["alert_type"] for a in new] == ["low_stock"]


def test_expiring_report(client, pharmacist, make_medicine, receive):
    med = make_medicine(reorder_level=0)
    receive(med["id"], "SOON", 10, 20, unit_cost_cents=100)
    receive(med["id"], "LATER", 5, 90, unit_cost_cents=100)
    receive(med["id"], "FAR", 5, 400)

    r = client.get("/reports/expiring", params={"days": 100}, headers=pharmacist).json()
    assert [(i["batch_number"], i["days_left"], i["value_cents"]) for i in r] == [
        ("SOON", 20, 1000),
        ("LATER", 90, 500),
    ]


def test_stock_report_orders_by_urgency(client, pharmacist, make_medicine, receive):
    a = make_medicine("Amlodipine", "5 mg", form="tablet", reorder_level=30)
    b = make_medicine("Metformin", "500 mg", form="tablet", reorder_level=30)
    make_medicine("Zinc", "20 mg", form="tablet", reorder_level=30)
    receive(a["id"], "A1", 200, 300)
    receive(b["id"], "M1", 10, 300)

    r = client.get("/reports/stock", headers=pharmacist).json()
    assert [(i["name"], i["status"]) for i in r] == [("Zinc", "out"), ("Metformin", "low"), ("Amlodipine", "ok")]
