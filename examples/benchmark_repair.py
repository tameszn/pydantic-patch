import copy
import json
import time
from typing import Literal

from pydantic import BaseModel, Field

from pydantic_patch import guard
from pydantic_patch.detect import detect
from pydantic_patch.policy import RetryPolicy
from pydantic_patch.providers import ProviderCaller

try:
    from dotenv import load_dotenv
except ImportError:  
    load_dotenv = None

if load_dotenv:
    load_dotenv()

MODEL = "groq:openai/gpt-oss-20b"
PAUSE_SECONDS = 5  # helps avoid free-plan rate limits


class Item(BaseModel):
    name: str
    qty: int = Field(gt=0)
    price: float = Field(gt=0)


class Order(BaseModel):
    order_id: str
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    status: Literal["pending", "shipped", "delivered"]
    items: list[Item]


GOOD = {
    "order_id": "ORD-1",
    "currency": "USD",
    "status": "shipped",
    "items": [{"name": f"Part {i}", "qty": 2, "price": 10.5 + i} for i in range(10)],
}


def broken(path: list, value: object) -> dict:
    """A copy of GOOD with one value damaged."""
    order = copy.deepcopy(GOOD)
    target = order
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return order


# Each mistake has only one sensible correction: the value in GOOD.
CASES = [
    broken(["currency"], "US Dollars"),
    broken(["currency"], "usd"),
    broken(["status"], "has been shipped"),
    broken(["status"], "SHIPPED"),
    broken(["items", 0, "qty"], "two"),
    broken(["items", 7, "qty"], "2 units"),
]


def full_retry(raw: str, caller: ProviderCaller) -> object:
    errors = detect(Order, raw).errors
    problems = "\n".join(f"- {e.loc}: {e.message}" for e in errors)
    messages = [
        {"role": "system", "content": "Return ONLY the full corrected JSON object."},
        {"role": "user", "content": f"JSON:\n{raw}\n\nErrors:\n{problems}"},
    ]
    return detect(Order, caller.complete(MODEL, messages)).data


def patch_repair(raw: str, caller: ProviderCaller) -> object:
    policy = RetryPolicy(models=[MODEL], max_llm_repairs_per_model=1)
    return guard(Order, raw, caller, policy).data


def run(name: str, method) -> None:
    caller = ProviderCaller()
    correct, errors, seconds = 0, 0, 0.0
    expected = Order.model_validate(GOOD)

    for case in CASES:
        start = time.perf_counter()
        try:
            correct += method(json.dumps(case), caller) == expected
        except Exception as err:  # noqa: BLE001 - keep going if one call fails
            errors += 1
            print(f"  {name} error: {err}")
        seconds += time.perf_counter() - start
        time.sleep(PAUSE_SECONDS)

    print(
        f"{name:<11} correct={correct}/{len(CASES)} tokens={caller.tokens} "
        f"avg_seconds={seconds / len(CASES):.2f} errors={errors}"
    )


if __name__ == "__main__":
    run("full_retry", full_retry)
    run("patch", patch_repair)