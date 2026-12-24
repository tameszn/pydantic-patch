import json
import os
import re
import urllib.error
import urllib.request

from dotenv import load_dotenv

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None

PROVIDERS = {
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
}

# Some open models write their "thinking" before the answer.
_THOUGHT_RE = re.compile(r"<(thought|think)>.*?</\1>", re.DOTALL)


class ProviderCaller:
    """Calls any provider. Model names look like 'groq:openai/gpt-oss-20b'."""

    def __init__(self, timeout: float = 30.0) -> None:
        self.timeout = timeout
        self.tokens=0

    def complete(self, model: str, messages: list[dict[str, str]]) -> str:
        provider, _, model_id = model.partition(":")
        if provider not in PROVIDERS or not model_id:
            raise ValueError(f"Use 'provider:model', provider in {list(PROVIDERS)}. Got {model!r}")

        base_url, key_name = PROVIDERS[provider]
        api_key = os.environ.get(key_name)
        if not api_key:
            raise RuntimeError(f"Set the {key_name} environment variable first")

        body = {"model": model_id, "messages": messages, "temperature": 0}
        request = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": "pydantic-patch/0.1",
            },
        )

        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                reply = json.load(response)
        except urllib.error.HTTPError as err:
            detail = err.read().decode(errors="replace")[:300]
            raise RuntimeError(f"{provider} returned {err.code}: {detail}") from err
        
        self.tokens += reply.get("usage", {}).get("total_tokens", 0)
        text = reply["choices"][0]["message"].get("content") or ""
        return _THOUGHT_RE.sub("", text).strip()