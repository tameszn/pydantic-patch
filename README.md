# pydantic-patch

LLMs asked for JSON sometimes return something your Pydantic model rejects: a stray code fence, a trailing comma, `OrderID` where you expected `order_id`, or a reply that stops halfway.

`pydantic-patch` repairs what it can safely repair and holds back the rest, so your app does not treat incomplete data as complete. It records each checked result, so you can see what keeps failing.

**Live demo:** https://pydantic-patch.onrender.com

## How it works

1. **Read** the output, fixing syntax problems and detecting cut-off replies.
2. **Validate** it against your schema, if you provide one.
3. **Repair** with rules first. Where a model is enabled, it is asked only about what failed.
4. **Return** a clear result: passed, partial or rejected.

A missing value is not filled in by default, and a cut-off reply is never marked as passed. A repair can still be wrong, especially when a model writes a value, so passing validation does not mean the data is correct.

## Ways to use it

### In front of your model

For apps using OpenAI-style chat completions with JSON mode or JSON schema. Copy your private address from the console (**API / Python snippet**) and use it as the client's base URL:

```text
https://pydantic-patch.onrender.com/s/<your-id>/v1
```

- Syntax and key naming differences are repaired. No extra model calls are made.
- An unsafe answer returns `400 json_validate_failed`, so your existing error handling runs.
- Plain text passes through. Replies cut off at the token limit are flagged.
- Streams are checked after they finish, but not changed.
- Tool calls are not checked, and the Responses API is not supported.

The hosted server forwards to Groq. For another OpenAI-compatible provider, run your own copy with `UPSTREAM_BASE_URL` set.

### One output at a time

Paste it into the console, or send it to `POST /ingest`:

```json
{"payload": "<model output>", "schema_text": "<optional schema>"}
```

The schema can be a simple Pydantic class, type shorthand such as `{"total": "number"}`, or JSON Schema. Class code is parsed, never executed. Custom validators and some advanced types are not supported, so keep validating in your app.

| Status | Meaning |
|---|---|
| `200` | Passed. Use `data` |
| `202` | Partial. Something was cut off |
| `422` | Rejected. It could not be read or did not match |
| `502` | The model provider failed |

Without a model key, only rules are used. To enable model repair, send a Groq key in `X-API-Key`. Add an `X-Session-ID` header if you want the run saved.

### As a Python library

The core `guard()` function can be used without the server, with your own model caller. See [`examples/`](examples/).

## Run it yourself

```bash
docker run --rm -p 127.0.0.1:8000:8000 -v pp-data:/data ghcr.io/tameszn/pydantic-patch:latest
```

Open http://localhost:8000.

## Data and privacy

On the hosted demo, your payloads and provider key pass through the server. Keys are not stored. Saved runs, including model answers, are visible to the server owner and to anyone who has your private address or session ID.

Run your own copy for sensitive data. The free hosted instance can be slow to wake and may lose history on restart.

## License

MIT
