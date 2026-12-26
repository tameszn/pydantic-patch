"""Drop-in model endpoint: app -> pydantic-patch -> model provider.

Point an OpenAI-style client's base URL at /v1. Answers that asked for JSON are checked and
safely repaired (syntax, key naming style). Nothing is guessed and no extra model calls are
made. Streams are passed through unchanged and only checked after they end.
"""

import json
import os
import time
from typing import Any

import httpx
from fastapi import APIRouter, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from api import pipeline, schemaless, store
from api.dynamic import SchemaError, build_model
from api.models_mock import MockCaller

router = APIRouter()
TRANSPORT: httpx.AsyncBaseTransport | None = None  # tests replace the network here


class _RenameOnly:
    """Allows 'userName' -> 'user_name'. Never proposes values."""

    def complete(self, model: str, messages: list[dict[str, str]]) -> str:
        if messages[-1]["content"].startswith("MAP_KEYS"):
            return MockCaller().complete("mock-small", messages)
        return "{}"


def _upstream() -> str:
    # Set by the operator only. A request must never choose where the server connects.
    return os.getenv("UPSTREAM_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")


def _wants(body: dict) -> tuple[bool, dict | None]:
    fmt = body.get("response_format") or {}
    if fmt.get("type") == "json_schema":
        return True, (fmt.get("json_schema") or {}).get("schema")
    return fmt.get("type") == "json_object", None


def check(content: str, wants_json: bool, schema: dict | None, cut: bool) -> dict[str, Any]:
    """Return a run record for one answer."""
    if wants_json and schema:
        try:
            model = build_model(schema)
        except SchemaError:
            wants_json = False  # a schema we cannot read is not judged
        else:
            result = pipeline.run(model.__name__, content, caller=_RenameOnly(), custom_model=model)
            result["mode"] = "rules"
    if wants_json and not schema:
        result = schemaless.run(content)
    if not wants_json:
        result = schemaless.run(json.dumps(content))  # plain text: only a cut-off can fail
        result["schema_name"] = "text"
    if wants_json and result["resolution"] == "untouched" and not _strict(content):
        result["resolution"] = "tier1"  # it only parsed after a syntax fix
    if cut:
        result.update(status="partial", resolution="partial", stop_reason="hit_token_limit",
                      partial_data=result["data"] or result["partial_data"], data=None,
                      lost=result["lost"] or ["end of text"])
    return result


def _record(session: str, content: str, result: dict, schema: dict | None) -> None:
    request = {"schema_name": result["schema_name"][:80], "payload": content[:50_000] or "(empty)"}
    if schema and result["schema_name"] not in ("Schemaless", "text"):
        request["json_schema"] = schema
    store.save(session, request, result)


def _repaired(content: str, result: dict) -> str:
    return content if result["resolution"] == "untouched" else json.dumps(result["data"])


def _strict(text: str) -> bool:
    try:
        json.loads(text)
    except (ValueError, RecursionError):
        return False
    return True


def _reject(result: dict) -> JSONResponse:
    reason = result["stop_reason"] or result["status"]
    paths = ", ".join(result["lost"] or [e["loc"] for e in result["errors"]])
    # Same shape and code as the provider's own JSON failure, so existing retries handle it.
    return JSONResponse(status_code=400, headers={"x-pydantic-patch": result["status"]}, content={
        "error": {"message": f"pydantic-patch held back this answer: {reason} {paths}".strip(),
                  "type": "invalid_request_error", "code": "json_validate_failed"}})


