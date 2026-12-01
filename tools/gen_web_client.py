"""Generate the web client from the committed OpenAPI schema: TypeScript types for every schema
and one function per JSON endpoint, in web/src/api/generated.ts. A test fails when it drifts.

    uv run python tools/gen_web_client.py

Written here rather than with an npm generator: the schema is small, the output stays
readable, and the drift check runs without Node.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
SCHEMA = REPO / "schema" / "api" / "openapi.json"
OUT = REPO / "web" / "src" / "api" / "generated.ts"
SKIP = {"HTTPValidationError", "ValidationError"}


def ts_type(s: dict[str, Any]) -> str:
    if "$ref" in s:
        return str(s["$ref"]).rsplit("/", 1)[-1]
    if "anyOf" in s:
        parts = [ts_type(x) for x in s["anyOf"]]
        return " | ".join(dict.fromkeys(parts))
    if "const" in s:
        return json.dumps(s["const"])
    if "enum" in s:
        return " | ".join(json.dumps(v) for v in s["enum"])
    t = s.get("type")
    if t == "string":
        return "string"
    if t in ("number", "integer"):
        return "number"
    if t == "boolean":
        return "boolean"
    if t == "null":
        return "null"
    if t == "array":
        inner = ts_type(s.get("items", {}))
        return f"({inner})[]" if "|" in inner else f"{inner}[]"
    if (t == "object" or "additionalProperties" in s) and not s.get("properties"):
        return "Record<string, unknown>"
    return "unknown"


def doc(text: str | None, indent: str = "") -> list[str]:
    if not text:
        return []
    text = re.sub(r"``([^`]+)``", r"`\1`", " ".join(text.split()))
    return [f"{indent}/** {text} */"]


def interface(name: str, s: dict[str, Any]) -> list[str]:
    lines = [*doc(s.get("description")), f"export interface {name} {{"]
    required = set(s.get("required", []))
    for prop, ps in s.get("properties", {}).items():
        lines += doc(ps.get("description"), "  ")
        opt = "" if prop in required else "?"
        lines.append(f"  {prop}{opt}: {ts_type(ps)}")
    if s.get("additionalProperties") is True:
        lines.append("  [key: string]: unknown")
    lines.append("}")
    return lines


def camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(w.title() for w in rest)


def endpoint(path: str, method: str, op: dict[str, Any]) -> list[str]:
    name = camel(op["operationId"])
    params = op.get("parameters", [])
    path_params = [p for p in params if p["in"] == "path"]
    query = [p for p in params if p["in"] == "query"]
    content = op["responses"]["200"].get("content", {})
    json_out = content.get("application/json", {}).get("schema")
    args = [f"{camel(p['name'])}: string" for p in path_params]
    if query:
        fields = "; ".join(f"{p['name']}?: {ts_type(p['schema'])}" for p in query)
        args.append(f"query: {{ {fields} }} = {{}}")
    body = op.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
    if body:
        args.append(f"body: {ts_type(body)}")
    url = re.sub(r"\{(\w+)\}", lambda m_: "${enc(" + camel(m_.group(1)) + ")}", path)
    q = ", query" if query else ""
    lines = doc(op.get("description") or op.get("summary"))
    if json_out is None:  # CSV, server-sent events: the page links to or opens the URL
        lines.append(f"export function {name}Url({', '.join(args)}): string {{")
        lines.append(f"  return withQuery(`{url}`{q})")
        lines.append("}")
        return lines
    out = ts_type(json_out)
    send = ", body" if body else (", undefined" if method != "get" else "")
    lines.append(f"export function {name}({', '.join(args)}): Promise<{out}> {{")
    lines.append(f"  return request<{out}>('{method.upper()}', withQuery(`{url}`{q}){send})")
    lines.append("}")
    return lines


def render(spec: dict[str, Any]) -> str:
    lines = [
        "// Generated from schema/api/openapi.json by tools/gen_web_client.py. Do not edit:",
        "// change the API's models, then run `uv run python tools/export_openapi.py` and",
        "// `uv run python tools/gen_web_client.py`.",
        "import { enc, request, withQuery } from './http'",
        "",
        f"export const API_VERSION = {json.dumps(spec['info']['version'])}",
        "",
    ]
    for name, s in sorted(spec["components"]["schemas"].items()):
        if name in SKIP:
            continue
        lines += [*interface(name, s), ""]
    for path, methods in sorted(spec["paths"].items()):
        for method, op in sorted(methods.items()):
            lines += [*endpoint(path, method, op), ""]
    return "\n".join(lines).rstrip("\n") + "\n"


def main() -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(render(json.loads(SCHEMA.read_text(encoding="utf-8"))), encoding="utf-8")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
