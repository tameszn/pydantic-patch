from dotenv import load_dotenv
from pydantic import BaseModel, Field

from pydantic_patch import guard
from pydantic_patch.policy import RetryPolicy
from pydantic_patch.providers import ProviderCaller

load_dotenv()

class Order(BaseModel):
    order_id: str
    currency: str = Field(pattern=r"^[A-Z]{3}$")


# First model is tried first. The second is the backup.
policy = RetryPolicy(
    models=["groq:openai/gpt-oss-20b", "gemini:gemma-4-31b-it"],
    max_llm_repairs_per_model=1,
)

bad = '{"order_id": "ORD-1", "currency": "US Dollars"}'
result = guard(Order, bad, ProviderCaller(), policy)

print("ok:", result.ok)
print("data:", result.data)
print("model:", result.model_used, "| AI calls:", result.llm_calls)