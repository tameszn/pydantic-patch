import json
import re
from typing import Any

from json_repair import repair_json
from pydantic import BaseModel, ValidationError

from pydantic_patch.models import DetectResult, FieldError

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.DOTALL)


def parse_json(raw_text: str) -> tuple[Any | None, str | None]:
    cleaned = _FENCE_RE.sub("", raw_text.strip())
    try:
        return json.loads(cleaned), None
    except json.JSONDecodeError as first_err:
        try:
            repaired = repair_json(cleaned, return_objects=True)
            if isinstance(repaired, (dict, list)):
                return repaired, None
        except Exception:  # noqa: BLE001, S110 - repair is best effort
            pass
        return None, first_err.msg


def is_syntax_repaired(raw_text: str) -> bool:
    """True if the text only parses after json_repair changes it."""
    try:
        json.loads(_FENCE_RE.sub("", raw_text.strip()))
        return False
    except json.JSONDecodeError:
        return True


def _is_cut_off(text: str) -> bool:
    """True if the JSON stops before all its brackets are closed."""
    starts = [i for i in (text.find("{"), text.find("[")) if i != -1]
    if not starts:
        return False

    depth = 0
    in_string = False
    escaped = False
    for ch in text[min(starts):]:
        if in_string:  # brackets inside text don't count
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
            if depth == 0:
                return False  # closed properly
    return True


def detect(schema: type[BaseModel], raw_text: str) -> DetectResult:
    if _is_cut_off(raw_text):
        return DetectResult(
            ok=False,
            kind="syntax",
            errors=[
                FieldError(
                    loc=(),
                    code="truncated",
                    message="JSON is cut off",
                    bad_value=raw_text[-120:],
                )
            ],
        )

    parsed, syntax_err = parse_json(raw_text)
    if syntax_err is not None:
        return DetectResult(
            ok=False,
            kind="syntax",
            errors=[
                FieldError(
                    loc=(),
                    code="json_decode",
                    message=syntax_err,
                    bad_value=raw_text[:120],
                )
            ],
        )

    try:
        model = schema.model_validate(parsed)
        return DetectResult(ok=True, data=model, raw_dict=parsed)
    except ValidationError as exc:
        errors = [
            FieldError(
                loc=tuple(err["loc"]),
                code=err["type"],
                message=err["msg"],
                bad_value=err.get("input"),
            )
            for err in exc.errors(include_url=False)
        ]
        return DetectResult(ok=False, raw_dict=parsed, kind="schema", errors=errors)