"""契約の検査器。標準ライブラリだけで動く（必須依存を PyYAML から増やさないため）。

使い方: python3 -m omega_agent_tools.engine.contracts <契約名> <JSONファイル>
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from .paths import MARK, suit_root

SCHEMA_PATH = suit_root() / MARK
_TYPES = {"object": dict, "array": list, "string": str, "null": type(None), "boolean": bool}
# ここに無い語彙がスキーマに現れたら例外にする。黙って素通りさせない。
_KNOWN = {"type", "enum", "const", "required", "properties", "additionalProperties", "items", "minItems",
          "pattern", "minLength", "minimum", "maximum", "contains", "not", "allOf", "if", "then", "else", "$ref"}


def load(path: Path = SCHEMA_PATH) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _is(value, name: str) -> bool:
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, _TYPES[name])


def errors(schema: dict, value, root: dict, at: str = "$") -> list[str]:
    unknown = set(schema) - _KNOWN
    if unknown:
        raise ValueError(f"検査器が解釈しない語彙: {sorted(unknown)} ({at})")
    if "$ref" in schema:
        return errors(root["$defs"][schema["$ref"].rsplit("/", 1)[1]], value, root, at)
    out: list[str] = []
    kinds = schema.get("type")
    if kinds is not None:
        kinds = [kinds] if isinstance(kinds, str) else kinds
        if not any(_is(value, k) for k in kinds):
            return [f"{at}: 型が {'/'.join(kinds)} でない"]
    if "const" in schema and value != schema["const"]:
        out.append(f"{at}: {schema['const']!r} でない")
    if "enum" in schema and value not in schema["enum"]:
        out.append(f"{at}: 許された値でない: {value!r}")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            out.append(f"{at}: 空")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            out.append(f"{at}: 形が合わない: {value!r}")
    if _is(value, "number"):
        if value < schema.get("minimum", value):
            out.append(f"{at}: 小さすぎる")
        if value > schema.get("maximum", value):
            out.append(f"{at}: 大きすぎる")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            out.append(f"{at}: 要素が足りない")
        for i, item in enumerate(value):
            out += errors(schema.get("items", {}), item, root, f"{at}[{i}]")
        if "contains" in schema and not any(not errors(schema["contains"], v, root, at) for v in value):
            out.append(f"{at}: 必要な要素が1つも無い")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        out += [f"{at}.{k}: 無い" for k in schema.get("required", []) if k not in value]
        if schema.get("additionalProperties", True) is False:
            out += [f"{at}.{k}: 契約に無い欄" for k in value if k not in props]
        for k, sub in props.items():
            if k in value:
                out += errors(sub, value[k], root, f"{at}.{k}")
    for sub in schema.get("allOf", []):
        out += errors(sub, value, root, at)
    if "not" in schema and not errors(schema["not"], value, root, at):
        out.append(f"{at}: あってはならない内容を含む")
    if "if" in schema:
        branch = "else" if errors(schema["if"], value, root, at) else "then"
        out += errors(schema.get(branch, {}), value, root, at)
    return out


def check(name: str, value, root: dict | None = None) -> list[str]:
    root = root or load()
    return errors(root["$defs"][name], value, root) + unconfirmed_problems(value)


def _nulls(value, path=()):
    if value is None:
        yield ".".join(path)
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _nulls(v, path + (k,))


def unconfirmed_problems(value) -> list[str]:
    """unconfirmed 欄を持つ物は、空欄(null)とその一覧が一致しなければならない。

    黙った空欄も、埋まったのに残っている「未確認」の印も、どちらも欠陥とする。
    """
    if not isinstance(value, dict) or "unconfirmed" not in value:
        return []
    nulls, listed = set(_nulls(value)), set(value["unconfirmed"])
    return ([f"$.{p}: 空欄なのに unconfirmed に無い" for p in sorted(nulls - listed)]
            + [f"$.{p}: unconfirmed にあるが空欄でない" for p in sorted(listed - nulls)])


if __name__ == "__main__":
    problems = check(sys.argv[1], json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")))
    print("\n".join(problems) or "合格")
    sys.exit(1 if problems else 0)
