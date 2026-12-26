import json
import sqlite3

import httpx
import pytest
from fastapi.testclient import TestClient

from api import proxy, schemaless, store
from api.dynamic import SchemaError, build_model
from api.main import app
from api.shorthand import parse_schema

AUTH = {"Authorization": "Bearer gsk_secret"}
SCHEMA = {"type": "object", "title": "Plan", "required": ["searches"], "additionalProperties": False,
          "properties": {"searches": {"type": "array", "items": {"type": "string"}}}}
STRICT = {"type": "json_schema", "json_schema": {"name": "Plan", "schema": SCHEMA}}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", str(tmp_path / "runs.db"))
    return TestClient(app)


def provider(monkeypatch, content="", finish="stop", status=200, raw=None):
    def handle(request):
        assert request.headers["authorization"] == AUTH["Authorization"]
        if raw is not None:
            return httpx.Response(status, content=raw)
        return httpx.Response(status, json={"choices": [
            {"index": 0, "finish_reason": finish, "message": {"content": content}}]})

    monkeypatch.setattr(proxy, "TRANSPORT", httpx.MockTransport(handle))


def ask(client, path="/v1/chat/completions", session="proxy", **extra):
    headers = {**AUTH, "X-Session-ID": session} if session else AUTH
    return client.post(path, headers=headers, json={"model": "m", **extra})


def runs(client):
    return client.get("/runs", headers={"X-Session-ID": "proxy"}).json()


def content_of(res):
    return res.json()["choices"][0]["message"]["content"]


def test_good_and_plain_answers_are_unchanged(client, monkeypatch):
    provider(monkeypatch, "Just some {text}")
    assert content_of(ask(client)) == "Just some {text}"
    provider(monkeypatch, '{"searches": ["a"]}')
    assert content_of(ask(client, response_format=STRICT)) == '{"searches": ["a"]}'
    assert [r["result"]["status"] for r in runs(client)] == ["passed", "passed"]


def test_broken_syntax_and_key_case_are_repaired(client, monkeypatch):
    provider(monkeypatch, "```json\n{'Searches': ['a',]}\n```")
    res = ask(client, response_format=STRICT)
    assert json.loads(content_of(res)) == {"searches": ["a"]}
    assert res.headers["x-pydantic-patch"] == "repaired"


@pytest.mark.parametrize(("content", "finish", "fmt"), [
    ('{"searches": ["a", "b', "length", STRICT),
    ('{"other": 1}', "stop", STRICT),
    ('{"a": [1, 2', "stop", {"type": "json_object"}),
])
def test_unsafe_answers_are_held_back(client, monkeypatch, content, finish, fmt):
    provider(monkeypatch, content, finish)
    res = ask(client, response_format=fmt)
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "json_validate_failed"


def test_cut_off_text_is_flagged_not_blocked(client, monkeypatch):
    provider(monkeypatch, "The answer is", "length")
    res = ask(client)
    assert (res.status_code, res.headers["x-pydantic-patch"]) == (200, "cut-off")
    assert runs(client)[0]["result"]["status"] == "partial"


def test_providers_rejected_json_is_rescued(client, monkeypatch):
    error = {"error": {"code": "json_validate_failed", "failed_generation": '{"searches": ["a",]}'}}
    provider(monkeypatch, status=400, raw=json.dumps(error).encode())
    res = ask(client, response_format=STRICT)
    assert res.status_code == 200
    assert json.loads(content_of(res)) == {"searches": ["a"]}


def test_provider_errors_pass_through(client, monkeypatch):
    provider(monkeypatch, status=429, raw=b'{"error": "slow down"}')
    assert ask(client).status_code == 429
    assert runs(client) == []


@pytest.mark.parametrize(("finish", "status"), [("stop", "passed"), ("length", "partial"), (None, "partial")])
def test_streams_are_passed_through_and_judged_afterwards(client, monkeypatch, finish, status):
    events = [{"choices": [{"delta": {"content": "Hel"}}]},
              {"choices": [{"delta": {"content": "lo"}, "finish_reason": finish}]}]
    raw = "".join(f"data: {json.dumps(e)}\n\n" for e in events).encode()
    provider(monkeypatch, raw=raw)
    assert ask(client, stream=True).content == raw
    assert runs(client)[0]["result"]["status"] == status


def test_proxy_needs_the_callers_key_and_never_stores_it(client, monkeypatch):
    assert client.post("/v1/chat/completions", json={}).status_code == 401
    provider(monkeypatch, "hi")
    ask(client)
    with open(store.DB_PATH, "rb") as db:
        assert b"gsk_secret" not in db.read()


def test_schemaless_is_the_default(client):
    res = client.post("/ingest", json={"payload": "{'a': 1, 'b': [True,],}"})
    assert (res.status_code, res.json()["data"]) == (200, {"a": 1, "b": [True]})
    assert client.post("/ingest", json={"payload": "no json here"}).status_code == 422


@pytest.mark.parametrize("text", ["{'a': 'unfinished", 'Here you go: {"a": [1, 2', '{"a": 12.'])
def test_schemaless_cut_off_is_never_passed(text):
    out = schemaless.run(text)
    assert (out["status"], out["data"]) == ("partial", None)


def test_python_class_code_and_shorthand(client):
    code = '''
from pydantic import BaseModel, Field
class Item(BaseModel):
    sku: str
class Cart(BaseModel):
    """A cart."""
    items: list[Item] = Field(min_length=1)
    note: str | None = None
'''
    ok = client.post("/ingest", json={"schema_text": code, "payload": '{"items":[{"sku":"a"}]}'})
    assert (ok.status_code, ok.json()["schema_name"]) == (200, "Cart")
    assert client.post("/ingest", json={"schema_text": code, "payload": '{"items":[]}'}).status_code == 422
    short = build_model(parse_schema('{"a": "number", "b": "string?", "c": [{"d": "boolean"}]}'))
    assert short.model_validate({"a": 1, "c": []}).b is None


@pytest.mark.parametrize("code", [
    "import os\nos.system('echo hi')",
    "class A(BaseModel):\n    a: int = open('x').read()",
    "class A(BaseModel):\n    def check(self): pass",
    "class A(BaseModel):\n    a: A",
    "not python at all {",
])
def test_code_is_never_executed(code):
    with pytest.raises(SchemaError):
        build_model(parse_schema(code))


def test_infer_then_run(client):
    payload = '{"topic": "x", "confidence": "0.9", "rows": [{"a": 1}, {"a": 2, "b": 1.5}]}'
    shape = client.post("/infer", json={"payload": payload}).json()["schema"]
    assert shape == {"topic": "string", "confidence": "string", "rows": [{"a": "integer", "b": "number?"}]}
    res = client.post("/ingest", json={"schema_text": json.dumps(shape), "payload": payload})
    assert res.status_code == 200


def test_anonymous_calls_are_not_saved(client, monkeypatch):
    provider(monkeypatch, "hi")
    ask(client, session="")
    client.post("/ingest", json={"payload": "{}"})
    with sqlite3.connect(store.DB_PATH) as db:
        assert not db.execute("SELECT name FROM sqlite_master WHERE name='runs'").fetchone()


def test_private_address_keeps_its_own_history(client, monkeypatch):
    provider(monkeypatch, "hi")
    key = "a" * 32
    assert ask(client, path=f"/s/{key}/v1/chat/completions", session="").status_code == 200
    assert len(client.get("/runs", headers={"X-Session-ID": key}).json()) == 1
    assert runs(client) == []
    assert ask(client, path="/s/short/v1/chat/completions", session="").status_code == 400
