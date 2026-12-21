import copy
import json
from typing import Any

from pydantic_patch.models import FieldError, Loc


def format_loc(loc: Loc) -> str:
    """Turn ('items', 0, 'qty') into 'items.0.qty' (or '<root>' for empty loc)."""
    return ".".join(str(part) for part in loc) if loc else "<root>"


def _set_at_loc(data: Any, loc: Loc, value: Any) -> bool:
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
    if isinstance(target, dict):
        target[last] = value
        return True
    if isinstance(target, list) and isinstance(last, int) and 0 <= last < len(target):
        target[last] = value
        return True
    return False


def build_repair_messages(
    raw_dict: Any,
    errors: list[FieldError],
) -> list[dict[str, str]]:
    """
    Build a minimal chat-style repair prompt containing ONLY the failing paths.
    Asks the model to return a flat JSON dict mapping dotted path -> fixed value,
    or a full JSON object when a model-level (<root>) error occurred.
    """
    has_root_error = any(not err.loc for err in errors)
    issue_lines = [
        f"- {format_loc(err.loc)} [{err.code}]: {err.message} (got: {repr(err.bad_value)[:120]})"
        for err in errors
    ]

    if has_root_error:
        instruction = (
            "Return ONLY a corrected JSON object that resolves the errors below. "
            "No markdown, no explanation."
        )
        body = (
            f"Current JSON:\n{json.dumps(raw_dict, default=str)}\n\n"
            f"Errors:\n" + "\n".join(issue_lines)
        )
    else:
        instruction = (
            "Return ONLY a JSON object mapping each failing dotted path to its corrected value "
            '(example: {"age": 30, "items.0.qty": 1}). '
            "Do NOT include fields that are not listed. No markdown, no explanation."
        )
        body = "Failing fields:\n" + "\n".join(issue_lines)

    return [
        {"role": "system", "content": instruction},
        {"role": "user", "content": body},
    ]


def apply_patch(
    raw_dict: Any,
    patch: Any,
    allowed_locs: list[Loc],
) -> Any:
    """
    Merge an LLM repair patch onto a copy of `raw_dict`.
    - If `()` is in `allowed_locs` (root/model-level error), return `patch` directly.
    - Otherwise, ONLY update paths explicitly present in `allowed_locs`.
      Any extra/hallucinated keys from the LLM are ignored.
    """
    if () in allowed_locs:
        return patch

    if not isinstance(raw_dict, (dict, list)) or not isinstance(patch, dict):
        return raw_dict

    updated = copy.deepcopy(raw_dict)
    for loc in allowed_locs:
        key = format_loc(loc)
        if key in patch:
            _set_at_loc(updated, loc, patch[key])
    return updated