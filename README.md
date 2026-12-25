# pydantic-patch

Schema-drift observability and targeted repair for Pydantic v2 structured outputs.

Instead of retrying an entire LLM generation when one field fails validation, `pydantic-patch` isolates the exact failing `loc` paths, applies free deterministic fixes first, sends a minimal patch prompt only for what broke, escalates across model tiers under a hard budget, and logs per-field drift across runs.

---

## Why It Matters

Most validation failures repeat on the same 1–2 fields. Knowing *which* field keeps breaking—and *why*—is what lets you fix the schema instead of endlessly paying for retries.

```text
Field           Failure Rate   Top Error Code   Suggested Hint
---------------------------------------------------------------------------
start_date      31%            date_parsing     Add ISO-8601 (YYYY-MM-DD) format & examples to Field(description=...)
role            18%            literal_error    List exact allowed values in Field(description=...) or prompt
```

## Quickstart: HTTP Adapter + Drift Analytics

`pydantic-patch` separates **deterministic fixes** from **targeted LLM patches**, tracks **schema drift** even when a run eventually succeeds, and keeps the core package SDK-free via `HttpModelCaller`.

```python
import json

from pydantic import BaseModel, Field

from pydantic_patch import guard
from pydantic_patch.adapters import HttpModelCaller
from pydantic_patch.analytics import RunEvent, record_run, summarize_drift
from pydantic_patch.policy import RetryPolicy


class Invoice(BaseModel):
    vendor: str
    total: float = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")


caller = HttpModelCaller(base_url="http://localhost:11434/v1", api_key=None)
policy = RetryPolicy(
    models=["qwen2.5-coder:7b", "gpt-4o-mini"],
    max_llm_repairs_per_model=1,
    max_total_llm_calls=3,
)
events: list[RunEvent] = []

messy_payload = json.dumps({"vendor": "Acme", "total": -12.5, "currency": "usd"})
result = guard(Invoice, messy_payload, caller, policy)
record_run(events, "Invoice", result)

print(
    f"ok={result.ok} model={result.model_used} "
    f"det_fixes={result.det_fixes} llm_calls={result.llm_calls} escalations={result.escalations}"
)

for drift in summarize_drift(events, "Invoice"):
    print(
        f"- {drift.loc}: rate={drift.failure_rate:.0%} "
        f"top_code={drift.top_code} -> {drift.suggested_hint}"
    )
```

## What it will not do by default

- Invent a missing or null value (`allow_fill_missing=True` to permit it).
- Rewrite the whole object for cross-field or unreadable input (`allow_full_rewrite=True`).
- Guess ambiguous dates or finish cut-off JSON.

`result.changes` lists every repair made by a rule or a model. `result.stop_reason` says why a repair stopped.
Values written by a model are guesses: check them before trusting them.


## Console

```bash
docker run --rm -p 127.0.0.1:8000:8000 -v pp-data:/data ghcr.io/tameszn/pydantic-patch:latest
```

Open http://localhost:8000. No API key needed: **mock mode** uses written rules in place of a model.
For real models, send your own key (below) or add `-e GROQ_API_KEY=... -e ALLOW_LIVE=1`.

| Endpoint | Purpose |
|---|---|
| `POST /ingest` | 200 passed, 202 partial, 422 quarantined, 502 provider failed |
| `GET /runs` | Last 50 runs for your `X-Session` header |
| `POST /runs/{id}/replay` | Run a stored payload again |

- A cut-off payload is never marked passed. Lost data is reported; send the rest as `continuation`.
- A model may say which old key matches a missing field. It cannot write the value of a moved field.
- Runs, including payloads, are stored in `runs.db`. `X-Session` separates visitors but is not a login,
  so do not send private data to a shared server.

### Use your own Pydantic model

```python
import requests

res = requests.post(
    "http://localhost:8000/ingest",
    headers={"X-Session-ID": "my-app"},  # type the same name in the console's session box
    json={"schema_name": "ResearchBrief", "json_schema": ResearchBrief.model_json_schema(),
          "payload": raw_llm_output},
    timeout=60,
)
if res.status_code == 200:
    brief = ResearchBrief.model_validate(res.json()["data"])
```

- For real models send `X-API-Key: <Groq key>`. It is used for that request and not stored.
  Without a key (and no server key) the run uses mock mode and says so in `mode`.
- Custom Python validators are not part of JSON Schema, so validate again in your app, as above.
- Unsupported schema features are rejected with 400.
- Only status 200 is usable data. `DELETE /runs` clears your session.

### Use it without changing your app's code

Point an OpenAI-style client at the server and keep your own provider key:

```bash
GROQ_BASE_URL=http://localhost:8000/v1   # or base_url="http://localhost:8000/v1"
```

- Answers that ask for JSON are checked. Syntax and key naming style are repaired; no values are guessed.
- An unsafe answer is returned as a `json_validate_failed` error, so existing retries run.
- Plain text passes through; answers cut off at the token limit are flagged.
- Streams pass through unchanged and are judged after they end. They are not repaired.
- Tool calls are not checked. Calls appear in the console under session `proxy`, answers included.
- The provider defaults to Groq. Set `UPSTREAM_BASE_URL` on the server for another one.

### Console and `/ingest` without a schema

Send only `{"payload": "..."}` to repair syntax. Add `schema_text` (a Pydantic class, type
shorthand or JSON Schema) to validate. Class code is parsed, never executed.

