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
        except Exception:
            pass
        return None, first_err.msg


def detect(schema: type[BaseModel], raw_text: str) -> DetectResult:
    parsed, syntax_err = parse_json(raw_text)
    if syntax_err is not None:
        return DetectResult(
            ok=False,
            kind="syntax",
            errors=[FieldError(loc=(), code="json_decode", message=syntax_err, bad_value=raw_text[:120])],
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