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
