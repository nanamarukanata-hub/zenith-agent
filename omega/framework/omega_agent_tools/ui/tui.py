"""全画面。台帳の参照と停止だけ。採否・審査・承認は行の対話か単発の命令で行う。"""
from __future__ import annotations

import curses
import os
import sys
import time
from contextlib import closing, suppress

from ..engine import stop, usage
from ..engine.ledger import Ledger
from ..govern.redact import mask
from . import cli
from .render import STATE, Paint, cut, pad, width


def wrap(lines, columns):
    result = []
    for line in lines:
        text = mask("".join(c if c.isprintable() else " " for c in line))[0]
        while width(text) > max(columns, 2):
            head = cut(text, max(columns, 2))
            result.append(head)
            text = text[len(head):]
        result.append(text)
    return result


def lines_for(ledger, s, columns):
    s = {**s, "usage": usage.of_run(ledger, s["id"])}
    out = cli.show_run(s).splitlines()
    for c in reversed(s["candidates"]):
        out += ["", f"{c['id']}  {cli.P.state(c['state'])}"]
        for v in ledger.verdicts(c["id"]):
            out.append(f"  {v['gate']} {cli.P.state(v['result'])} {v['judge']['name']}")
            out.extend(f"    {f['severity']} {f['where']} {f['why']}" for f in v["findings"])
    for e in s["effects"]:
        out.append(f"{e['id']}  {e['target']}  {cli.P.state(e['state'])}")
    return wrap(out, columns)


def _loop(screen):
    with suppress(curses.error):
        curses.curs_set(0)
    screen.timeout(1000)
    palette = {}
    if curses.has_colors() and not os.environ.get("NO_COLOR"):
        with suppress(curses.error):
            curses.use_default_colors()
            for n, (name, color) in enumerate({"op": curses.COLOR_CYAN, "wait": curses.COLOR_YELLOW,
                                               "ok": curses.COLOR_GREEN, "bad": curses.COLOR_RED}.items(), 1):
                curses.init_pair(n, color, -1)
                palette[name] = curses.color_pair(n)
    with closing(Ledger()) as ledger:
        return draw(screen, ledger, palette)


def draw(screen, ledger, palette):
    at, top, note, selected = 0, 0, "", None
    tab, detail, refresh_at, overview = 0, False, 0, []
    while True:
        rows = ledger.all("SELECT id,state FROM runs ORDER BY rowid DESC")
        if selected:
            at = next((i for i, r in enumerate(rows) if r["id"] == selected), at)
        at = max(0, min(at, len(rows) - 1))
        selected = rows[at]["id"] if rows else None
        height, columns = screen.getmaxyx()
        screen.erase()

        def put(y, x, text, attr=0):
            if 0 <= y < height and x < columns - 1:
                with suppress(curses.error):
                    screen.addstr(y, x, cut(text, columns - x - 1), attr)

        put(0, 0, "ZEYIN Agent   " + ("[1 仕事]  2 状態" if not tab else "1 仕事  [2 状態]")
            + ("  [全体停止中]" if stop.closed() else ""), curses.A_BOLD)
        page = max(1, height - 3)
        wide = columns >= 84
        body, left = [], 0
        if tab:
            if time.monotonic() >= refresh_at:
                out = cli.call("status", [])
                overview = out.text.splitlines() if not out.exit else [d["reason"] for d in out.diagnostics]
                refresh_at = time.monotonic() + 10
            body = wrap(overview, columns - 1)
        elif not rows:
            put(2, 0, "run はまだ無い。2 で状態を見る")
        else:
            if wide or not detail:
                start = max(0, min(at - page // 2, len(rows) - page))
                put(1, 0, f"  {at + 1} / {len(rows)}", curses.A_DIM)
                for i, r in enumerate(rows[start:start + page], start):
                    word, color = STATE.get(r["state"], (r["state"], "dim"))
                    put(i - start + 2, 0, ("> " if i == at else "  ") + pad(f"[{word}]", 10) + " " + r["id"],
                        palette.get(color, 0) | (curses.A_REVERSE if i == at else 0))
            if wide or detail:
                left = 42 if wide else 0
                body = lines_for(ledger, ledger.status(selected), columns - left - 1)
        top = max(0, min(top, len(body) - page))
        for i, line in enumerate(body[top:top + page]):
            put(i + 2, left, line)
        put(height - 1, 0, note or ("1 戻る  PgUp/PgDn 送る  r 更新  q 終了" if tab else
                                     "↑↓ 選択  Enter 詳細  PgUp/PgDn 送る  s 停止  q 終了"), curses.A_DIM)
        screen.refresh()
        key = screen.getch()
        if key in (ord("q"), 27):
            return 0
        if key in (ord("1"), ord("2"), 9):
            tab = 1 - tab if key == 9 else key - ord("1")
            top, note, refresh_at = 0, "", 0
        elif key == ord("r"):
            refresh_at = 0
        elif key == curses.KEY_NPAGE:
            top += page
        elif key == curses.KEY_PPAGE:
            top -= page
        elif not tab and rows:
            if key in (10, 13, curses.KEY_ENTER):
                detail, top = not detail, 0
            elif key in (curses.KEY_DOWN, ord("j"), curses.KEY_UP, ord("k")):
                at += 1 if key in (curses.KEY_DOWN, ord("j")) else -1
                selected, top, note = None, 0, ""
            elif key == ord("s") and rows[at]["state"] in ("planned", "running", "judging", "waiting"):
                out = cli.call("stop", ["--now", selected])
                note = out.text or out.diagnostics[0]["reason"]


def run() -> int:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("--tui は端末でだけ使える。機械向けは zeyin status --json", file=sys.stderr)
        return 64
    cli.P = Paint(False)
    return curses.wrapper(_loop)
