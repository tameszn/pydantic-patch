"""Adapter around the core engine: recover -> remap -> guard() -> verdict. src/ is unchanged."""

import json
import time
from typing import Any

from pydantic import BaseModel, TypeAdapter, ValidationError

from api.catalog import CATALOG, RULES
from api.models_mock import MockCaller
from api.recover import recover, strip_fences, unclosed
from api.remap import apply_mapping, apply_rules, unmatched
from pydantic_patch import RetryPolicy, guard
from pydantic_patch.detect import parse_json
from pydantic_patch.llm import ModelCaller
from pydantic_patch.providers import ProviderCaller

TIERS = {
    "mock": ["mock-small", "mock-large"],
    "live": ["groq:openai/gpt-oss-20b", "groq:openai/gpt-oss-120b"],
}

_MAP_PROMPT = (
    "Some keys were renamed upstream. Return ONLY a JSON object mapping an unused key to the "
    "missing field it means, e.g. {\"cust_no\": \"id\"}. Omit any key you are unsure about."
)


def _leaves(value: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(value, dict) and value:
        return {k: v for key, item in value.items() for k, v in _leaves(item, f"{prefix}{key}.").items()}
    if isinstance(value, list) and value:
        return {k: v for i, item in enumerate(value) for k, v in _leaves(item, f"{prefix}{i}.").items()}
    return {prefix[:-1]: value}


def _intact(schema: type[BaseModel], data: Any) -> list[str]:
    """Top-level fields and list items that validate on their own."""
    if not isinstance(data, dict):
        return []
    good = []
    for name, info in schema.model_fields.items():
        if name not in data:
            continue
        value = data[name]
        args = getattr(info.annotation, "__args__", ())
        is_list = isinstance(value, list) and getattr(info.annotation, "__origin__", None) is list
        targets = [(f"{name}.{i}", args[0], v) for i, v in enumerate(value)] if is_list else [
            (name, info.annotation, value)
        ]
        for path, kind, item in targets:
            try:
                TypeAdapter(kind).validate_python(item)
                good.append(path)
            except ValidationError:
                pass
    return good


def run(
    schema_name: str,
    payload: str,
    continuation: str = "",
    mode: str = "mock",
    attempts: int = 1,
    caller: ModelCaller | None = None,
    custom_model: type[BaseModel] | None = None,
) -> dict[str, Any]:
    schema = custom_model or CATALOG[schema_name]
    caller = caller or (MockCaller() if mode == "mock" else ProviderCaller())
    models = TIERS[mode]
    started = last = time.perf_counter()
    steps: list[dict[str, Any]] = []
    changes: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    lost: list[str] = []
    provider_error: str | None = None

    def step(stage: str, tier: int, ok: bool, note: str) -> None:
        nonlocal last
        now = time.perf_counter()
        steps.append({"stage": stage, "tier": tier, "ok": ok, "note": note, "ms": round((now - last) * 1000, 3)})
        last = now

    text = payload + continuation
    recovered = recover(text)
    if recovered:
        data, lost = recovered
        step("structural recovery", 0, True, f"cut off; kept complete values, lost {', '.join(lost)}")
    else:
        data, syntax_error = parse_json(strip_fences(text))
        step("parse", 0, syntax_error is None, syntax_error or "JSON read")
        if unclosed(text):
            recovered, lost = True, ["end of text"]

    original = json.loads(json.dumps(data))
    final: Any = None
    ok = False
    stop_reason: str | None = None

    if not isinstance(data, dict):
        stop_reason = "unreadable"
    else:
        ruled = apply_rules(data, () if custom_model else RULES.get(schema_name, ()))
        changes += ruled
        if ruled:
            step("declared remap", 1, True, f"{len(ruled)} field(s) moved by written rules")

        for group in unmatched(schema, data):
            messages = [
                {"role": "system", "content": _MAP_PROMPT},
                {"role": "user", "content": "MAP_KEYS\n" + json.dumps(group)},
            ]
            for tier, model in enumerate(models, start=2):
                for _ in range(attempts):
                    if not group["missing"] or provider_error:
                        break
                    try:
                        reply = caller.complete(model, messages)
                    except Exception as err:  # noqa: BLE001 - any provider failure
                        provider_error = str(err)
                        step("key mapping", tier, False, f"{model}: provider failed")
                        break
                    moved = apply_mapping(data, group, parse_json(reply)[0], tier)
                    changes += moved
                    done = {c["path"].removeprefix(group["at"]) for c in moved}
                    group["missing"] = [m for m in group["missing"] if m not in done]
                    group["unused"] = [k for k in group["unused"] if k in _at(data, group["at"])]
                    step("key mapping", tier, bool(moved), f"{model}: moved {len(moved)} at {group['at'] or '<root>'}")
                provider_error = None

        policy = RetryPolicy(models=models, max_llm_repairs_per_model=attempts,
                             max_total_llm_calls=attempts * len(models))
        result = guard(schema, json.dumps(data), caller, policy)
        ok, stop_reason, provider_error = result.ok, result.stop_reason, result.error
        first = result.history[0]
        errors = [{"loc": c["path"], "type": "schema_drift"} for c in changes if "from" in c]
        errors += [{"loc": loc, "type": code} for loc, code in zip(first.error_locs, first.error_codes, strict=False)]
        for attempt in result.history:
            tier = 1 if attempt.stage in ("initial", "det_fix") else models.index(attempt.model) + 2
            label = {"initial": "validate", "det_fix": "free fix", "llm_repair": "value patch", "llm_error": "value patch"}
            note = ", ".join(attempt.error_locs) or "valid"
            step(label[attempt.stage], tier, attempt.ok, note)
        for change in result.changes:
            if change.path.startswith("<"):
                continue
            tier = 1
            if change.by == "model":  # the tier whose patch cleared this path
                for prev, now in zip(result.history, result.history[1:], strict=False):
                    cleared = change.path in prev.error_locs and change.path not in now.error_locs
                    if now.stage == "llm_repair" and cleared:
                        tier = models.index(now.model) + 2
                        break
            changes.append({"path": change.path, "before": change.before, "after": change.after,
                            "tier": tier, "kind": change.by})
        final = result.data.model_dump(mode="json") if ok else result.last_detect.raw_dict

    if recovered:
        status = "partial"  # something may be missing, so it is never "passed"
    else:
        status = "passed" if ok else "quarantined"
    if status == "partial":
        stop_reason = "truncated_data_lost"
    if provider_error:
        status, stop_reason = "quarantined", "provider_error"
    step("verdict", 0, status == "passed", stop_reason or status)

    top_tier = max((c["tier"] for c in changes), default=0)
    if status != "passed":
        resolution = status
    elif not changes and not recovered:
        resolution = "untouched"
    else:
        resolution = f"tier{max(top_tier, 1)}"

    before, after = _leaves(original), _leaves(final) if final is not None else {}
    return {
        "status": status,
        "resolution": resolution,
        "stop_reason": stop_reason,
        "error": provider_error,
        "schema_name": schema_name,
        "mode": mode,
        "data": final if status == "passed" else None,
        "partial_data": final if status == "partial" else None,
        "original": original,
        "intact": _intact(schema, final),
        "lost": lost,
        "changes": changes,
        "errors": errors,
        "steps": steps,
        "untouched_values": sum(1 for k, v in before.items() if k in after and after[k] == v),
        "input_values": len(before),
        "latency_ms": round((time.perf_counter() - started) * 1000, 3),
    }


def _at(data: dict, prefix: str) -> dict:
    for part in prefix.split(".")[:-1]:
        data = data[part]
    return data

