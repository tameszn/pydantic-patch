import json
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from pydantic_patch.detect import detect, is_syntax_repaired, parse_json
from pydantic_patch.fix_det import apply_deterministic_fixes, is_ambiguous_date
from pydantic_patch.fix_llm import apply_patch, build_repair_messages, format_loc
from pydantic_patch.llm import ModelCaller
from pydantic_patch.models import DetectResult, FailureKind, FieldError, Loc
from pydantic_patch.policy import RetryPolicy, next_model_index


@dataclass
class AttemptRecord:
    step: int
    model: str
    stage: str  # "initial" | "det_fix" | "llm_repair" | "llm_error"
    ok: bool
    kind: FailureKind | None = None
    error_locs: list[str] = field(default_factory=list)
    error_codes: list[str] = field(default_factory=list)


@dataclass
class Change:
    """One line of the repair receipt."""

    path: str
    before: Any
    after: Any
    by: str  # "rule" | "model"


@dataclass
class GuardResult:
    ok: bool
    data: Any = None
    model_used: str | None = None
    llm_calls: int = 0
    det_fixes: int = 0
    escalations: int = 0
    last_detect: DetectResult | None = None
    history: list[AttemptRecord] = field(default_factory=list)
    changes: list[Change] = field(default_factory=list)
    stop_reason: str | None = None  # None when ok
    error: str | None = None  # message from a failed provider call


def _value_at(data: Any, loc: Loc) -> Any:
    for part in loc:
        try:
            data = data[part]
        except (KeyError, IndexError, TypeError):
            return None
    return data


def _diff(before: Any, after: Any, locs: list[Loc], by: str) -> list[Change]:
    changes = []
    for loc in locs:
        old, new = _value_at(before, loc), _value_at(after, loc)
        if old != new:
            changes.append(Change(format_loc(loc), old, new, by))
    return changes


def _blocked_reason(errors: list[FieldError], policy: RetryPolicy) -> str | None:
    """Why a model must not be asked to fix these errors, or None if it may."""
    if not policy.allow_fill_missing and any(
        e.code == "missing" or (e.loc and e.bad_value is None) for e in errors
    ):
        return "missing_value"
    if not policy.allow_full_rewrite and any(
        e.code != "missing" and (not e.loc or isinstance(e.bad_value, dict)) for e in errors
    ):
        return "needs_full_rewrite"
    return None


def _record(step: int, model: str, stage: str, res: DetectResult) -> AttemptRecord:
    return AttemptRecord(
        step=step,
        model=model,
        stage=stage,
        ok=res.ok,
        kind=res.kind,
        error_locs=[format_loc(e.loc) for e in res.errors],
        error_codes=[e.code for e in res.errors],
    )


def guard(
    schema: type[BaseModel],
    raw_text: str,
    caller: ModelCaller,
    policy: RetryPolicy | None = None,
) -> GuardResult:
    policy = policy or RetryPolicy()
    model_idx = 0
    llm_calls = 0
    det_fixes = 0
    escalations = 0
    repairs_on_model = 0

    current_text = raw_text  # last text seen, used when nothing could be parsed
    res = detect(schema, current_text)
    history = [_record(1, policy.models[model_idx], "initial", res)]
    changes: list[Change] = []
    stop_reason: str | None = None
    error: str | None = None
    if res.raw_dict is not None and is_syntax_repaired(raw_text):
        changes.append(Change("<syntax>", None, None, "rule"))

    while not res.ok:
        # 1. Free fixes first, before spending money on the LLM.
        if policy.run_deterministic_first and res.kind == "schema" and res.raw_dict is not None:
            patched_dict, fixed_locs = apply_deterministic_fixes(schema, res.raw_dict, res.errors)
            if fixed_locs:
                det_fixes += len(fixed_locs)
                changes += _diff(res.raw_dict, patched_dict, fixed_locs, "rule")
                res = detect(schema, json.dumps(patched_dict, default=str))
                history.append(
                    _record(len(history) + 1, policy.models[model_idx], "det_fix", res)
                )
                if res.ok:
                    break

        # 2. Cases where guessing would be wrong.
        if any(e.code == "truncated" for e in res.errors):
            stop_reason = "truncated"
            break
        if any(is_ambiguous_date(e) for e in res.errors):
            stop_reason = "ambiguous_date"
            break
        stop_reason = _blocked_reason(res.errors, policy)
        if stop_reason:
            break

        # 3. Stop if LLM repairs are turned off or the total limit is reached.
        if policy.max_llm_repairs_per_model <= 0 or llm_calls >= policy.max_total_llm_calls:
            stop_reason = "budget_exhausted"
            break

        # 4. Move to the next model when this one has used its tries.
        if repairs_on_model >= policy.max_llm_repairs_per_model:
            next_idx = next_model_index(model_idx, policy)
            if next_idx is None:
                stop_reason = "provider_error" if error else "models_exhausted"
                break
            model_idx = next_idx
            escalations += 1
            repairs_on_model = 0

        model_name = policy.models[model_idx]
        allowed_locs: list[Loc] = [e.loc for e in res.errors]
        base_payload = res.raw_dict if res.raw_dict is not None else current_text
        messages = build_repair_messages(base_payload, res.errors)

        llm_calls += 1
        repairs_on_model += 1
        try:
            patch_text = caller.complete(model_name, messages)
        except Exception as err:  # noqa: BLE001 - any provider failure: keep history, try next model
            error = str(err)
            history.append(_record(len(history) + 1, model_name, "llm_error", res))
            repairs_on_model = policy.max_llm_repairs_per_model
            if llm_calls >= policy.max_total_llm_calls or (
                next_model_index(model_idx, policy) is None
            ):
                stop_reason = "provider_error"
                break
            continue
        error = None

        patch_obj, _ = parse_json(patch_text)
        if res.raw_dict is None:
            current_text = patch_text
            res = detect(schema, current_text)
            changes.append(Change("<root>", None, res.raw_dict, "model"))
        elif patch_obj is not None:
            merged = apply_patch(res.raw_dict, patch_obj, allowed_locs)
            changes += _diff(res.raw_dict, merged, allowed_locs, "model")
            res = detect(schema, json.dumps(merged, default=str))
        # An unreadable reply is ignored, so the data we already have is kept.

        history.append(_record(len(history) + 1, model_name, "llm_repair", res))

    return GuardResult(
        ok=res.ok,
        data=res.data if res.ok else None,
        model_used=policy.models[model_idx] if res.ok else None,
        llm_calls=llm_calls,
        det_fixes=det_fixes,
        escalations=escalations,
        last_detect=res,
        history=history,
        changes=changes,
        stop_reason=None if res.ok else stop_reason,
        error=None if res.ok else error,
    )