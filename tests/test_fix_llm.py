from pydantic_patch.fix_llm import apply_patch, build_repair_messages
from pydantic_patch.models import FieldError
from tests.schemas import valid_user


def test_repair_prompt_includes_only_failing_fields():
    err = FieldError(loc=("age",), code="less_than_equal", message="Input should be <= 120", bad_value=999)
    msgs = build_repair_messages(valid_user(), [err])

    assert len(msgs) == 2
    assert "age" in msgs[1]["content"]
    assert "less_than_equal" in msgs[1]["content"]


def test_apply_patch_ignores_unlisted_keys():
    base = valid_user()
    base["age"] = 999
    patch = {"age": 28, "name": "HACKED"}  # LLM tried to touch 'name'

    updated = apply_patch(base, patch, allowed_locs=[("age",)])
    assert updated["age"] == 28
    assert updated["name"] == "Sam"  # untouched!


def test_apply_patch_allows_full_replace_on_root_error():
    base = {"start_date": "2026-01-10", "end_date": "2026-01-01"}
    fixed = {"start_date": "2026-01-01", "end_date": "2026-01-10"}

    updated = apply_patch(base, fixed, allowed_locs=[()])
    assert updated == fixed