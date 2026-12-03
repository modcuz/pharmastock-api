def test_create_and_search_medicine(client, pharmacist, make_medicine):
    make_medicine("Amoxicillin", "500 mg")
    make_medicine("Paracetamol", "500 mg", form="tablet")
    r = client.get("/medicines", params={"q": "para"}, headers=pharmacist)
    assert [m["name"] for m in r.json()] == ["Paracetamol"]


def test_duplicate_medicine_conflict(client, pharmacist, make_medicine):
    make_medicine()
    r = client.post(
        "/medicines",
        json={"name": "Amoxicillin", "strength": "500 mg", "form": "capsule"},
        headers=pharmacist,
    )
    assert r.status_code == 409


def test_receive_batch_updates_on_hand(client, pharmacist, make_medicine, receive):
    med = make_medicine()
    receive(med["id"], "B1", 100, 365)
    receive(med["id"], "B2", 50, 200)
    r = client.get(f"/medicines/{med['id']}", headers=pharmacist)
    assert r.json()["on_hand"] == 150
    assert r.json()["is_low_stock"] is False


def test_cannot_receive_expired_or_duplicate_batch(client, pharmacist, make_medicine, receive):
    med = make_medicine()
    r = client.post(
        f"/medicines/{med['id']}/batches",
        json={"batch_number": "OLD", "quantity": 10, "expiry_date": "2020-01-01"},
        headers=pharmacist,
    )
    assert r.status_code == 400
    receive(med["id"], "B1", 10, 100)
    r = client.post(
        f"/medicines/{med['id']}/batches",
        json={"batch_number": "B1", "quantity": 10, "expiry_date": "2027-06-01"},
        headers=pharmacist,
    )
    assert r.status_code == 409


def test_dispense_uses_first_expiry_first_out(client, pharmacist, make_medicine, receive):
    med = make_medicine(reorder_level=0)
    late = receive(med["id"], "LATE", 100, 300)
    early = receive(med["id"], "EARLY", 30, 40)
    mid = receive(med["id"], "MID", 20, 120)

    r = client.post("/dispense", json={"medicine_id": med["id"], "quantity": 45}, headers=pharmacist)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [(a["batch_number"], a["quantity"]) for a in body["allocations"]] == [("EARLY", 30), ("MID", 15)]
    assert body["remaining_on_hand"] == 105

    batches = {b["id"]: b for b in client.get(f"/medicines/{med['id']}/batches", headers=pharmacist).json()}
    assert early["id"] not in batches  # emptied
    assert batches[mid["id"]]["quantity"] == 5
    assert batches[late["id"]]["quantity"] == 100


def test_dispense_skips_expired_batches(client, pharmacist, make_medicine, receive, clock):
    med = make_medicine(reorder_level=0)
    receive(med["id"], "SHORT", 50, 10)
    receive(med["id"], "LONG", 20, 300)
    clock.advance(11)  # SHORT is now expired

    r = client.post("/dispense", json={"medicine_id": med["id"], "quantity": 25}, headers=pharmacist)
    assert r.status_code == 409
    assert r.json()["available"] == 20

    r = client.post("/dispense", json={"medicine_id": med["id"], "quantity": 20}, headers=pharmacist)
    assert r.status_code == 200
    assert [a["batch_number"] for a in r.json()["allocations"]] == ["LONG"]


def test_insufficient_stock_changes_nothing(client, pharmacist, make_medicine, receive):
    med = make_medicine()
    b = receive(med["id"], "B1", 10, 100)
    r = client.post("/dispense", json={"medicine_id": med["id"], "quantity": 11}, headers=pharmacist)
    assert r.status_code == 409
    assert r.json() == {"detail": "Only 10 unit(s) of Amoxicillin available", "available": 10, "requested": 11}
    movements = client.get(f"/batches/{b['id']}/movements", headers=pharmacist).json()
    assert [m["movement_type"] for m in movements] == ["receive"]


def test_adjust_and_audit_trail(client, pharmacist, make_medicine, receive):
    med = make_medicine()
    b = receive(med["id"], "B1", 10, 100)
    r = client.post(
        f"/batches/{b['id']}/adjust", json={"quantity_change": -3, "reason": "Broken bottles"}, headers=pharmacist
    )
    assert r.status_code == 200 and r.json()["quantity"] == 7

    r = client.post(f"/batches/{b['id']}/adjust", json={"quantity_change": -8, "reason": "Count"}, headers=pharmacist)
    assert r.status_code == 400

    client.post("/dispense", json={"medicine_id": med["id"], "quantity": 2, "reason": "Rx 991"}, headers=pharmacist)
    movements = client.get(f"/batches/{b['id']}/movements", headers=pharmacist).json()
    assert [(m["movement_type"], m["quantity_change"]) for m in movements] == [
        ("receive", 10),
        ("adjust", -3),
        ("dispense", -2),
    ]
    assert sum(m["quantity_change"] for m in movements) == 5


def test_inactive_medicine_cannot_be_dispensed(client, admin, pharmacist, make_medicine, receive):
    med = make_medicine()
    receive(med["id"], "B1", 10, 100)
    assert client.delete(f"/medicines/{med['id']}", headers=pharmacist).status_code == 403
    assert client.delete(f"/medicines/{med['id']}", headers=admin).status_code == 204
    r = client.post("/dispense", json={"medicine_id": med["id"], "quantity": 1}, headers=pharmacist)
    assert r.status_code == 400


def test_unknown_ids_return_404(client, pharmacist):
    assert client.get("/medicines/999", headers=pharmacist).status_code == 404
    assert client.post("/dispense", json={"medicine_id": 999, "quantity": 1}, headers=pharmacist).status_code == 404
    assert client.post("/batches/999/dispose", json={"reason": "gone"}, headers=pharmacist).status_code == 404
