"""HTTP routes for the console: ingest, history, replay, stats."""

import os
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, Field

from api import pipeline, schemaless, store
from api.catalog import CATALOG, EXAMPLES
from api.dynamic import SchemaError, build_model
from api.live import KeyedCaller
from api.shorthand import infer, parse_schema

router = APIRouter()


def session_id(
    x_session_id: str | None = Header(default=None, max_length=64),
    x_session: str | None = Header(default=None, max_length=64),
) -> str:
    return x_session_id or x_session or ""  # "" = do not save


Session = Depends(session_id)
ApiKey = Header(default="", alias="X-API-Key", max_length=200)


class IngestRequest(BaseModel):
    schema_name: str = Field(default="Schemaless", min_length=1, max_length=80)
    json_schema: dict[str, Any] | None = None
    schema_text: str = Field(default="", max_length=10_000)
    payload: str = Field(min_length=1, max_length=50_000)
    continuation: str = Field(default="", max_length=50_000)
    mode: Literal["auto", "mock", "live"] = "auto"
    attempts: int = Field(default=1, ge=1, le=3)


def live_enabled() -> bool:
    # Off unless the operator opts in, so a public host cannot spend their key by accident.
    return os.getenv("ALLOW_LIVE") == "1" and bool(os.getenv("GROQ_API_KEY"))


def _execute(
    req: IngestRequest, session: str, key: str, response: Response, replay_of: int | None = None
):
    model = None
    schema = req.json_schema
    try:
        if schema is None and req.schema_text.strip():
            schema = parse_schema(req.schema_text)
        if schema is not None:
            model = build_model(schema)
    except SchemaError as err:
        raise HTTPException(400, str(err)) from err
    if model is None and req.schema_name == "Schemaless":
        return _finish(req, session, schemaless.run(req.payload, req.continuation), response, replay_of)
    if model is None and req.schema_name not in CATALOG:
        raise HTTPException(
            404, f"Unknown schema. Send json_schema, or use one of {sorted(CATALOG)}"
        )
    # Live needs a key: the caller's own, or the server's if the operator opted in.
    can_go_live = bool(key) or live_enabled()
    mode = "live" if req.mode != "mock" and can_go_live else "mock"
    name = model.__name__ if model and req.schema_name == "Schemaless" else req.schema_name
    req = req.model_copy(update={"schema_name": name})
    result = pipeline.run(
        req.schema_name,
        req.payload,
        req.continuation,
        mode,
        req.attempts,
        caller=KeyedCaller(key) if key and mode == "live" else None,
        custom_model=model,
    )
    result["fallback"] = req.mode == "live" and mode == "mock"
    return _finish(req, session, result, response, replay_of)


def _finish(
    req: IngestRequest, session: str, result: dict, response: Response, replay_of: int | None
) -> dict[str, Any]:
    run_id = store.save(session, req.model_dump(), result, replay_of)
    # 200 usable, 202 partial (needs attention), 422 dead letter, 502 provider down
    response.status_code = {"passed": 200, "partial": 202, "quarantined": 422}[result["status"]]
    if result["stop_reason"] == "provider_error":
        response.status_code = 502
    return {"id": run_id, **result}


@router.post("/ingest")
def ingest(
    req: IngestRequest, response: Response, session: str = Session, key: str = ApiKey
) -> dict[str, Any]:
    return _execute(req, session, key, response)


@router.get("/runs")
def runs(session: str = Session) -> list[dict[str, Any]]:
    return store.recent(session)


@router.delete("/runs")
def clear_runs(session: str = Session) -> dict[str, int]:
    return {"deleted": store.clear(session)}


@router.post("/runs/{run_id}/replay")
def replay(
    run_id: int, response: Response, session: str = Session, key: str = ApiKey
) -> dict[str, Any]:
    old = store.get(session, run_id)
    if old is None:
        raise HTTPException(404, "No such run in this session")
    return _execute(IngestRequest(**old["request"]), session, key, response, replay_of=run_id)


@router.get("/stats")
def stats(session: str = Session) -> dict[str, Any]:
    return store.stats(session)


class InferRequest(BaseModel):
    payload: str = Field(min_length=1, max_length=50_000)


@router.post("/infer")
def infer_schema(req: InferRequest) -> dict[str, Any]:
    data = schemaless.read(req.payload)[0]
    if isinstance(data, list) and data and isinstance(data[0], dict):
        data = data[0]
    if not isinstance(data, dict) or not data:
        raise HTTPException(400, "The payload needs a JSON object with at least one field")
    return {"schema": infer(data)}


@router.get("/catalog")
def catalog() -> dict[str, Any]:
    return {
        "schemas": {n: m.model_json_schema() for n, m in CATALOG.items()},
        "presets": EXAMPLES,
        "live_enabled": live_enabled(),
    }
