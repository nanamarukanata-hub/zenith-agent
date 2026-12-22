"""画面。JSON と同じ記録から作り、端末でないとき・NO_COLOR のときは飾りを付けない。"""
from __future__ import annotations

import os
import sys
import unicodedata

COLOR = {"op": "102;222;223", "wait": "255;192;113", "ok": "122;220;168", "bad": "255;146;152", "dim": "172;190;210"}
STATE = {  # 記録の値 → (画面の言葉, 色)
    "planned": ("予定", "dim"), "waiting": ("待機", "wait"), "running": ("実行中", "op"), "judging": ("判定中", "op"), "passed": ("検査合格", "ok"), "rejected": ("不合格", "bad"),
    "failed": ("失敗", "bad"), "stopped": ("停止", "wait"), "created": ("作成", "dim"), "fixed": ("固定", "dim"), "needs_work": ("差し戻し", "wait"),
    "unverifiable": ("検証不能", "bad"), "adopted": ("採用", "ok"), "withdrawn": ("取り下げ", "dim"), "not_requested": ("未申請", "dim"), "awaiting": ("承認待ち", "wait"),
    "intent": ("反映の予定", "wait"), "applied": ("反映済み", "ok"), "not_applied": ("反映なし", "wait"), "unknown": ("結果不明", "bad"), "rolled_back": ("戻した", "dim"),
    "ok": ("一致", "ok"), "differs": ("不一致", "bad"), "missing": ("無い", "wait"), "too_old": ("古い", "bad"), "pass": ("合格", "ok"), "reject": ("不合格", "bad"), "fail": ("不合格", "bad"),
    "not_applicable": ("対象外", "dim"), "valid": ("有効", "ok"), "provisional": ("仮", "wait"), "none": ("無し", "bad"), "合格": ("合格", "ok"), "不合格": ("不合格", "bad"), "注意": ("注意", "wait"),
}


def width(text) -> int:
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in str(text))


def pad(text, n) -> str:
    return str(text) + " " * max(0, n - width(text))


def cut(text, n) -> str:
    """画面の幅で切る。結合文字を途中で分けない。"""
    out, used = "", 0
    for c in str(text):
        w = width(c)
        if used + w > n:
            return out
        out, used = out + c, used + w
    return out


class Paint:
    def __init__(self, on: bool):
        self.on = on

    @classmethod
    def of(cls, stream=None, plain=False):
        stream = stream or sys.stdout
        return cls(not plain and stream.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb")

    def __call__(self, name, text) -> str:
        return f"\x1b[38;2;{COLOR[name]}m{text}\x1b[0m" if self.on and name in COLOR else str(text)

    def state(self, value) -> str:
        """色だけに頼らず、必ず言葉で出す。知らない値は、そのまま見せる。"""
        word, color = STATE.get(value, (str(value) if value is not None else "未確認", "dim"))
        return self(color, f"[{word}]")


def table(rows: list[list], head: list[str] | None = None) -> str:
    rows = [[("—" if c is None else str(c)) for c in r] for r in rows]
    everything = ([head] if head else []) + rows
    if not everything:
        return ""
    plain = lambda s: __import__("re").sub(r"\x1b\[[0-9;]*m", "", s)
    size = [max(width(plain(r[i])) for r in everything) for i in range(len(everything[0]))]
    line = lambda r: "  ".join(c + " " * (size[i] - width(plain(c))) for i, c in enumerate(r)).rstrip()
    return "\n".join(line(r) for r in everything)


def failure(paint, f) -> str:
    """失敗は、いつも同じ5行で出す。"""
    rows = (("段", f.get("stage")), ("分類", paint("bad", f.get("class"))), ("理由", f.get("reason")), ("証拠", f.get("evidence")), ("次の一手", f.get("next_action")))
    return "\n".join(f"  {pad(k, 8)}  {v if v else '記録なし'}" for k, v in rows)
