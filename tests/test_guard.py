from pydantic_patch.detect import detect, parse_json
import json
from pydantic_patch.guard import guard
from pydantic_patch.policy import RetryPolicy
from tests.schemas import User, valid_user


class FakeCaller:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, list[dict[str, str]]]] = []

    def complete(self, model: str, messages: list[dict[str, str]]) -> str:
        self.calls.append((model, messages))
        return self._responses.pop(0)


def test_guard_repairs_age_with_one_llm_call():
    bad = valid_user()
    bad["age"] = 500
    caller = FakeCaller([json.dumps({"age": 30})])

    out = guard(User, json.dumps(bad), caller, RetryPolicy(models=["fast", "strong"]))
    assert out.ok is True
    assert out.data.age == 30
    assert out.llm_calls == 1
    assert out.model_used == "fast"
    assert out.escalations == 0


def test_guard_escalates_after_max_repairs_per_model():
    bad = valid_user()
    bad["age"] = 500
    caller = FakeCaller([
        json.dumps({"age": 999}),  # fails on fast (repair 1)
        json.dumps({"age": 888}),  # fails on fast (repair 2) -> escalate
        json.dumps({"age": 35}),   # passes on strong
    ])

    policy = RetryPolicy(models=["fast", "strong"], max_llm_repairs_per_model=2, max_total_llm_calls=5)
    out = guard(User, json.dumps(bad), caller, policy)

    assert out.ok is True
    assert out.data.age == 35
    assert out.escalations == 1
    assert out.model_used == "strong"


def test_zero_repair_budget_does_not_escalate_or_call_llm():
    bad = valid_user()
    bad["age"] = 500
    caller = FakeCaller([json.dumps({"age": 30})])
    policy = RetryPolicy(
        models=["fast", "strong"],
        max_llm_repairs_per_model=0,
        max_total_llm_calls=5,
    )

    out = guard(User, json.dumps(bad), caller, policy)
    assert out.ok is False
    assert out.llm_calls == 0
    assert out.escalations == 0
    assert caller.calls == []