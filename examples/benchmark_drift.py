import json
import time

from pydantic import BaseModel, Field

from pydantic_patch import guard
from pydantic_patch.analytics import RunEvent, record_run, summarize_drift
from pydantic_patch.llm import ModelCaller
from pydantic_patch.policy import RetryPolicy


class Order(BaseModel):
    order_id: str
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    amount: float = Field(gt=0)


class DemoCaller(ModelCaller):
    """Deterministic stand-in caller for offline benchmark runs."""

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, model: str, messages: list[dict[str, object]]) -> str:
        self.calls += 1
        # Simulate a targeted patch for a bad amount while keeping currency/id intact.
        return json.dumps({"amount": 49.99})


def main() -> None:
    batch: list[dict[str, object]] = [
        {"order_id": "ORD-1", "currency": "USD", "amount": 19.5},
        {"order_id": "ORD-2", "currency": "eur", "amount": 80.0},
        {"order_id": "ORD-3", "currency": "GBP", "amount": -5.0},
        {"order_id": "ORD-4", "currency": "usd", "amount": 120.0},
        {"order_id": "ORD-5", "currency": "JPY", "amount": 0.0},
    ]

    caller = DemoCaller()
    policy = RetryPolicy(
        models=["fast-model", "strong-model"],
        max_llm_repairs_per_model=1,
        max_total_llm_calls=10,
    )
    events: list[RunEvent] = []

    start = time.perf_counter()
    ok_count = 0
    total_det_fixes = 0
    total_llm_calls = 0
    total_escalations = 0

    for payload in batch:
        res = guard(Order, json.dumps(payload), caller, policy)
        record_run(events, "Order", res)
        if res.ok:
            ok_count += 1
        total_det_fixes += res.det_fixes
        total_llm_calls += res.llm_calls
        total_escalations += res.escalations

    elapsed_ms = (time.perf_counter() - start) * 1000

    print(
        f"records={len(batch)} ok={ok_count}/{len(batch)} "
        f"det_fixes={total_det_fixes} llm_calls={total_llm_calls} "
        f"escalations={total_escalations} elapsed_ms={elapsed_ms:.1f}"
    )
    print("\nDrift Summary:")
    for item in summarize_drift(events, "Order"):
        print(
            f"- {item.loc}: rate={item.failure_rate:.0%} "
            f"top_code={item.top_code} -> {item.suggested_hint}"
        )


if __name__ == "__main__":
    main()