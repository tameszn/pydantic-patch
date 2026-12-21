import json
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from pydantic_patch.detect import detect
from pydantic_patch.fix_det import apply_deterministic_fixes
from pydantic_patch.fix_llm import apply_patch, build_repair_messages, format_loc
from pydantic_patch.llm import ModelCaller
from pydantic_patch.models import DetectResult, FailureKind, Loc
from pydantic_patch.policy import RetryPolicy, next_model_index


@dataclass
class AttemptRecord:
    step: int
    model: str
    stage: str               # "initial" | "det_fix" | "llm_repair"
    ok: bool
    kind: FailureKind | None = None
    error_locs: list[str] = field(default_factory=list)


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
    step = 0
    history: list[AttemptRecord] = []

    current_text = raw_text
    res = detect(schema, current_text)
    step += 1
    history.append(
        AttemptRecord(
            step=step,
            model=policy.models[model_idx],
            stage="initial",
            ok=res.ok,
            kind=res.kind,
            error_locs=[format_loc(e.loc) for e in res.errors],
        )
    )

    while not res.ok:
        # 1. Free deterministic pass on schema errors before spending LLM budget.
        if policy.run_deterministic_first and res.kind == "schema" and res.raw_dict is not None:
            patched_dict, fixed_locs = apply_deterministic_fixes(schema, res.raw_dict, res.errors)
            if fixed_locs:
                det_fixes += len(fixed_locs)
                

                current_text = json.dumps(patched_dict, default=str)
                res = detect(schema, current_text)
                step += 1
                history.append(
                    AttemptRecord(
                        step=step,
                        model=policy.models[model_idx],
                        stage="det_fix",
                        ok=res.ok,
                        kind=res.kind,
                        error_locs=[format_loc(e.loc) for e in res.errors],
                    )
                )
                if res.ok:
                    break

        # 2. Check escalation if current model exhausted its repair allowance.
        if repairs_on_model >= policy.max_llm_repairs_per_model:
            next_idx = next_model_index(model_idx, policy)
            if next_idx is None:
                break
            model_idx = next_idx
            escalations += 1
            repairs_on_model = 0

        # 3. Enforce hard total LLM call cap.
        if llm_calls >= policy.max_total_llm_calls:
            break

        model_name = policy.models[model_idx]
        allowed_locs: list[Loc] = [e.loc for e in res.errors]
        base_payload = res.raw_dict if res.raw_dict is not None else current_text
        messages = build_repair_messages(base_payload, res.errors)

        patch_text = caller.complete(model_name, messages)
        llm_calls += 1
        repairs_on_model += 1


        # Reuse tolerant JSON parsing from detect() via a tiny helper if needed:
        from pydantic_patch.detect import parse_json

        patch_obj, _ = parse_json(patch_text)
        if patch_obj is not None and res.raw_dict is not None:
            merged = apply_patch(res.raw_dict, patch_obj, allowed_locs)
            

            current_text = json.dumps(merged, default=str)
        else:
            current_text = patch_text

        res = detect(schema, current_text)
        step += 1
        history.append(
            AttemptRecord(
                step=step,
                model=model_name,
                stage="llm_repair",
                ok=res.ok,
                kind=res.kind,
                error_locs=[format_loc(e.loc) for e in res.errors],
            )
        )
       
    return GuardResult(
        ok=res.ok,
        data=res.data if res.ok else None,
        model_used=policy.models[model_idx] if res.ok else None,
        llm_calls=llm_calls,
        det_fixes=det_fixes,
        escalations=escalations,
        last_detect=res,
        history=history,
    )