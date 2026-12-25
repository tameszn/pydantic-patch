"""Repair broken JSON with no schema: syntax only. Values are never added or guessed."""

import json
import re
import time
from typing import Any

from json_repair import repair_json

from api.recover import recover, strip_fences, unclosed

_FENCED = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def _leaves(value: Any) -> int:
    if isinstance(value, dict):
        return sum(map(_leaves, value.values()))
    if isinstance(value, list):
        return sum(map(_leaves, value))
    return 1


def read(text: str) -> tuple[Any, list[str], str]:
    """Return (data, lost_paths, note). data is None when there is no JSON to read."""
    fenced = _FENCED.search(text)
    body = strip_fences(fenced[1] if fenced else text)
    try:
        return json.loads(body), [], "valid JSON"
    except (json.JSONDecodeError, RecursionError):
        pass
    if found := recover(body):
        return found[0], found[1], "cut off; kept complete values"
    if "{" not in body and "[" not in body:
        return None, [], "no JSON found"
    try:
        data = repair_json(body, return_objects=True)
    except Exception:  # noqa: BLE001 - repair is best effort
        data = None
    if not isinstance(data, (dict, list)):
        return None, [], "could not be read"
    if unclosed(body):
        return data, ["end of text"], "cut off; the last value may be incomplete"
    return data, [], "syntax repaired"


def run(payload: str, continuation: str = "") -> dict[str, Any]:
    started = time.perf_counter()
    data, lost, note = read(payload + continuation)
    status = "quarantined" if data is None else "partial" if lost else "passed"
    resolution = status
    if status == "passed":
        resolution = "untouched" if note == "valid JSON" else "tier1"
    ms = round((time.perf_counter() - started) * 1000, 3)
    values = _leaves(data) if data is not None else 0
    changes = []
    if resolution == "tier1":
        changes = [{"path": "<document>", "before": "broken syntax", "after": "valid JSON",
                    "tier": 1, "kind": "syntax"}]
    return {
        "status": status,
        "resolution": resolution,
        "stop_reason": {"partial": "truncated_data_lost", "quarantined": "unreadable"}.get(status),
        "error": None,
        "schema_name": "Schemaless",
        "mode": "rules",
        "data": data if status == "passed" else None,
        "partial_data": data if status == "partial" else None,
        "original": data,
        "intact": [],
        "lost": lost,
        "changes": changes,
        "errors": [],
        "steps": [{"stage": "syntax", "tier": 0 if resolution == "untouched" else 1,
                   "ok": status == "passed", "note": note, "ms": ms}],
        "untouched_values": values,
        "input_values": values,
        "latency_ms": ms,
    }
