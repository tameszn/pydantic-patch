"""Move drifted fields to where the schema wants them.

Declared rules run first. For the rest, a model may only say WHICH old key belongs to
WHICH missing field. The code moves the value, so a model cannot invent data here.
"""

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel


@dataclass(frozen=True)
class Rule:
    target: str  # dotted path in the new schema
    sources: tuple[str, ...]  # one key = rename, several = join


def _get(data: Any, path: str) -> tuple[bool, Any]:
    for part in path.split("."):
        if not isinstance(data, dict) or part not in data:
            return False, None
        data = data[part]
    return True, data


def _set(data: dict, path: str, value: Any) -> bool:
    *parents, last = path.split(".")
    for part in parents:
        data = data.setdefault(part, {})
        if not isinstance(data, dict):
            return False
    if last in data:
        return False  # never overwrite
    data[last] = value
    return True


def _drop(data: dict, path: str) -> None:
    *parents, last = path.split(".")
    for part in parents:
        data = data[part]
    del data[last]


def apply_rules(data: dict, rules: tuple[Rule, ...]) -> list[dict[str, Any]]:
    changes = []
    for rule in rules:
        found = [_get(data, s) for s in rule.sources]
        values = [value for ok, value in found if ok]
        if len(values) != len(rule.sources):
            continue
        if len(values) > 1 and not all(isinstance(v, str) for v in values):
            continue
        value = " ".join(values) if len(values) > 1 else values[0]
        if not _set(data, rule.target, value):
            continue
        for source in rule.sources:
            _drop(data, source)
        changes.append(
            {
                "path": rule.target,
                "from": " + ".join(rule.sources),
                "after": value,
                "tier": 1,
                "kind": "join" if len(values) > 1 else "rename",
            }
        )
    return changes


def unmatched(schema: type[BaseModel], data: dict, prefix: str = "") -> list[dict[str, Any]]:
    """Objects that have both missing required fields and unused keys."""
    groups: list[dict[str, Any]] = []
    missing = [n for n, f in schema.model_fields.items() if f.is_required() and n not in data]
    unused = [k for k in data if k not in schema.model_fields]
    if missing and unused:
        groups.append({"at": prefix, "missing": missing, "unused": unused})
    for name, info in schema.model_fields.items():
        kind, value = info.annotation, data.get(name)
        if isinstance(kind, type) and issubclass(kind, BaseModel) and isinstance(value, dict):
            groups += unmatched(kind, value, f"{prefix}{name}.")
    return groups


def apply_mapping(data: dict, group: dict[str, Any], mapping: Any, tier: int) -> list[dict]:
    """Apply {"old_key": "missing_field"} from a model. Anything else is ignored."""
    if not isinstance(mapping, dict):
        return []
    prefix = group["at"]
    rules = [
        Rule(prefix + new, (prefix + old,))
        for old, new in mapping.items()
        if old in group["unused"] and new in group["missing"]
    ]
    changes = apply_rules(data, tuple(rules))
    for change in changes:
        change.update(tier=tier, kind="model-mapped")
    return changes
