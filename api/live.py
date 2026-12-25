"""Call Groq with a key supplied for one request. The key is never stored."""

from pydantic_patch.adapters import HttpModelCaller


class KeyedCaller:
    def __init__(self, key: str) -> None:
        self._key = key
        self._http = HttpModelCaller(
            base_url="https://api.groq.com/openai/v1",
            api_key=key,
            extra_headers={"User-Agent": "pydantic-patch/0.2"},
        )

    def complete(self, model: str, messages: list[dict[str, str]]) -> str:
        try:
            return self._http.complete(model.removeprefix("groq:"), messages)
        except Exception as err:  # noqa: BLE001 - keep the key out of stored errors
            raise RuntimeError(str(err).replace(self._key, "***")[:300]) from None
