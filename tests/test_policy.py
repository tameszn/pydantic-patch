import pytest

from pydantic_patch.policy import RetryPolicy, next_model_index


def test_escalation_order_and_stop():
    policy = RetryPolicy(models=["fast", "mid", "strong"])
    assert next_model_index(0, policy) == 1
    assert next_model_index(1, policy) == 2
    assert next_model_index(2, policy) is None


def test_rejects_empty_models():
    with pytest.raises(ValueError):
        RetryPolicy(models=[])