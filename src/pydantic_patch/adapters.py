import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any


class HttpAdapterError(RuntimeError):
    """Raised when an HTTP model request fails or returns an unexpected payload."""


@dataclass
class HttpModelCaller:
    base_url: str = "http://localhost:11434/v1"
    api_key: str | None = field(default_factory=lambda: os.getenv("OPENAI_API_KEY"))
    timeout_s: float = 30.0
    temperature: float = 0.0
    extra_headers: dict[str, str] = field(default_factory=dict)

    def complete(self, model: str, messages: list[dict[str, Any]]) -> str:
        url = f"{self.base_url.rstrip('/')}/chat/completions"
        payload = {
            "model": model,
            "messages": messages,
            "temperature": self.temperature,
        }
        headers = {"Content-Type": "application/json", **self.extra_headers}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise HttpAdapterError(f"HTTP {exc.code} from {url}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise HttpAdapterError(f"Failed to reach {url}: {exc.reason}") from exc

        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise HttpAdapterError(f"Unexpected response shape: {body}") from exc

        if not isinstance(content, str):
            raise HttpAdapterError(f"Expected string message content, got {type(content).__name__}")
        return content