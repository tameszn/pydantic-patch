import pytest
from fastapi.testclient import TestClient

from api import store
from api.catalog import PRESETS
from api.main import app
from api.pipeline import run
from api.recover import recover

PRESET = {p["key"]: p for p in PRESETS}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", str(tmp_path / "runs.db"))
    return TestClient(app)


def body(key, **extra):
    p = PRESET[key]
    return {"schema_name": p["schema_name"], "payload": p["payload"], **extra}


def test_cut_off_number_is_never_trusted():
    assert recover('{"a": 1, "b": 12') == ({"a": 1}, ["b"])


def test_brackets_inside_strings_are_ignored():
    data, lost = recover('{"a": "}]", "b": ["x", "y')
    assert (data, lost) == ({"a": "}]", "b": ["x"]}, ["b.1+"])


def test_complete_json_is_not_recovered():
    assert recover('{"a": [1, 2]}') is None


def test_cut_off_stream_is_partial_then_passes_with_the_rest(client):
    first = client.post("/ingest", json=body("truncated"))
    assert first.status_code == 202
    out = first.json()
    assert out["lost"] == ["items.2"]
    assert {"items.0", "items.1", "customer"} <= set(out["intact"])
    full = client.post("/ingest", json=body("truncated", continuation=PRESET["truncated"]["continuation"]))
    assert full.status_code == 200
    assert len(full.json()["data"]["items"]) == 3


def test_drift_is_remapped_without_inventing_values(client):
    out = client.post("/ingest", json=body("drift")).json()
    assert out["status"] == "passed"
    assert out["data"]["customer"] == {"id": 77, "name": "Ravi Kumar", "email": "ravi@example.com"}
    assert out["data"]["items"][0] == {"sku": "KB-1", "qty": 2, "price": 1499.0}
    assert out["resolution"] == "tier3"  # synonyms and number words need the larger tier


def test_missing_fact_goes_to_dead_letter(client):
    res = client.post("/ingest", json=body("dlq"))
    assert res.status_code == 422
    assert res.json()["stop_reason"] == "missing_value"
    assert res.json()["data"] is None


def test_model_mapping_cannot_write_values():
    class Liar:
        def complete(self, model, messages):
            return '{"payment_id": "account_id", "nope": "account_id", "account_id": "ACC-1"}'

    payload = '{"payment_id":"P","amount":1,"paid_on":"2026-01-01","x":"y"}'
    out = run("Payment", payload, caller=Liar())
    assert out["status"] == "quarantined"
    assert out["changes"] == []


def test_history_stats_replay_and_session_isolation(client):
    assert client.get("/stats").json()["total"] == 0
    first = client.post("/ingest", json=body("dlq")).json()
    again = client.post(f"/runs/{first['id']}/replay")
    assert again.status_code == 422
    assert client.get("/runs").json()[0]["replay_of"] == first["id"]
    assert client.get("/stats").json()["total"] == 2
    other = {"X-Session": "someone-else"}
    assert client.get("/runs", headers=other).json() == []
    assert client.post(f"/runs/{first['id']}/replay", headers=other).status_code == 404


def test_live_mode_is_off_by_default(client, monkeypatch):
    monkeypatch.delenv("ALLOW_LIVE", raising=False)
    assert client.post("/ingest", json=body("dlq", mode="live")).status_code == 400
