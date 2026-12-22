import json

from pydantic_patch.analytics import RunEvent, record_run, summarize_drift
from pydantic_patch.guard import guard
from pydantic_patch.policy import RetryPolicy
from tests.schemas import User, valid_user


class _PassCaller:
    def complete(self, model: str, messages: list[dict[str, str]]) -> str:
        return json.dumps({"age": 30})


def test_drift_rate_and_hint():
    events: list[RunEvent] = []
    policy = RetryPolicy(models=["fast"], max_llm_repairs_per_model=0, max_total_llm_calls=0, run_deterministic_first=False)

    bad = valid_user()
    bad["age"] = 999
    r1 = guard(User, json.dumps(bad), _PassCaller(), policy)
    r2 = guard(User, json.dumps(valid_user()), _PassCaller(), policy)

    record_run(events, "User", r1)
    record_run(events, "User", r2)

    drift = summarize_drift(events, "User")
    assert len(drift) == 1
    assert drift[0].loc == "age"
    assert drift[0].failure_rate == 0.5
    assert drift[0].suggested_hint

def test_drift_is_counted_even_after_repair():
    events: list[RunEvent] = []
    bad = valid_user()
    bad["age"] = 999

    result = guard(User, json.dumps(bad), _PassCaller(), RetryPolicy(models=["fast"]))
    record_run(events, "User", result)

    assert result.ok is True                  # it was repaired...
    drift = summarize_drift(events, "User")
    assert drift[0].loc == "age"              # ...but the mistake is still recorded
    assert drift[0].failure_rate == 1.0    