"""Read an expected schema written as JSON Schema, type shorthand or Pydantic class code.

Python code is only parsed (ast). It is never imported or executed.
"""

import ast
import json
from typing import Any

from api.dynamic import SchemaError

MAX_TEXT = 10_000
_TYPES = {
    "str": "string", "string": "string", "int": "integer", "integer": "integer",
    "float": "number", "number": "number", "bool": "boolean", "boolean": "boolean",
    "date": "date", "datetime": "date-time",
}
_FIELD_ARGS = {"ge": "minimum", "le": "maximum", "gt": "exclusiveMinimum",
               "lt": "exclusiveMaximum", "pattern": "pattern", "description": "description"}


def _scalar(name: str) -> dict[str, Any]:
    kind = _TYPES[name]
    return {"type": "string", "format": kind} if kind.startswith("date") else {"type": kind}


def _optional(node: dict) -> dict:
    return {"anyOf": [node, {"type": "null"}]}


def _from_shorthand(value: Any, title: str, depth: int = 0) -> dict:
    if depth > 6:
        raise SchemaError("Schema is nested too deeply")
    if isinstance(value, str):
        name = value.strip().lower()
        optional = name.endswith("?")
        name = name.rstrip("?")
        if name not in _TYPES:
            raise SchemaError(f"Unknown type {value!r}. Use string, number, integer, boolean, date")
        return _optional(_scalar(name)) if optional else _scalar(name)
    if isinstance(value, list) and len(value) == 1:
        return {"type": "array", "items": _from_shorthand(value[0], title, depth + 1)}
    if isinstance(value, dict) and value:
        props = {k: _from_shorthand(v, k.title(), depth + 1) for k, v in value.items()}
        required = [k for k, v in value.items() if not (isinstance(v, str) and v.endswith("?"))]
        return {"type": "object", "title": title, "properties": props, "required": required}
    raise SchemaError('Write lists as ["string"] and objects with at least one field')


def _from_python(code: str) -> dict:
    classes: dict[str, dict] = {}

    def name_of(node: ast.expr) -> str:
        return node.id if isinstance(node, ast.Name) else getattr(node, "attr", "")

    def kind(node: ast.expr) -> dict:
        or_none = isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr)
        if or_none and isinstance(node.right, ast.Constant) and node.right.value is None:
            return _optional(kind(node.left))
        if isinstance(node, ast.Subscript):
            outer = name_of(node.value)
            if outer in ("list", "List"):
                return {"type": "array", "items": kind(node.slice)}
            if outer == "Optional":
                return _optional(kind(node.slice))
            if outer == "Literal":
                items = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
                return {"enum": [ast.literal_eval(i) for i in items]}
        name = name_of(node)
        if name in classes:
            return {"$ref": f"#/$defs/{name}"}
        if name in _TYPES:
            return _scalar(name)
        raise SchemaError(f"Unsupported type: {ast.unparse(node)} (define nested classes first)")

    def field(stmt: ast.AnnAssign) -> tuple[dict, bool]:
        node = kind(stmt.annotation)
        value = stmt.value
        if value is None:
            return node, True
        if isinstance(value, ast.Call) and name_of(value.func) == "Field":
            target = node["anyOf"][0] if "anyOf" in node else node
            required = not value.args or ast.literal_eval(value.args[0]) is Ellipsis
            for kw in value.keywords:
                if kw.arg in ("default", "default_factory"):
                    required = False
                elif kw.arg in _FIELD_ARGS:
                    target[_FIELD_ARGS[kw.arg]] = ast.literal_eval(kw.value)
                elif kw.arg in ("min_length", "max_length"):
                    suffix = "Items" if target.get("type") == "array" else "Length"
                    target[kw.arg[:3] + suffix] = ast.literal_eval(kw.value)
                else:
                    raise SchemaError(f"Field({kw.arg}=...) is not supported")
            return node, required
        ast.literal_eval(value)  # plain defaults only
        return node, False

    for block in ast.parse(code).body:
        if isinstance(block, (ast.Import, ast.ImportFrom)):
            continue
        if not isinstance(block, ast.ClassDef) or [name_of(b) for b in block.bases] != ["BaseModel"]:
            raise SchemaError("Only imports and 'class X(BaseModel):' blocks are read")
        props: dict[str, dict] = {}
        required: list[str] = []
        for stmt in block.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                props[stmt.target.id], needed = field(stmt)
                if needed:
                    required.append(stmt.target.id)
            elif not (isinstance(stmt, ast.Pass)
                      or (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant))):
                raise SchemaError("Validators, config and methods are not run here; remove them")
        classes[block.name] = {"type": "object", "title": block.name, "properties": props,
                               "required": required}
    if not classes:
        raise SchemaError("No 'class X(BaseModel):' found")
    *nested, root = classes
    return {**classes[root], "$defs": {n: classes[n] for n in nested}}


def parse_schema(text: str) -> dict[str, Any]:
    text = text.strip()
    if len(text) > MAX_TEXT:
        raise SchemaError("Schema is too large")
    try:
        if text.startswith("{"):
            value = json.loads(text)
            if value.get("type") == "object" and "properties" in value:
                return value
            return _from_shorthand(value, "Expected")
        return _from_python(text)
    except SchemaError:
        raise
    except SyntaxError as err:
        raise SchemaError(f"Could not read the schema (line {err.lineno}): {err.msg}") from err
    except Exception as err:
        raise SchemaError(f"Could not read the schema: {err}") from err


def infer(value: Any, depth: int = 0) -> Any:
    """Guess type shorthand from one sample. The user is expected to check it."""
    if depth > 5:
        return "string?"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, dict):
        return {k: infer(v, depth + 1) for k, v in value.items() if v != {}} or "string?"
    if isinstance(value, list):
        if not value:
            return ["string"]
        if all(isinstance(v, dict) for v in value):
            merged: dict[str, Any] = {}
            for item in value:
                merged.update(item)
            out = infer(merged, depth + 1)
            if isinstance(out, dict):
                for key, kind in out.items():
                    if isinstance(kind, str) and any(key not in item for item in value):
                        out[key] = kind.rstrip("?") + "?"
            return [out]
        if {type(v) for v in value} == {int, float}:
            return ["number"]
        return [infer(value[0], depth + 1)]
    return "string?"
