"""秘密を伏せる。渡した環境変数の実値を先に、次に秘密らしい形を伏せる。"""
from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

HIDDEN = "[伏せ字]"
_SHAPES = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), HIDDEN),
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^\s/@:]+:[^\s/@]+@"), r"\1" + HIDDEN + "@"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 " + HIDDEN),
    (re.compile(r"(?i)\b([A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD))(\s*[=:]\s*)[\"']?([^\s\"',}]{6,})"), lambda m: _named(m)),
    (re.compile(r"\b(?:sk|pk|ghp|gho|ghs|github_pat|xox[abp])[-_][A-Za-z0-9_-]{8,}"), HIDDEN),
    (re.compile(r"\bAIza[A-Za-z0-9_-]{30,}|\bAKIA[A-Z0-9]{16}\b"), HIDDEN),
]
_NAME = re.compile(r"(?i)(key|token|secret|passw|credential|cookie)")
_PLAIN = re.compile(r"lambda|[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)+(?:\(\))?|[a-z_][a-z0-9_]*\(\)|[a-z][a-z0-9]*(?:_[a-z0-9]+)+")


def _named(m) -> str | None:
    """名前=値 の形。小文字の key のあとがコードの式か項目名だけなら、秘密ではない（sorted(key=lambda …)・key: stage_wall など）。"""
    if m[1] == "key" and _PLAIN.fullmatch(m[3]):
        return None
    return m[1] + m[2] + HIDDEN


def secret_values(env: dict) -> list[str]:
    """環境変数のうち秘密の実値。プロキシの URL は、利用者名と合言葉だけを取り出す。"""
    found = set()
    for name, value in env.items():
        if _NAME.search(name) and len(value) >= 8:
            found.add(value)
        if "://" in value and "@" in value:
            try:
                parts = urlsplit(value)
            except ValueError:
                continue
            for piece in (parts.username, parts.password):
                if piece and len(piece) >= 6:
                    found |= {piece, unquote(piece)}
    return sorted(found, key=len, reverse=True)


def mask(text: str, secrets=()) -> tuple[str, int]:
    count = 0
    for value in sorted((s for s in secrets if len(s) >= 6), key=len, reverse=True):
        count += text.count(value)
        text = text.replace(value, HIDDEN)
    for shape, to in _SHAPES:
        hits = 0

        def swap(m):
            nonlocal hits
            out = to(m) if callable(to) else m.expand(to)
            if out is None:
                return m[0]
            hits += 1
            return out
        text = shape.sub(swap, text)
        count += hits
    return text, count


def leaks(text: str, secrets=()) -> int:
    """伏せる必要があるものの数。push とパケットの前の検査に使う。"""
    return mask(text, secrets)[1]
