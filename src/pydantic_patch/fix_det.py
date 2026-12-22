import copy
import re
from datetime import datetime
from typing import Any, Literal, get_args, get_origin

from pydantic import BaseModel

from pydantic_patch.models import FieldError, Loc

_DATE_FORMATS = ("%Y/%m/%d", "%d-%m-%Y", "%Y.%m.%d", "%d/%m/%Y")
_SLASH_OR_DASH_DATE_RE = re.compile(r"^\s*(\d{1,2})([/-])(\d{1,2})\2(\d{4})\s*$")


def _get_field_annotation(schema: type[BaseModel], loc: Loc) -> Any | None:
    """Walk Pydantic model fields along `loc` to find the expected type."""
    current: Any = schema
    for part in loc:
        if isinstance(part, int):
            args = get_args(current)
            current = args[0] if args else None
        elif isinstance(current, type) and issubclass(current, BaseModel):
            field_info = current.model_fields.get(part)
            current = field_info.annotation if field_info else None
        else:
            return None
        if current is None:
            return None
    return current


def _set_at_loc(data: Any, loc: Loc, value: Any) -> bool:
    """Update `data` at tuple path `loc`. Returns False if path doesn't exist."""
    if not loc:
        return False
    target = data
    for part in loc[:-1]:
        if isinstance(target, dict) and part in target:
            target = target[part]
        elif isinstance(target, list) and isinstance(part, int) and 0 <= part < len(target):
            target = target[part]
        else:
            return False

    last = loc[-1]
    if isinstance(target, dict) and last in target:
        target[last] = value
        return True
    if isinstance(target, list) and isinstance(last, int) and 0 <= last < len(target):
        target[last] = value
        return True
    return False





def _try_fix_literal(annotation: Any, bad_value: Any) -> tuple[bool, Any]:
    if get_origin(annotation) is not Literal or not isinstance(bad_value, str):
        return False, bad_value
    needle = bad_value.strip().casefold()
    for allowed in get_args(annotation):
        if isinstance(allowed, str) and allowed.casefold() == needle:
            return True, allowed
    return False, bad_value

def _is_ambiguous_slash_or_dash_date(value: str) -> bool:
    match = _SLASH_OR_DASH_DATE_RE.match(value)
    if not match:
        return False
    first = int(match.group(1))
    second = int(match.group(3))
    return first <= 12 and second <= 12 and first != second


def _try_fix_date(bad_value: Any) -> tuple[bool, Any]:
    if not isinstance(bad_value, str):
        return False, bad_value
    cleaned = bad_value.strip()
    if _is_ambiguous_slash_or_dash_date(cleaned):
        return False, bad_value
    for fmt in _DATE_FORMATS:
        try:
            return True, datetime.strptime(cleaned, fmt).date().isoformat()
        except ValueError:
            continue
    return False, bad_value


def apply_deterministic_fixes(
    schema: type[BaseModel],
    raw_dict: Any,
    errors: list[FieldError],
) -> tuple[Any, list[Loc]]:
    """
    Attempt safe, rule-based fixes on failing fields.
    Returns (updated_copy, list_of_fixed_locs).
    """
    if not isinstance(raw_dict, (dict, list)):
        return raw_dict, []

    patched = copy.deepcopy(raw_dict)
    fixed_locs: list[Loc] = []

    for err in errors:
        if not err.loc:
            continue

        fixed = False
        new_val: Any = None

        if err.code == "literal_error":
            annotation = _get_field_annotation(schema, err.loc)
            fixed, new_val = _try_fix_literal(annotation, err.bad_value)
        elif err.code in {"date_parsing", "date_from_datetime_parsing"}:
            fixed, new_val = _try_fix_date(err.bad_value)

        if fixed and _set_at_loc(patched, err.loc, new_val):
            fixed_locs.append(err.loc)

    return patched, fixed_locs