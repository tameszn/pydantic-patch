import json

from pydantic_patch.detect import detect
from pydantic_patch.fix_det import apply_deterministic_fixes
from tests.schemas import Record, User, valid_record, valid_user


def test_fixes_literal_casing():
    bad = valid_user()
    bad["role"] = "  ADMIN  "
    res = detect(User, json.dumps(bad))
    patched, fixed = apply_deterministic_fixes(User, res.raw_dict, res.errors)

    assert ("role",) in fixed
    assert patched["role"] == "admin"
    assert detect(User, json.dumps(patched)).ok is True


def test_fixes_slash_date():
    bad = valid_record()
    bad["start_date"] = "2026/01/05"
    res = detect(Record, json.dumps(bad))
    patched, fixed = apply_deterministic_fixes(Record, res.raw_dict, res.errors)

    assert ("start_date",) in fixed
    assert patched["start_date"] == "2026-01-05"
    assert detect(Record, json.dumps(patched)).ok is True


def test_does_not_touch_unfixable_error():
    bad = valid_user()
    bad["age"] = 999
    res = detect(User, json.dumps(bad))
    patched, fixed = apply_deterministic_fixes(User, res.raw_dict, res.errors)

    assert fixed == []
    assert patched["age"] == 999

def test_ambiguous_slash_and_dash_dates_are_skipped():
    for raw_date in ("03/04/2026", "03-04-2026"):
        bad = valid_record()
        bad["start_date"] = raw_date
        res = detect(Record, json.dumps(bad))
        patched, fixed = apply_deterministic_fixes(Record, res.raw_dict, res.errors)
        assert fixed == []
        assert patched["start_date"] == raw_date    

def test_does_not_guess_unclear_date():
    bad = valid_record()
    bad["start_date"] = "03/04/2026"
    res = detect(Record, json.dumps(bad))
    patched, fixed = apply_deterministic_fixes(Record, res.raw_dict, res.errors)

    assert fixed == []
    assert patched["start_date"] == "03/04/2026"        