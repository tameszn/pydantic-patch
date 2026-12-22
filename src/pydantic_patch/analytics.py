from collections import Counter
from dataclasses import dataclass, field

from pydantic_patch.guard import GuardResult


@dataclass
class RunEvent:
    schema_name: str
    ok: bool
    model_used: str | None
    llm_calls: int
    det_fixes: int
    escalations: int
    error_locs: list[str] = field(default_factory=list)
    error_codes: list[str] = field(default_factory=list)


@dataclass
class FieldDrift:
    loc: str
    failure_rate: float  # fraction of runs where this loc failed (0.0 to 1.0)
    top_code: str | None
    suggested_hint: str


def record_run(events: list[RunEvent], schema_name: str, result: GuardResult) -> RunEvent:
    seen_locs: set[str] = set()
    locs: list[str] = []
    codes: list[str] = []

    for attempt in result.history:
        for loc in attempt.error_locs:
            if loc and loc not in seen_locs:
                seen_locs.add(loc)
                locs.append(loc)

    if result.last_detect is not None:
        for err in result.last_detect.errors:
            loc = ".".join(str(p) for p in err.loc) if err.loc else "<root>"
            if loc not in seen_locs:
                seen_locs.add(loc)
                locs.append(loc)
            codes.append(err.code)

    event = RunEvent(
        schema_name=schema_name,
        ok=result.ok,
        model_used=result.model_used,
        llm_calls=result.llm_calls,
        det_fixes=result.det_fixes,
        escalations=result.escalations,
        error_locs=locs,
        error_codes=codes,
    )
    events.append(event)
    return event


def _hint_for_code(loc: str, code: str | None) -> str:
    if code in {"date_parsing", "datetime_parsing", "date_from_datetime_parsing"}:
        return f"Add ISO-8601 (YYYY-MM-DD) format and examples to Field(description=...) for {loc}."
    if code == "literal_error":
        return f"List exact allowed values in Field(description=...) or prompt for {loc}."
    if code == "missing":
        return f"Clarify whether {loc} is required or optional with a default/example."
    if loc == "<root>":
        return "Document cross-field invariants explicitly in the prompt or model docstring."
    return f"Add concrete Field(examples=[...]) and constraints for {loc}."


def summarize_drift(events: list[RunEvent], schema_name: str | None = None) -> list[FieldDrift]:
    scoped = [e for e in events if schema_name is None or e.schema_name == schema_name]
    total_runs = len(scoped)
    if total_runs == 0:
        return []

    loc_run_counts: Counter[str] = Counter()
    loc_code_counts: dict[str, Counter[str]] = {}

    for ev in scoped:
        for loc in set(ev.error_locs):
            loc_run_counts[loc] += 1
        for loc, code in zip(ev.error_locs, ev.error_codes, strict=False):
            loc_code_counts.setdefault(loc, Counter())[code] += 1

    report: list[FieldDrift] = []
    for loc, count in loc_run_counts.most_common():
        codes = loc_code_counts.get(loc)
        top_code = codes.most_common(1)[0][0] if codes else None
        report.append(
            FieldDrift(
                loc=loc,
                failure_rate=count / total_runs,
                top_code=top_code,
                suggested_hint=_hint_for_code(loc, top_code),
            )
        )
    return report