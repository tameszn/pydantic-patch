"""HTTP routes for the console: ingest, history, replay, stats."""

import os
from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException, Response
from pydantic import BaseModel, Field

from api import pipeline, store
from api.catalog import CATALOG, PRESETS

router = APIRouter()
Session = Header(default="default", alias="X-Session", max_length=64)


class IngestRequest(BaseModel):
    schema_name: str
    payload: str = Field(min_length=1, max_length=50_000)
    continuation: str = Field(default="", max_length=50_000)
    mode: Literal["mock", "live"] = "mock"
    attempts: int = Field(default=1, ge=1, le=3)


def live_enabled() -> bool:
    # Off unless the operator opts in, so a public host cannot spend their key by accident.
    return os.getenv("ALLOW_LIVE") == "1" and bool(os.getenv("GROQ_API_KEY"))


def _execute(req: IngestRequest, session: str, response: Response, replay_of: int | None = None):
    if req.schema_name not in CATALOG:
        raise HTTPException(404, f"Unknown schema. Available: {sorted(CATALOG)}")
    if req.mode == "live" and not live_enabled():
        raise HTTPException(400, "Live mode is off. Set GROQ_API_KEY and ALLOW_LIVE=1.")
    result = pipeline.run(req.schema_name, req.payload, req.continuation, req.mode, req.attempts)
    run_id = store.save(session, req.model_dump(), result, replay_of)
    # 200 usable, 202 partial (needs attention), 422 dead letter, 502 provider down
    response.status_code = {"passed": 200, "partial": 202, "quarantined": 422}[result["status"]]
    if result["stop_reason"] == "provider_error":
        response.status_code = 502
    return {"id": run_id, **result}


@router.post("/ingest")
def ingest(req: IngestRequest, response: Response, session: str = Session) -> dict[str, Any]:
    return _execute(req, session, response)


@router.get("/runs")
def runs(session: str = Session) -> list[dict[str, Any]]:
    return store.recent(session)


@router.post("/runs/{run_id}/replay")
def replay(run_id: int, response: Response, session: str = Session) -> dict[str, Any]:
    old = store.get(session, run_id)
    if old is None:
        raise HTTPException(404, "No such run in this session")
    return _execute(IngestRequest(**old["request"]), session, response, replay_of=run_id)


@router.get("/stats")
def stats(session: str = Session) -> dict[str, Any]:
    return store.stats(session)


@router.get("/catalog")
def catalog() -> dict[str, Any]:
    return {
        "schemas": {n: m.model_json_schema() for n, m in CATALOG.items()},
        "presets": PRESETS,
        "live_enabled": live_enabled(),
    }
