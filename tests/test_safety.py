from typing import Literal

from pydantic import BaseModel, model_validator

from pydantic_patch import RetryPolicy, guard


class Fake:
    def __init__(self, *replies):
        self.replies = list(replies)

    def complete(self, model, messages):
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class Bill(BaseModel):
    id: str
    amount: float


class Totals(BaseModel):
    total: int
    paid: int

    @model_validator(mode="after")
    def check(self):
        if self.paid > self.total:
            raise ValueError("paid > total")
        return self


class Sub(BaseModel):
    role: Literal["admin", "viewer"]


class Wrapper(BaseModel):
    sub: Sub | None = None


def test_missing_value_is_not_invented():
    res = guard(Bill, '{"id":"1"}', Fake())
    assert (res.ok, res.stop_reason, res.llm_calls) == (False, "missing_value", 0)


def test_null_value_is_not_invented():
    res = guard(Bill, '{"id":"1","amount":null}', Fake())
    assert res.stop_reason == "missing_value"


def test_cross_field_error_is_not_rewritten():
    res = guard(Totals, '{"total":100,"paid":150}', Fake())
    assert (res.stop_reason, res.llm_calls) == ("needs_full_rewrite", 0)


def test_optional_nested_enum_is_fixed_free():
    res = guard(Wrapper, '{"sub":{"role":"ADMIN"}}', Fake())
    assert res.ok and res.llm_calls == 0
    assert (res.changes[0].path, res.changes[0].by) == ("sub.role", "rule")


def test_receipt_lists_model_change():
    res = guard(Bill, '{"id":"1","amount":"forty-two"}', Fake('{"amount": 42}'))
    change = res.changes[0]
    assert (change.path, change.before, change.after, change.by) == (
        "amount", "forty-two", 42, "model")


def test_provider_failure_tries_next_model():
    caller = Fake(RuntimeError("429"), '{"amount": 42}')
    res = guard(Bill, '{"id":"1","amount":"x"}', caller, RetryPolicy(models=["a", "b"]))
    assert res.ok and res.model_used == "b" and res.error is None


def test_provider_failure_returns_result():
    res = guard(Bill, '{"id":"1","amount":"x"}', Fake(RuntimeError("429")))
    assert (res.ok, res.stop_reason, res.error) == (False, "provider_error", "429")


def test_bad_reply_keeps_existing_data():
    res = guard(Bill, '{"id":"1","amount":"x"}', Fake("sorry", '{"amount": 42}'))
    assert res.ok and res.data.id == "1"


def test_unreadable_input_needs_permission():
    res = guard(Bill, "not json", Fake())
    assert (res.stop_reason, res.llm_calls) == ("needs_full_rewrite", 0)


def test_unreadable_input_can_be_rewritten_when_allowed():
    policy = RetryPolicy(allow_full_rewrite=True)
    res = guard(Bill, "not json", Fake('{"id":"1","amount":2}'), policy)
    assert res.ok
    assert res.changes[-1].path == "<root>"
