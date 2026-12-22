"""全画面。左に run、右に選んだ run の段・失敗・判定。見ることと止めることだけができる（採否は命令で行う）。"""
from __future__ import annotations

import curses
import sys



from ..engine import stop
from ..engine.ledger import Ledger
from . import cli
from .render import STATE, Paint, cut, pad, width


def lines_for(ledger, s, columns) -> list[str]:
    P = Paint(False)
    cli.P = P
    out = cli.show_run(s).splitlines()
    if s["candidates"]:
        c = s["candidates"][-1]
        out += ["", "判定"] + [f"  {v['gate']} {P.state(v['result'])} {v['judge']['name']}" for v in ledger.verdicts(c["id"])]
        for v in ledger.verdicts(c["id"]):
            out += [f"    {f['severity']} {f['where']} {f['why']}" for f in v["findings"]]
    wrapped = []
    for line in out:
        while width(line) > columns:
            head = cut(line, columns)
            wrapped.append(head)
            line = "    " + line[len(head):]
        wrapped.append(line)
    return wrapped


def _loop(screen) -> int:
    curses.curs_set(0)
    screen.timeout(1000)
    palette = {}
    if curses.has_colors() and not __import__("os").environ.get("NO_COLOR"):
        curses.use_default_colors()
        for n, (name, color) in enumerate({"op": curses.COLOR_CYAN, "wait": curses.COLOR_YELLOW, "ok": curses.COLOR_GREEN, "bad": curses.COLOR_RED, "dim": -1}.items(), 1):
            curses.init_pair(n, color, -1)
            palette[name] = curses.color_pair(n)
    at, top, note, ledger = 0, 0, "", Ledger()
    while True:
        rows = cli.runs(ledger, 100)
        at = max(0, min(at, len(rows) - 1))
        height, columns = screen.getmaxyx()
        screen.erase()

        def put(y, x, text, attr=0):
            if 0 <= y < height and x < columns - 1:
                try:
                    screen.addstr(y, x, cut(text, columns - x - 1), attr)
                except curses.error:
                    pass
        put(0, 0, "ZEYIN Agent" + ("  [全体停止中]" if stop.closed() else ""), curses.A_BOLD)
        left = columns if columns < 80 else 44
        for n, r in enumerate(rows[: height - 3]):
            word, color = STATE.get(r["phase"], (r["phase"], "dim"))
            put(n + 2, 0, ("> " if n == at else "  ") + pad(f"[{word}]", 10) + " " + r["id"], palette.get(color, 0) | (curses.A_REVERSE if n == at else 0))
        if not rows:
            put(2, 0, "run はまだ無い。zeyin team で始める")
        if rows and columns >= 80:
            body = lines_for(ledger, rows[at], columns - left - 3)
            top = max(0, min(top, max(0, len(body) - (height - 3))))
            for n, line in enumerate(body[top: top + height - 3]):
                put(n + 2, left + 1, "│ " + line)
        put(height - 1, 0, note or "↑↓ 選ぶ  PgUp/PgDn 右を送る  s 今すぐ止める  q 終わる", curses.A_DIM)
        screen.refresh()
        key = screen.getch()
        if key in (ord("q"), 27):
            return 0
        if key in (curses.KEY_DOWN, ord("j")):
            at, top, note = at + 1, 0, ""
        elif key in (curses.KEY_UP, ord("k")):
            at, top, note = at - 1, 0, ""
        elif key == curses.KEY_NPAGE:
            top += height - 4
        elif key == curses.KEY_PPAGE:
            top -= height - 4
        elif key == ord("s") and rows and rows[at]["phase"] in ("running", "judging", "waiting"):
            got = stop.stop(rows[at]["id"])
            note = "[停止確認] 残り 0" if got["confirmed"] else f"[停止未確認] 残り {got['left']}"


def run() -> int:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("--tui は端末でだけ使える。機械向けは zeyin status --json", file=sys.stderr)
        return 64
    return curses.wrapper(_loop)
