from dataclasses import dataclass, field
from typing import Any, Literal

Loc = tuple[str | int, ...]
FailureKind = Literal["syntax", "schema"]

@dataclass
class FieldError:
    loc: Loc
    code : str
    message: str
    bad_value : Any = None

@dataclass 
class DetectResult:
    ok: bool
    data: Any = None    
    raw_dict: Any = None
    kind: FailureKind | None = None
    errors: list[FieldError] = field(default_factory=list)

