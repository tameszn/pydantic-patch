import json

from pydantic import BaseModel, Field

from pydantic_patch.adapters import HttpModelCaller
from pydantic_patch.analytics import RunEvent, record_run, summarize_drift
from pydantic_patch.guard import guard
from pydantic_patch.policy import RetryPolicy


class Invoice(BaseModel):
    vendor: str
    total: float = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")


def main() -> None:
    caller = HttpModelCaller(base_url="http://localhost:11434/v1", api_key=None)
    policy = RetryPolicy(models=["qwen2.5-coder:7b"], max_llm_repairs_per_model=1)
    events: list[RunEvent] = []

    messy_payload = json.dumps({"vendor": "Acme", "total": -12.5, "currency": "usd"})
    result = guard(Invoice, messy_payload, caller, policy)
    record_run(events, "Invoice", result)

    print(
        f"ok={result.ok} model={result.model_used} "
        f"det_fixes={result.det_fixes} llm_calls={result.llm_calls} escalations={result.escalations}"
    )
    for drift in summarize_drift(events, "Invoice"):
        print(f"- {drift.loc}: rate={drift.failure_rate:.0%} code={drift.top_code} -> {drift.suggested_hint}")


if __name__ == "__main__":
    main()