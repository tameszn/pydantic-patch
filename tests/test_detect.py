import json

from pydantic_patch.detect import detect
from tests.schemas import Record, User, valid_record, valid_user


def test_valid_user_passes():
    res = detect(User, json.dumps(valid_user()))
    assert res.ok is True
    assert isinstance(res.data, User)
    assert res.errors == []


def test_fenced_json_is_stripped():
    raw = f"```json\n{json.dumps(valid_user())}\n```"
    res = detect(User, raw)
    assert res.ok is True


def test_invalid_syntax_reports_root_json_decode():
    res = detect(User, "not json at all")
    assert res.ok is False
    assert res.kind == "syntax"
    assert res.errors[0].loc == ()
    assert res.errors[0].code == "json_decode"


def test_flat_user_errors_keep_tuple_locs():
    bad = valid_user()
    bad["age"] = 200
    bad["role"] = "owner"
    res = detect(User, json.dumps(bad))

    assert res.ok is False
    assert res.kind == "schema"
    locs = {e.loc for e in res.errors}
    assert ("age",) in locs
    assert ("role",) in locs


def test_nested_record_item_error_keeps_tuple_loc():
    bad = valid_record()
    bad["items"][0]["qty"] = 0
    res = detect(Record, json.dumps(bad))

    assert res.ok is False
    assert res.kind == "schema"
    assert ("items", 0, "qty") in {e.loc for e in res.errors}


def test_model_validator_reports_empty_loc():
    bad = valid_record()
    bad["end_date"] = "2025-12-31"
    res = detect(Record, json.dumps(bad))

    assert res.ok is False
    assert res.kind == "schema"
    assert () in {e.loc for e in res.errors}

def test_cut_off_json_is_rejected():
    res = detect(User, '{"name":"Sam","role":"editor","age":1')
    assert res.ok is False
    assert res.errors[0].code == "truncated"    