@router.post("/s/{key}/v1/chat/completions")  # private history, set by base URL alone
@router.post("/v1/chat/completions")
async def chat(
    request: Request,
    authorization: str = Header(default=""),
    x_session_id: str = Header(default="", max_length=64),
    key: str = "",
) -> Response:
    if key and not 16 <= len(key) <= 64:
        return JSONResponse({"error": {"message": "Copy the private address from the console"}},
                            status_code=400)
    x_session_id = key or x_session_id
    try:
        body = await request.json()
        wants_json, schema = _wants(body)
    except (ValueError, AttributeError):
        return JSONResponse({"error": {"message": "Body must be a JSON object"}}, status_code=400)
    if not authorization:  # the server's own key is never lent to callers here
        return JSONResponse({"error": {"message": "Send your provider API key"}}, status_code=401)

    client = httpx.AsyncClient(transport=TRANSPORT, timeout=httpx.Timeout(120, connect=10))
    outgoing = client.build_request(
        "POST", f"{_upstream()}/chat/completions", json=body,
        headers={"Authorization": authorization, "User-Agent": "pydantic-patch"})
    try:
        reply = await client.send(outgoing, stream=True)
    except httpx.HTTPError:
        await client.aclose()
        return JSONResponse({"error": {"message": "Model provider unreachable"}}, status_code=502)

    if body.get("stream") and reply.status_code == 200:
        return StreamingResponse(_watch(client, reply, x_session_id, wants_json, schema),
                                 media_type="text/event-stream")
    try:
        await reply.aread()
    finally:
        await client.aclose()
    keep = {k: v for k, v in reply.headers.items()
            if k.lower().startswith(("retry-after", "x-ratelimit"))}
    passthrough = Response(reply.content, reply.status_code, headers=keep,
                           media_type=reply.headers.get("content-type"))
    try:
        data = reply.json()
    except ValueError:
        return passthrough

    if reply.status_code == 400 and wants_json:  # provider rejected its own model's JSON
        failed = (data.get("error") or {}).get("failed_generation")
        if isinstance(failed, str):
            result = check(failed, True, schema, False)
            _record(x_session_id, failed, result, schema)
            if result["status"] == "passed":
                return JSONResponse(headers={"x-pydantic-patch": "repaired"}, content={
                    "id": "pydantic-patch-repaired", "object": "chat.completion",
                    "created": int(time.time()), "model": body.get("model", ""),
                    "choices": [{"index": 0, "finish_reason": "stop", "message": {
                        "role": "assistant", "content": _repaired(failed, result)}}],
                    "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}})
        return passthrough
    if reply.status_code != 200:
        return passthrough

    changed, flag = False, "passed"
    for choice in data.get("choices", []):
        content = (choice.get("message") or {}).get("content")
        if not isinstance(content, str) or not content:
            continue  # tool calls are not checked
        cut = choice.get("finish_reason") == "length"
        result = check(content, wants_json, schema, cut)
        _record(x_session_id, content, result, schema)
        if result["status"] != "passed":
            if wants_json:
                return _reject(result)
            flag = "cut-off"
        elif wants_json and (new := _repaired(content, result)) != content:
            choice["message"]["content"], changed, flag = new, True, "repaired"
    if changed:
        return JSONResponse(data, headers={**keep, "x-pydantic-patch": flag})
    passthrough.headers["x-pydantic-patch"] = flag
    return passthrough


async def _watch(client, reply, session: str, wants_json: bool, schema: dict | None):
    parts: list[str] = []
    finish, buffer = None, b""
    try:
        async for chunk in reply.aiter_bytes():
            yield chunk
            buffer += chunk
            *lines, buffer = buffer.split(b"\n")
            for line in lines:
                if not line.startswith(b"data:"):
                    continue
                try:
                    choice = json.loads(line[5:])["choices"][0]
                    parts.append((choice.get("delta") or {}).get("content") or "")
                    finish = choice.get("finish_reason") or finish
                except (ValueError, LookupError, TypeError):
                    continue
    finally:
        await reply.aclose()
        await client.aclose()
        content = "".join(parts)
        if content:
            result = check(content, wants_json, schema, finish in (None, "length"))
            if finish is None:
                result["stop_reason"] = "stream_interrupted"
            _record(session, content, result, schema)
