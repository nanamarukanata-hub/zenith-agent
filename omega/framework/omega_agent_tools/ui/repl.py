"""行の対話。単発の命令と同じ処理を呼ぶだけで、対話だけの近道は持たない。"""
from __future__ import annotations

import shlex
import sys

from . import cli
from .render import Paint


def _rp(run_id) -> None:
    """RP の入力欄。書いた行だけを送る。/ で始まる行は操作。"""
    print(f"{run_id}  /state  /redo  /reject  /rewind TURN  /swap 席  /stop  /exit")
    while True:
        try:
            line = input("rp [本人] > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not line:
            continue
        word, _, rest = line.partition(" ")
        if word == "/exit":
            return
        if word == "/stop":
            cli.emit("stop", cli.call("stop", ["--now", run_id]), False)
            return
        if word == "/state":
            argv = [run_id]
        elif word in ("/redo", "/reject"):
            argv = [run_id, "--" + word[1:]]
        elif word in ("/rewind", "/swap"):
            if not rest:
                print(f"{word} の相手を書く", file=sys.stderr)
                continue
            argv = [run_id, "--" + word[1:], rest]
        elif line.startswith("/"):
            print(f"知らない操作: {word}", file=sys.stderr)
            continue
        else:
            argv = [run_id, "--say=" + line]
        cli.emit("rp-turn", cli.call("rp-turn", argv), False)


def run() -> int:
    cli.P = Paint.of(sys.stdout)
    try:
        import readline  # noqa: F401  矢印と履歴（保存はしない）
    except ImportError:
        pass
    print(cli.P("op", "ZEYIN Agent") + "  命令を入力。/help で使い方、/exit で終わる\n")
    cli.emit("status", cli.call("status", []), False)
    while True:
        try:
            line = input("\nzeyin > ").strip()
        except EOFError:
            print()
            return 0
        except KeyboardInterrupt:
            print("  （終わるには /exit）")
            continue
        if not line:
            continue
        if line in ("/exit", "/quit", "exit", "quit"):
            return 0
        try:
            words = shlex.split(line)
        except ValueError as e:
            print(f"読めない: {e}", file=sys.stderr)
            continue
        if words[0] == "zeyin":
            words = words[1:] or ["help"]
        if words[0] in ("/help", "help"):
            name = cli.ALIAS.get(words[1], words[1]) if len(words) > 1 else None
            print(cli.help_text(name if name in cli.COMMANDS or name in ("all", "legacy", None) or name in cli.OUTSIDE else None))
            continue
        if words[0] == "/rp" and len(words) == 2:
            _rp(words[1])
            continue
        name = cli.ALIAS.get(words[0], words[0])
        if name not in cli.COMMANDS:
            cli.emit(words[0], cli.unknown(words[0]), False)
            continue
        out = cli.call(name, [w for w in words[1:] if w not in ("--json", "--plain")])
        cli.emit(name, out, "--json" in words)
        if name == "rp" and out.outcome == "started":
            _rp(out.run_id)
