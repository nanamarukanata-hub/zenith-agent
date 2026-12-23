"""行の対話。単発の命令と同じ処理を呼ぶだけで、対話だけの近道は持たない。"""
from __future__ import annotations

import shlex
import sys

from . import cli
from ..cockpit import seats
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


GUIDE = """対話モード
  /code 依頼文     コード修正      /write 依頼文    執筆
  /research 依頼文 調査            /play 設定       RP
  /use 役=席       次の依頼の配役  /use reset       配役を戻す
  /plan            予行を再表示    /cancel          予行を破棄
  /do              読み取り実行    /edit            編集を許可して実行
  /last            直近の仕事      /gates           直近の判定
  /history         候補の履歴      /check           再検証
  /review          条文ごとの審査  /board          全体の状態
  /seats           席の一覧        /help            全命令
  /exit            終了"""
JOBS = {"/code": "team", "/write": "studio", "/research": "team-research", "/play": "rp"}
LOOKUP = {"/last": ("run", "show"), "/gates": ("gate",), "/history": ("history",), "/check": ("verify",)}


class Desk:
    """予行はこの対話の中で一度だけ使える。実行時にもエンジンが照合する。"""

    def __init__(self):
        self.pending = None
        self.last = None
        self.roles = {}

    def dispatch(self, name, args):
        job = name in JOBS.values() or name == "autodev"
        if job:
            self.pending = None
        out = cli.call(name, args)
        cli.emit(name, out, False)
        if out.run_id:
            self.last = out.run_id
        if job and out.outcome == "preview" and out.next and "--file=-" not in args and "-" not in args:
            plan = out.result
            write = any(s["write"] for s in plan["stages"])
            self.pending = name, args, plan["plan_digest"], write, out.text
            print("次へ  " + ("/edit（編集を許可）" if write else "/do") + "    中止  /cancel")
        if name == "rp" and out.outcome == "started":
            _rp(out.run_id)

    def handle(self, line):
        key, _, goal = line.partition(" ")
        if key in JOBS:
            self.pending = None
            if not goal.strip():
                print(key + " の後に依頼文を書く")
                return True
            roles = cli.engine_run.TEMPLATES[JOBS[key]][2]
            args = [f"--seat={role}={self.roles[role]}" for role, _, _ in roles if role in self.roles]
            if key == "/code":
                test = input("検査コマンド（空欄で省略） > ").strip()
                if test:
                    args.append("--test=" + test)
            if key in ("/write", "/research"):
                source = input("資料のパス（空欄で省略） > ").strip()
                if source:
                    args.append("--source=" + source)
            self.dispatch(JOBS[key], args + ["--", goal])
        elif key == "/use":
            roles = {r for _, _, steps in cli.engine_run.TEMPLATES.values() for r, _, _ in steps}
            if goal:
                self.pending = None
                if goal == "reset":
                    self.roles.clear()
                else:
                    role, _, seat = goal.partition("=")
                    if role not in roles or seat not in seats.all_seats():
                        print("役と席を確認。/use で役、/seats で席を表示")
                        return True
                    self.roles[role] = seat
            print("ショートカットの配役（この対話のみ）")
            for role in sorted(roles):
                print(f"  {role:14} {self.roles.get(role, '設定に従う')}")
        elif line == "/board":
            self.dispatch("status", [])
        elif line == "/review":
            if not self.last:
                print("run show RUN で候補を選択")
                return True
            view = cli.call("review", [self.last])
            cli.emit("review", view, False)
            if view.exit or view.result["review"] or view.result["state"] != "passed" or cli.policy.principal() != "owner":
                return True
            marks = {"y": [], "n": []}
            for rule in view.result["standards"]:
                ans = input(f"{rule['id']} {rule['text']} [y 合格 / n 却下 / 他 中止] > ").strip()
                if ans not in marks:
                    print("審査を保存せずに戻った")
                    return True
                marks[ans].append(rule["id"])
            args = [self.last, "--candidate", view.result["candidate"]]
            for answer, flag in (("y", "--pass"), ("n", "--fail")):
                if marks[answer]:
                    args.extend([flag, *marks[answer]])
            if input(f"却下 {len(marks['n'])} 件。審査を確定するには yes > ").strip() == "yes":
                self.dispatch("review", args)
        elif line == "/menu":
            print(GUIDE)
        elif line == "/seats":
            self.dispatch("seat", ["list"])
        elif line in LOOKUP:
            if self.last:
                name, *args = LOOKUP[line]
                self.dispatch(name, args + [self.last])
            else:
                print("この対話ではまだ仕事を選んでいない。run show RUN で選択")
        elif line == "/cancel":
            self.pending = None
            print("予行を破棄した。実行中の仕事は stop で止める")
        elif line in ("/plan", "/do", "/edit"):
            if not self.pending:
                print("実行できる予行が無い")
                return True
            name, args, digest, write, text = self.pending
            if line == "/plan":
                print(text)
            elif write != (line == "/edit"):
                print("この予行には " + ("/edit" if write else "/do") + " を使う")
            else:
                flags = ["--execute", "--expect-plan", digest]
                if write:
                    flags.append("--allow-edits")
                self.dispatch(name, flags + args)
        else:
            return False
        return True


def run(plain=False) -> int:
    cli.P = Paint.of(sys.stdout, plain)
    try:
        import readline  # noqa: F401  矢印と履歴（保存はしない）
    except ImportError:
        pass
    print(cli.P("op", "ZEYIN Agent") + "  命令を入力。/help で使い方、/exit で終わる\n")
    desk = Desk()
    print(GUIDE)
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
            if desk.handle(line):
                continue
            words = shlex.split(line)
        except (KeyboardInterrupt, EOFError):
            print()
            continue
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
        args = [w for w in words[1:] if w not in ("--json", "--plain")]
        if "--json" in words:
            cli.emit(name, cli.call(name, args), True)
            desk.pending = None
        else:
            desk.dispatch(name, args)
