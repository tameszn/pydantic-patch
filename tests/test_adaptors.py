import json
from unittest.mock import MagicMock, patch

import pytest

from pydantic_patch.adapters import HttpAdapterError, HttpModelCaller


def _fake_response(payload: dict) -> MagicMock:
    body = json.dumps(payload).encode("utf-8")
    cm = MagicMock()
    cm.__enter__.return_value.read.return_value = body
    return cm


def test_http_model_caller_returns_content_and_auth_header():
    caller = HttpModelCaller(base_url="http://example.test/v1", api_key="secret")
    fake = _fake_response({"choices": [{"message": {"content": '{"age": 30}'}}]})

    with patch("urllib.request.urlopen", return_value=fake) as mock_open:
        out = caller.complete("gpt-test", [{"role": "user", "content": "fix"}])

    assert out == '{"age": 30}'
    req = mock_open.call_args.args[0]
    assert req.full_url == "http://example.test/v1/chat/completions"
    assert req.headers["Authorization"] == "Bearer secret"


def test_http_model_caller_raises_on_bad_shape():
    caller = HttpModelCaller(base_url="http://example.test/v1", api_key=None)
    fake = _fake_response({"unexpected": True})

    with (
        patch("urllib.request.urlopen", return_value=fake),
        pytest.raises(HttpAdapterError, match="Unexpected response shape"),
    ):
        caller.complete("local-model", [])