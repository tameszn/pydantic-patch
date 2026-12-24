from dataclasses import dataclass, field


@dataclass
class RetryPolicy:
    models: list[str] = field(default_factory=lambda: ["default"])
    max_llm_repairs_per_model: int = 2
    max_total_llm_calls: int = 4
    run_deterministic_first: bool = True
    # Safe by default: never let a model make up data or rewrite everything.
    allow_fill_missing: bool = False
    allow_full_rewrite: bool = False

    def __post_init__(self) -> None:
        if not self.models:
            raise ValueError("models must contain at least one model id")
        if self.max_llm_repairs_per_model < 0 or self.max_total_llm_calls < 0:
            raise ValueError("retry budgets cannot be negative")


def next_model_index(current_index: int, policy: RetryPolicy) -> int | None:
    next_index = current_index + 1
    if next_index < len(policy.models):
        return next_index
    return None