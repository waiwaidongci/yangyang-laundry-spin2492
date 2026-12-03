"""End-to-end warranty settlement tests against a live PostgreSQL and Redis.

Set ``DATABASE_URL`` and ``REDIS_URL`` (and ``JWT_SECRET``) to a throwaway
instance before running. The demo seed creates the analyst/reviewer accounts.
"""
import itertools
import os
import threading
import uuid

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("JWT_SECRET", "test-secret-0123456789abcdef0123456789abcdef")
os.environ.setdefault("DEMO_PASSWORD", "Local-laundry-2026!")
os.environ.setdefault("SEED_DEMO", "true")

from src.app import app  # noqa: E402
from scripts.warranty_fixture import (  # noqa: E402
    CLAWBACK_CONTROL_REPAIR, REPAIRED, clawback_scenario, failed_scenario, scenario,
)


PASSWORD = "Local-laundry-2026!"
_counter = itertools.count()


def login(client, role):
    token = client.post("/api/auth/login", json={"username": role, "password": PASSWORD}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def observations(rows):
    return [
        {"id": f"{row['machine_id']}-{next(_counter)}", "machine_id": row["machine_id"],
         "observed_at": row["observed_at"].isoformat(), "rms_mm_s": row["rms_mm_s"],
         "amps": row["amps"], "spin_up_s": row["spin_up_s"], "load_kg": row["load_kg"]}
        for row in rows
    ]


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def env(client):
    from src.database import pool
    with pool.connection() as conn:
        conn.execute(
            "TRUNCATE warranty_revisions, warranty_receipts, warranty_settlements, "
            "warranty_repairs, warranty_observations"
        )
    yield client, login(client, "analyst"), login(client, "reviewer")


def dispatch(client, actor, rows, machine, amount=500000, threshold=0.10, repaired=REPAIRED):
    assert client.post("/api/warranty/observations", json={"observations": observations(rows)},
                       headers=actor).status_code == 201
    return client.post("/api/warranty/settlements", json={
        "machine_id": machine, "repaired_at": repaired.isoformat(),
        "amount_cents": amount, "parameters": {"min_improvement": threshold},
    }, headers=actor)


def test_fixed_machine_is_payable_and_pays_once(env):
    client, analyst, reviewer = env
    response = dispatch(client, analyst, scenario(), "washer-a")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["verdict"] == "pass" and body["state"] == "payable"
    assert body["payable_cents"] == 500000 and body["outstanding_cents"] == 500000
    key = f"pay-{uuid.uuid4()}"
    assert client.post(f"/api/warranty/settlements/{body['settlement_id']}/receipts",
                       json={"kind": "payment", "amount_cents": 500000, "receipt_key": key},
                       headers=reviewer).status_code == 201
    replay = client.post(f"/api/warranty/settlements/{body['settlement_id']}/receipts",
                         json={"kind": "payment", "amount_cents": 500000, "receipt_key": key},
                         headers=reviewer)
    assert replay.status_code == 201
    detail = client.get(f"/api/warranty/settlements/{body['settlement_id']}", headers=analyst).json()
    assert detail["outcome"]["net_paid_cents"] == 500000
    assert detail["outcome"]["outstanding_cents"] == 0
    assert detail["outcome"]["status"] == "paid"
    assert len(detail["receipts"]) == 1


def test_failed_repair_cannot_be_paid(env):
    client, analyst, reviewer = env
    body = dispatch(client, analyst, failed_scenario(), "washer-d").json()
    assert body["verdict"] == "fail" and body["state"] == "not_due"
    refused = client.post(f"/api/warranty/settlements/{body['settlement_id']}/receipts",
                          json={"kind": "payment", "amount_cents": 500000, "receipt_key": f"x-{uuid.uuid4()}"},
                          headers=reviewer)
    assert refused.status_code == 409


def test_late_control_repair_triggers_clawback(env):
    client, analyst, reviewer = env
    body = dispatch(client, analyst, clawback_scenario(), "washer-g").json()
    assert body["verdict"] == "pass"
    sid = body["settlement_id"]
    assert client.post(f"/api/warranty/settlements/{sid}/receipts",
                       json={"kind": "payment", "amount_cents": 500000, "receipt_key": f"p-{uuid.uuid4()}"},
                       headers=reviewer).status_code == 201
    assert client.get(f"/api/warranty/settlements/{sid}", headers=analyst).json()["outcome"]["status"] == "paid"
    late = client.post("/api/warranty/repairs", json={
        "machine_id": "washer-i", "repaired_at": CLAWBACK_CONTROL_REPAIR.isoformat(), "note": "补录维修",
    }, headers=analyst)
    assert late.status_code == 201 and sid in late.json()["affected_settlements_held"]
    detail = client.get(f"/api/warranty/settlements/{sid}", headers=analyst).json()
    assert detail["outcome"]["status"] == "clawback_due"
    assert detail["outcome"]["outstanding_cents"] == -500000
    assert detail["revisions"][-1]["trigger"] == "control_repair"
    claw = client.post(f"/api/warranty/settlements/{sid}/receipts",
                       json={"kind": "clawback", "amount_cents": 500000, "receipt_key": f"c-{uuid.uuid4()}"},
                       headers=reviewer)
    assert claw.status_code == 201
    assert client.get(f"/api/warranty/settlements/{sid}", headers=analyst).json()["outcome"]["outstanding_cents"] == 0


def test_receipt_replayed_concurrently_counts_once(env):
    client, analyst, reviewer = env
    client.post("/api/warranty/observations", json={"observations": observations(scenario())}, headers=analyst)
    body = client.post("/api/warranty/settlements", json={
        "machine_id": "washer-a", "repaired_at": REPAIRED.isoformat(), "amount_cents": 500000,
        "parameters": {"min_improvement": 0.10},
    }, headers=analyst).json()
    sid = body["settlement_id"]
    key = f"race-{uuid.uuid4()}"
    payload = {"kind": "payment", "amount_cents": 250000, "receipt_key": key}
    results = []

    def pay():
        results.append(client.post(f"/api/warranty/settlements/{sid}/receipts", json=payload, headers=reviewer).status_code)

    threads = [threading.Thread(target=pay) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == [201, 201]
    detail = client.get(f"/api/warranty/settlements/{sid}", headers=analyst).json()
    assert detail["outcome"]["net_paid_cents"] == 250000
    assert detail["outcome"]["outstanding_cents"] == detail["outcome"]["obligation_cents"] - 250000
    assert len(detail["receipts"]) == 1
