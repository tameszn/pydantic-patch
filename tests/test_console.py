from datetime import date
from pathlib import Path
from typing import Literal

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from api import store
from api.catalog import PRESETS
from api.main import app
from api.pipeline import run
from api.recover import recover

PRESET = {p["key"]: p for p in PRESETS}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", str(tmp_path / "runs.db"))
    return TestClient(app, headers={"X-Session": "me"})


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


def test_live_without_a_key_falls_back_to_mock(client, monkeypatch):
    monkeypatch.delenv("ALLOW_LIVE", raising=False)
    out = client.post("/ingest", json=body("dlq", mode="live")).json()
    assert (out["mode"], out["fallback"]) == ("mock", True)


class Brief(BaseModel):
    topic: str
    confidence_score: float = Field(ge=0, le=1)
    contradictions: list[str]


class Tag(BaseModel):
    name: str


class Nested(BaseModel):
    kind: Literal["a", "b"]
    when: date | None = None
    tags: list[Tag] = Field(min_length=1)


def custom(model, payload, **extra):
    return {"schema_name": model.__name__, "json_schema": model.model_json_schema(),
            "payload": payload, **extra}


def test_own_schema_with_cut_off_reply_is_partial(client):
    raw = '{"topic": "RAG", "confidence_score": 0.88, "contradictions": ["high latency"'
    res = client.post("/ingest", json=custom(Brief, raw))
    out = res.json()
    assert res.status_code == 202
    assert out["data"] is None
    assert out["partial_data"]["contradictions"] == ["high latency"]


def test_own_nested_schema_and_limits_are_enforced(client):
    ok = client.post("/ingest", json=custom(Nested, '{"kind":"A","tags":[{"name":"x"}]}'))
    assert ok.json()["data"] == {"kind": "a", "when": None, "tags": [{"name": "x"}]}
    bad = client.post("/ingest", json=custom(Brief, '{"topic":"t","confidence_score":7,"contradictions":[]}'))
    assert bad.status_code == 422


@pytest.mark.parametrize("schema", [
    {"type": "string"},
    {"type": "object", "properties": {"a": {"type": "string", "format": "email"}}},
    {"type": "object", "properties": {"a": {"type": "object"}}},
    {"type": "object", "properties": {"schema": {"type": "string"}}},
    {"type": "object", "properties": {"a": {"$ref": "#/$defs/A"}},
     "$defs": {"A": {"type": "object", "properties": {"b": {"$ref": "#/$defs/A"}}}}},
])
def test_unsupported_schemas_are_rejected(client, schema):
    res = client.post("/ingest", json={"schema_name": "X", "json_schema": schema, "payload": "{}"})
    assert res.status_code == 400


def test_own_key_goes_live_and_is_never_stored(client, monkeypatch):
    seen = []

    def fake(self, model, messages):
        seen.append(model)
        return '{"confidence_score": 0.5}'

    monkeypatch.setattr("pydantic_patch.adapters.HttpModelCaller.complete", fake)
    raw = '{"topic":"t","confidence_score":"half","contradictions":[]}'
    res = client.post("/ingest", json=custom(Brief, raw), headers={"X-API-Key": "gsk_secret123"})
    assert (res.status_code, res.json()["mode"]) == (200, "live")
    assert seen == ["openai/gpt-oss-20b"]
    assert b"gsk_secret123" not in Path(store.DB_PATH).read_bytes()


def test_clear_only_removes_own_session(client):
    mine, other = {"X-Session-ID": "mine"}, {"X-Session-ID": "other"}
    client.post("/ingest", json=body("dlq"), headers=mine)
    client.post("/ingest", json=body("dlq"), headers=other)
    assert client.delete("/runs", headers=mine).json() == {"deleted": 1}
    assert client.get("/runs", headers=mine).json() == []
    assert len(client.get("/runs", headers=other).json()) == 1
