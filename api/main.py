"""Self-hosted FastAPI wrapper for pydantic-patch.
No exec() — callers select from registered schemas only.
"""

import importlib.util
import os
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, model_validator

from api.console import router as console_router
from api.proxy import router as proxy_router
from pydantic_patch import (
    RetryPolicy,
    RunEvent,
    guard,
    record_run,
    summarize_drift,
)
from pydantic_patch.providers import ProviderCaller


# ---------------------------------------------------------------------------
# Registered schema catalog (add your own project schemas here)
# ---------------------------------------------------------------------------
class User(BaseModel):
    name: str = Field(min_length=2)
    age: int = Field(ge=0, le=120)
    role: Literal["admin", "editor", "viewer"]


class Order(BaseModel):
    order_id: str = Field(min_length=1)
    currency: Literal["USD", "EUR", "GBP", "INR"]
    amount: float = Field(gt=0)


class Item(BaseModel):
    label: str = Field(min_length=1)
    qty: int = Field(ge=1)


class Record(BaseModel):
    title: str = Field(min_length=1)
    start_date: date
    end_date: date
    items: list[Item] = Field(min_length=1)

    @model_validator(mode="after")
    def check_dates(self) -> "Record":
        if self.end_date <= self.start_date:
            raise ValueError("end_date must be after start_date")
        return self


class Answer(BaseModel):
    answer: str = Field(min_length=1)
    category: Literal["billing", "technical", "other"]
    confidence: float = Field(ge=0, le=1)


SCHEMAS: dict[str, type[BaseModel]] = {
    "User": User,
    "Order": Order,
    "Record": Record,
    "Answer": Answer,
}

if path := os.getenv("SCHEMA_FILE"):
    spec = importlib.util.spec_from_file_location("user_schemas", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    SCHEMAS.update(module.SCHEMAS)

# In-memory append-only event log (swap for JSONL/SQLite if you want persistence)
EVENTS: list[RunEvent] = []


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------
class PolicyConfig(BaseModel):
    models: list[str] = Field(
        min_length=1,
        default_factory=lambda: ["groq:openai/gpt-oss-20b", "groq:openai/gpt-oss-120b"]
    )
    max_llm_repairs_per_model: int = Field(default=1, ge=0, le=5)
    max_total_llm_calls: int = Field(default=4, ge=0, le=10)
    run_deterministic_first: bool = True
    allow_fill_missing: bool = False
    allow_full_rewrite: bool = False


class GuardRequest(BaseModel):
    schema_name: str = Field(examples=["Order"])
    raw_text: str = Field(examples=['{"order_id": "ORD-1", "currency": "usd", "amount": 25}'])
    policy: PolicyConfig = Field(default_factory=PolicyConfig)


# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------
app = FastAPI(
    title="pydantic-patch API",
    version="0.2.0",
    description="Self-hosted guard(), escalation, and schema-drift observability service.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Lock down to your internal VPC origin in production
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


app.include_router(console_router)
app.include_router(proxy_router)


@app.get("/", include_in_schema=False)
def console_page() -> FileResponse:
    return FileResponse(
        Path(__file__).parent / "static" / "index.html",
        headers={"Cache-Control": "no-cache"},  # always check for a newer page
    )


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "schemas": sorted(SCHEMAS.keys()),
        "events_recorded": len(EVENTS),
    }


@app.get("/v1/schemas")
def list_schemas() -> dict[str, Any]:
    return {name: model.model_json_schema() for name, model in SCHEMAS.items()}


@app.post("/v1/guard")
def run_guard(req: GuardRequest) -> dict[str, Any]:
    schema = SCHEMAS.get(req.schema_name)
    if schema is None:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown schema '{req.schema_name}'. Available: {sorted(SCHEMAS.keys())}",
        )

    policy = RetryPolicy(
        models=req.policy.models,
        max_llm_repairs_per_model=req.policy.max_llm_repairs_per_model,
        max_total_llm_calls=req.policy.max_total_llm_calls,
        run_deterministic_first=req.policy.run_deterministic_first,
        allow_fill_missing=req.policy.allow_fill_missing,
        allow_full_rewrite=req.policy.allow_full_rewrite,
    )

    caller = ProviderCaller()
    result = guard(schema, req.raw_text, caller, policy)
    record_run(EVENTS, req.schema_name, result)
    if result.stop_reason == "provider_error":
        raise HTTPException(status_code=502, detail=result.error)

    return {
        "ok": result.ok,
        "schema_name": req.schema_name,
        "data": result.data.model_dump(mode="json") if result.ok and result.data else None,
        "model_used": result.model_used,
        "llm_calls": result.llm_calls,
        "det_fixes": result.det_fixes,
        "escalations": result.escalations,
        "stop_reason": result.stop_reason,
        "changes": [asdict(c) for c in result.changes],
        "history": [
            {
                "step": h.step,
                "model": h.model,
                "stage": h.stage,
                "ok": h.ok,
                "kind": h.kind,
                "error_locs": h.error_locs,
            }
            for h in result.history
        ],
    }


@app.get("/v1/drift")
def get_drift(schema_name: str | None = Query(default=None)) -> dict[str, Any]:
    drift = summarize_drift(EVENTS, schema_name=schema_name)
    return {
        "schema_name": schema_name or "ALL",
        "total_events": len(
            [e for e in EVENTS if schema_name is None or e.schema_name == schema_name]
        ),
        "fields": [
            {
                "loc": d.loc,
                "failure_rate": round(d.failure_rate, 4),
                "top_code": d.top_code,
                "suggested_hint": d.suggested_hint,
            }
            for d in drift
        ],
    }