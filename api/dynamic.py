"""Turn a caller's JSON Schema into a Pydantic model.

Anything unsupported is rejected, so validation is never silently weaker than asked.
Custom Python validators are not part of JSON Schema and cannot be sent this way.
"""

import json
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, create_model

_META = {"title", "description", "default", "examples", "$defs"}
_LIMITS = {
    "minimum": "ge", "maximum": "le", "exclusiveMinimum": "gt", "exclusiveMaximum": "lt",
    "multipleOf": "multiple_of", "minLength": "min_length", "maxLength": "max_length",
    "pattern": "pattern", "minItems": "min_length", "maxItems": "max_length",
}
_SCALARS = {"string": str, "number": float, "integer": int, "boolean": bool}
_FORMATS = {"date": date, "date-time": datetime}
MAX_BYTES, MAX_DEPTH, MAX_FIELDS = 20_000, 6, 100


class SchemaError(ValueError):
    pass


def build_model(schema: dict[str, Any]) -> type[BaseModel]:
    if len(json.dumps(schema)) > MAX_BYTES:
        raise SchemaError("Schema is too large")
    if schema.get("type") != "object" or not schema.get("properties"):
        raise SchemaError("The top level must be an object with properties")
    defs = schema.get("$defs", {})
    count = 0

    def model(node: dict, depth: int) -> type[BaseModel]:
        nonlocal count
        extra = node.keys() - _META - {"type", "properties", "required", "additionalProperties"}
        if extra or node.get("additionalProperties") not in (None, True, False):
            raise SchemaError(f"Unsupported object keywords: {sorted(extra) or 'additionalProperties'}")
        fields: dict[str, Any] = {}
        required = set(node.get("required", []))
        for name, child in node["properties"].items():
            count += 1
            if count > MAX_FIELDS:
                raise SchemaError("Too many fields")
            if name.startswith(("_", "model_")) or hasattr(BaseModel, name):
                raise SchemaError(f"Field name '{name}' is reserved by Pydantic")
            default = ... if name in required else child.get("default")
            fields[name] = (kind(child, depth + 1), default)
        config = ConfigDict(extra="forbid") if node.get("additionalProperties") is False else None
        return create_model(str(node.get("title") or "Model"), __config__=config, **fields)

    def kind(node: Any, depth: int) -> Any:
        if depth > MAX_DEPTH:
            raise SchemaError("Schema is nested too deeply (or refers to itself)")
        if not isinstance(node, dict):
            raise SchemaError("Each property must be a schema object")
        if "$ref" in node:
            target = node["$ref"].removeprefix("#/$defs/")
            if target not in defs:
                raise SchemaError(f"Unknown reference {node['$ref']}")
            return kind(defs[target], depth + 1)
        if "anyOf" in node:
            others = [o for o in node["anyOf"] if o != {"type": "null"}]
            if len(others) != 1 or len(node["anyOf"]) != 2:
                raise SchemaError("Only 'X or null' unions are supported")
            return kind(others[0], depth + 1) | None
        if "enum" in node or "const" in node:
            values = node.get("enum", [node.get("const")])
            return Literal[tuple(values)]
        name = node.get("type")
        if name == "object" and "properties" in node:
            return model(node, depth)
        limits = {_LIMITS[k]: v for k, v in node.items() if k in _LIMITS}
        allowed = _META | _LIMITS.keys() | {"type"}
        if name == "array" and "items" in node:
            base: Any = list[kind(node["items"], depth + 1)]
            allowed |= {"items"}
        elif name == "string" and node.get("format") in _FORMATS:
            base = _FORMATS[node["format"]]
            allowed |= {"format"}
        elif name in _SCALARS:
            base = _SCALARS[name]
        else:
            raise SchemaError(f"Unsupported type: {name!r}")
        if extra := node.keys() - allowed:
            raise SchemaError(f"Unsupported keywords: {sorted(extra)}")
        return Annotated[base, Field(**limits)] if limits else base

    try:
        return model(schema, 0)
    except SchemaError:
        raise
    except Exception as err:
        raise SchemaError(f"Could not read the schema: {err}") from err
