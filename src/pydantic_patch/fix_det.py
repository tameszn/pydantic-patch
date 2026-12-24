import copy
import re
from datetime import datetime
from types import UnionType
from typing import Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel

from pydantic_patch.models import FieldError, Loc

_DATE_FORMATS = ("%Y/%m/%d", "%d-%m-%Y", "%Y.%m.%d", "%d/%m/%Y")
_DATE_ERROR_CODES = {"date_parsing", "date_from_datetime_parsing"}
_DAY_MONTH_RE = re.compile(r"^(\d{1,2})[/-](\d{1,2})[/-]\d{4}$")


def is_ambiguous_date(err: FieldError) -> bool:
    """True if day and month could be swapped, like 03/04/2026."""
    if err.code not in _DATE_ERROR_CODES or not isinstance(err.bad_value, str):
        return False
    match = _DAY_MONTH_RE.match(err.bad_value.strip())
    if not match:
        return False
    first, second = int(match[1]), int(match[2])
    return 1 <= first <= 12 and 1 <= second <= 12 and first != second


def _unwrap_optional(annotation: Any) -> Any:
    """Turn Optional[X] (or X | None) into X."""
    if get_origin(annotation) in (Union, UnionType):
        args = [a for a in get_args(annotation) if a is not type(None)]
        if len(args) == 1:
            return args[0]
    return annotation


def _get_field_annotation(schema: type[BaseModel], loc: Loc) -> Any | None:
    """Walk Pydantic model fields along `loc` to find the expected type."""
    current: Any = schema
    for part in loc:
        current = _unwrap_optional(current)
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
    return _unwrap_optional(current)


def _set_at_loc(data: Any, loc: Loc, value: Any) -> bool:
    """Update `data` at tuple path `loc`. Returns False if path doesn't exist."""
    if not loc:
        return False
    target = data
    for part in loc[:-1]:
        if isinstance(target, dict) and part in target or isinstance(target, list) and isinstance(part, int) and 0 <= part < len(target):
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


def _try_fix_date(bad_value: Any) -> tuple[bool, Any]:
    if not isinstance(bad_value, str):
        return False, bad_value
    cleaned = bad_value.strip()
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
        elif err.code in _DATE_ERROR_CODES and not is_ambiguous_date(err):
            fixed, new_val = _try_fix_date(err.bad_value)

        if fixed and _set_at_loc(patched, err.loc, new_val):
            fixed_locs.append(err.loc)

    return patched, fixed_locs