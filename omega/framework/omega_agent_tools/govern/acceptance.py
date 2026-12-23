"""受入試験の帳面。番号ごとに確かめる試験を目録で決め、流した回を日付つきで全部残す。

合格した回だけを選ばないため、流した回は失敗も含めて全部残し、台帳の鎖にも番号を書く（消せば鎖で分かる）。
別の日の回と比べれば、同じ確かめ方で同じ結果が出るか（再現）が分かる。

目録（JSON）の形:
  {"items": [{"id": "A-11", "tests": ["test_suit_engine.失敗.test_F05_..."], "needs": ["F-01"],
              "live": "実物で確かめる分が残る理由", "manual": "機械では確かめない理由", "across_days": true}]}
- tests: 試験の名前（tests フォルダから見た module.Class.test）。
- 番号を名前に含む試験（F-02 なら test_F02_... のように F02）は、目録に書かなくても拾う。
- needs: ほかの番号が全部合格であること。
- manual: 機械では確かめない。理由だけ出し、合格にしない。
- live: 仕組みの試験は流すが、実物での確認が残る。合格にせず「一部」にする。
- across_days: 別の日の回と、番号ごとの結果が同じかを比べる。同じ版・同じ目録で全番号を流した回だけを相手にする。
- evidence: 手作業や実物の分を、この機械の記録から判定する（evidence.py の名前。restore・severity など）。
"""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from . import evidence

STATES = ("pass", "fail", "part", "manual", "missing")
MARK = "@@ZEYIN-ACCEPTANCE@@"
WHY = "@@ZEYIN-ACCEPTANCE-WHY@@"
RUNNER = r'''
import json, sys, unittest
got, why = {}, {}
class Result(unittest.TestResult):
    def addSuccess(self, t): got[t.id()] = "pass"
    def addFailure(self, t, e):
        got[t.id()] = "fail"
        why[t.id()] = self._exc_info_to_string(e, t)[-1500:]
    def addError(self, t, e):
        name = getattr(t, "id", lambda: str(t))()
        got[name] = "fail"
        why[name] = self._exc_info_to_string(e, t)[-1500:]
    def addSkip(self, t, r): got[t.id()] = "skip"
    def addExpectedFailure(self, t, e): got[t.id()] = "pass"
    def addUnexpectedSuccess(self, t): got[t.id()] = "fail"
loader, suite = unittest.TestLoader(), unittest.TestSuite()
for name in sys.argv[1:]:
    before = len(loader.errors)
    try:
        found = loader.loadTestsFromName(name)
    except Exception:
        got[name] = "missing"
        continue
    if len(loader.errors) > before:
        got[name] = "missing"
        why[name] = str(loader.errors[-1])[-1500:]
        continue
    suite.addTest(found)
suite.run(Result())
print("\n''' + WHY + r'''" + json.dumps(why), flush=True)
print("\n''' + MARK + r'''" + json.dumps(got), flush=True)  # 符号化に関わらず読めるよう ASCII で
'''


class AcceptError(Exception):
    pass


def folder() -> Path:
    from ..engine.paths import home
    return home() / "state" / "acceptance"


def load(path: Path) -> dict:
    try:
        got = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise AcceptError(f"目録が無い: {path}")
    except ValueError as e:
        raise AcceptError(f"目録が JSON として読めない: {path}: {e}")
    items = got.get("items") if isinstance(got, dict) else None
    if not isinstance(items, list) or not items:
        raise AcceptError("目録に items が無い")
    seen = set()
    for item in items:
        if not isinstance(item, dict) or not re.fullmatch(r"[A-Z]+-\d+", str(item.get("id", ""))):
            raise AcceptError(f"番号の形が違う: {item!r:.80}")
        if item["id"] in seen:
            raise AcceptError(f"番号が二度ある: {item['id']}")
        seen.add(item["id"])
        for key in ("tests", "needs"):
            if not isinstance(item.get(key, []), list):
                raise AcceptError(f"{item['id']} の {key} は一覧で書く")
        if "probe" in item and not re.fullmatch(r"B-\d{2}", str(item["probe"])):
            raise AcceptError(f"{item['id']} の probe は搭乗証の試験番号（B-01 の形）で書く")
        if "evidence" in item and item["evidence"] not in evidence.KINDS:
            raise AcceptError(f"{item['id']} の evidence は {', '.join(evidence.KINDS)} のどれか")
    for item in items:
        unknown = [n for n in item.get("needs", []) if n not in seen]
        if unknown:
            raise AcceptError(f"{item['id']} の needs に目録に無い番号: {', '.join(unknown)}")
    return got


def source_dir(path: Path) -> Path:
    """試験の入った置き場。渡された所か、その core/ か omega/framework/。"""
    path = Path(path).resolve()
    for cand in (path, path / "core", path / "omega" / "framework"):
        if (cand / "tests").is_dir() and (cand / "omega_agent_tools").is_dir():
            return cand
    raise AcceptError(f"試験（tests/）と本体（omega_agent_tools/）の入った置き場ではない: {path}")


def all_tests(source: Path) -> list[str]:
    """tests/test_*.py を読み込まずに解析し、module.Class.test の名前を全部出す。"""
    names = []
    for file in sorted((source / "tests").glob("test_*.py")):
        try:
            tree = ast.parse(file.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                names += [f"{file.stem}.{node.name}.{f.name}" for f in node.body
                          if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and f.name.startswith("test_")]
    return names


def by_name(ident: str, names: list[str]) -> list[str]:
    """番号（F-02）を名前に含む試験（test_F02_...、test_A12_S14_...）。"""
    pattern = re.compile(r"(?<![A-Za-z0-9])" + re.escape(ident.replace("-", "")) + r"(?![0-9])")
    return [n for n in names if pattern.search(n.rsplit(".", 1)[-1])]


def _split(names: list[str], jobs: int) -> list[list[str]]:
    """試験のファイルごとにまとめ、数の多い順に、いちばん少ない組へ入れる（同じファイルの試験は同じ子で流す）。"""
    files: dict[str, list[str]] = {}
    for name in names:
        files.setdefault(name.split(".", 1)[0], []).append(name)
    groups = [[] for _ in range(max(1, min(jobs, len(files))))]
    for rows in sorted(files.values(), key=len, reverse=True):
        sizes = [len(g) for g in groups]
        groups[sizes.index(min(sizes))].extend(rows)
    return groups


def run_tests(source: Path, names: list[str], python: str | None = None, timeout: int = 3600, jobs: int | None = None,
              why: dict | None = None) -> dict[str, str]:
    """番号の試験を、独立した子（作業場所・HOME は子ごと）に分けて並べて流す。why を渡すと、落ちた試験の理由（例外の末尾）を入れる。"""
    if not names:
        return {}
    jobs = jobs or min(3, os.cpu_count() or 1)
    groups = _split(names, jobs)
    with ThreadPoolExecutor(max_workers=len(groups)) as pool:
        parts = list(pool.map(lambda g: _run_group(source, g, python, timeout, why), groups))
    out = {}
    for part in parts:
        out.update(part)
    return out


def _run_group(source: Path, names: list[str], python: str | None, timeout: int, why: dict | None = None) -> dict[str, str]:
    with tempfile.TemporaryDirectory(prefix="zeyin-acceptance-") as tmp:
        # 決まった名前だけを渡す。Windows の子は SYSTEMROOT などが無いと動かない
        keep = ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT")
        env = {k: os.environ[k] for k in keep if k in os.environ}
        env.update({"HOME": tmp, "USERPROFILE": tmp, "TMPDIR": tmp, "TEMP": tmp, "TMP": tmp, "LANG": "C.UTF-8", "PYTHONUTF8": "1",
                    "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1", "NO_COLOR": "1",
                    "PYTHONPATH": f"{source}{os.pathsep}{source / 'tests'}"})
        env.setdefault("PATH", os.defpath)
        try:
            # -P は 3.11 から。作業場所は tests なので、先頭に入るのは試験のフォルダだけ
            done = subprocess.run([python or sys.executable, "-c", RUNNER, *names], cwd=source / "tests", env=env,
                                  stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired:
            raise AcceptError(f"試験が {timeout} 秒で終わらない")
    line = next((l for l in reversed(done.stdout.splitlines()) if l.startswith(MARK)), None)
    if line is None:
        raise AcceptError(f"試験の結果が読めない（終了コード {done.returncode}）: {done.stderr.strip()[-300:]}")
    got = json.loads(line[len(MARK):])
    told = next((l for l in reversed(done.stdout.splitlines()) if l.startswith(WHY)), None)
    if why is not None and told:
        why.update(json.loads(told[len(WHY):]))
    # 名前で頼んだ試験の結果を、クラスや束で頼んだ分も含めて名前ごとにまとめる
    out = {}
    for name in names:
        hits = {k: v for k, v in got.items() if k == name or k.startswith(name + ".")}
        out[name] = "missing" if not hits or got.get(name) == "missing" else \
            "fail" if "fail" in hits.values() else "skip" if "skip" in hits.values() else "pass"
    return out


def _head(source: Path) -> dict:
    def git(*args):
        done = subprocess.run(["git", "-C", str(source), *args], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        return done.stdout.strip() if done.returncode == 0 else None
    return {"path": str(source), "head": git("rev-parse", "HEAD"), "dirty": bool(git("status", "--porcelain", "--", "."))}


def seat_evidence() -> dict[str, dict]:
    """割り当てた席（config.yaml の seats）ごとの、いま有効な搭乗証と、その中の実席の試験。席が読めなければ理由を残す。"""
    import yaml
    from ..cockpit import seats
    from ..engine.paths import home
    path = home() / "config.yaml"
    data = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}
    out = {}
    assignments = data.get("seats") or {}
    for name in sorted(set(assignments.values())):
        roles = sorted(k for k, v in assignments.items() if v == name)
        try:
            status, card, why = seats.card(seats.get(name))
        except (seats.SeatError, OSError, ValueError) as e:
            out[name] = {"roles": roles, "card": "none", "why": getattr(e, "why", str(e)), "tests": {}}
            continue
        held = card if status != "none" else None
        out[name] = {"roles": roles, "card": status, "why": why, "issued_at": held and held.get("issued_at"),
                     "tests": {t["id"]: {"result": t["result"], "evidence": t["evidence"]} for t in (held or {}).get("tests", [])}}
    return out


# Roles are fixed here, never inferred from a successful card.
PROBE_ROLES = {"B-07": {"implementer"}, "B-13": {"planner"}, "B-17": {"sources", "synthesis"}}
PROBE_FLAGS = {"B-07": " --write", "B-13": " --plan", "B-17": " --research"}


def relevant(number, seen):
    roles = PROBE_ROLES.get(number)
    return {n: v for n, v in seen.items() if not roles or roles.intersection(v.get("roles", []))}


def by_seats(number: str, seen: dict[str, dict]) -> tuple[str, str]:
    """実席の試験 number を、割り当てた席の全部が搭乗証で通しているか。"""
    if not seen:
        return "part", "席の割り当てが無い（config.yaml の seats）。実席の確認ができない"
    seen = relevant(number, seen)
    missing = PROBE_ROLES.get(number, set()).difference(*(v.get("roles", []) for v in seen.values()))
    failed = [n for n, v in seen.items() if v["tests"].get(number, {}).get("result") == "fail"]
    if failed:
        return "fail", f"実席で落ちた: {', '.join(failed)}"
    lacking = [f"{role}（席の割り当てが無い）" for role in sorted(missing)]
    for name, v in seen.items():
        row = v["tests"].get(number)
        if v["card"] == "none":
            lacking.append(f"{name}（{v['why'] or '搭乗証が無い'}）")
        elif not row:
            lacking.append(f"{name}（搭乗証にこの試験が無い。前の版の probe）")
        elif row["result"] != "pass":
            lacking.append(f"{name}（{row['evidence'][:80]}）")
    if lacking:
        return "part", f"実席で確かめていない席: {'、'.join(lacking)}。zeyin seat probe 席 --execute{PROBE_FLAGS.get(number, '')}"
    temporary = any(v["card"] == "provisional" for v in seen.values())
    return "pass", f"実席 {'・'.join(seen)} の搭乗証で合格" + ("（仮の搭乗証を含む）" if temporary else "")


def judge(items: list[dict], results: dict[str, str], found: dict[str, list[str]], seen: dict[str, dict] | None = None,
          check=None) -> dict[str, dict]:
    """番号ごとの、自分の試験だけから見た状態。needs は settle で足す。seen は席ごとの搭乗証（seat_evidence）。"""
    out = {}
    for item in items:
        tests = found[item["id"]]
        got = {t: results.get(t, "missing") for t in tests}
        bad = [t for t, v in got.items() if v in ("fail", "missing")]
        if bad:
            state, why = "fail", "落ちた・見つからない試験: " + ", ".join(t.rsplit(".", 1)[-1] for t in bad[:3])
        elif not tests and not item.get("needs") and not item.get("across_days") and not item.get("probe") and not item.get("evidence"):
            state, why = ("manual", item["manual"]) if item.get("manual") else ("missing", "確かめる試験がまだ無い")
        elif any(v == "skip" for v in got.values()):
            state, why = "part", "飛ばした試験がある"
        elif item.get("evidence") and check is not None:
            state, why = check(item["evidence"])
            if state == "pass" and tests:
                why = f"{len(tests)} 件合格。" + why
        elif item.get("manual"):
            state, why = "part", item["manual"]
        elif item.get("probe") and seen is not None:
            state, why = by_seats(item["probe"], seen)
            if state == "pass" and tests:
                why = f"{len(tests)} 件合格。" + why
        elif item.get("probe"):
            state, why = "part", item.get("live") or "搭乗証の証拠が無い"
        elif item.get("live"):
            state, why = "part", "仕組みは合格。実物の確認が残る: " + item["live"]
        else:
            state, why = "pass", f"{len(tests)} 件合格" if tests else ""
        out[item["id"]] = {"id": item["id"], "state": state, "reason": why, "tests": got}
        if item.get("evidence") and check is not None:
            out[item["id"]]["evidence"] = item["evidence"]
        if item.get("probe") and seen is not None:
            out[item["id"]]["seats"] = {n: {"card": v["card"], "issued_at": v.get("issued_at"), **v["tests"].get(item["probe"], {"result": None})}
                                        for n, v in relevant(item["probe"], seen).items()}
    return out


def settle(items: list[dict], base: dict[str, dict]) -> dict[str, dict]:
    """needs を足す。自分か先のどれかが落ちれば失敗、全部合格なら合格、ほかは一部。"""
    by_id, final = {i["id"]: i for i in items}, {}

    def one(ident: str, stack: tuple = ()) -> dict:
        if ident in final:
            return final[ident]
        row, needs = base[ident], by_id[ident].get("needs") or []
        if not needs or ident in stack:
            final[ident] = row
            return row
        need = {n: one(n, stack + (ident,))["state"] for n in needs}
        waiting = [n for n, s in need.items() if s != "pass"]
        state = "fail" if row["state"] == "fail" or "fail" in need.values() else "pass" if row["state"] == "pass" and not waiting else "part"
        why = row["reason"] if row["state"] != "pass" or not waiting else ""
        if waiting:
            why = (why + "。" if why else "") + f"まだ合格でない番号: {', '.join(waiting[:6])}" + ("…" if len(waiting) > 6 else "")
        final[ident] = {**row, "state": state, "reason": why or f"{len(needs)} 番号とも合格", "needs": need}
        return final[ident]

    for item in items:
        one(item["id"])
    return final


def records() -> list[dict]:
    rows = []
    for path in sorted(folder().glob("*.json")):
        try:
            rows.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            rows.append({"at": path.stem, "broken": str(path)})
    return rows


def across_days(row: dict, items: list[dict], now: dict[str, dict], today: str, run: dict | None = None) -> dict:
    """前の日の回のうち、同じ版・同じ目録で全番号を流した最後の回と、番号ごとの状態と試験の組を比べる。
    搭乗証を見る番号（seats のある行）は、日によって変わる実席の状態（出し直し・取り下げ）を含むので、試験の結果だけを比べ、
    搭乗証で動いた状態は理由に別に出す。"""
    earlier = [r for r in records() if r.get("day") and r["day"] != today and not r.get("broken")]
    if not earlier:
        return {**row, "state": "missing", "reason": "別の日の回がまだ無い（今日の回は残した）"}
    if run is not None:
        head, book = run.get("head"), run.get("catalogue")
        same = [r for r in earlier if (r.get("source") or {}).get("head") == head and not (head and (r.get("source") or {}).get("dirty"))
                and (r.get("catalogue") or {}).get("sha256") == book and not r.get("only")]
        if not same:
            return {**row, "state": "part", "reason": "別の日に同じ版・同じ目録で全番号を流した回がまだ無い（今日の回は残した）"}
        earlier = same
    last = earlier[-1]
    before = {r["id"]: r for r in last.get("items", [])}
    skip = {i["id"] for i in items if i.get("across_days")}
    differ, apart, failed, moved = [], [], [], []
    for ident, r in now.items():
        if ident in skip:
            continue
        b = before.get(ident)
        if b is None or sorted(b.get("tests", {})) != sorted(r["tests"]):
            apart.append(ident)
        elif "seats" in r or "seats" in b or "evidence" in r or "evidence" in b:
            if b.get("tests", {}) != r["tests"]:
                differ.append(f"{ident} 試験 {b.get('tests')}→{r['tests']}")
            elif b["state"] != r["state"]:
                moved.append(f"{ident} {b['state']}→{r['state']}")
        elif b["state"] != r["state"]:
            differ.append(f"{ident} {b['state']}→{r['state']}")
        if r["state"] == "fail" or (b or {}).get("state") == "fail":
            failed.append(ident)
    base = {**row, "against": {"at": last["at"], "day": last["day"]}}
    if moved:
        base["moved_by_cards"] = moved
    note = f"（搭乗証で動いた番号: {', '.join(moved[:5])}{'…' if len(moved) > 5 else ''}）" if moved else ""
    if differ:
        return {**base, "state": "fail", "reason": f"{last['day']} と結果が違う: {', '.join(differ[:5])}"}
    if failed:
        return {**base, "state": "fail", "reason": f"どちらかの日に落ちた番号がある: {', '.join(sorted(set(failed))[:5])}"}
    if apart:
        return {**base, "state": "part", "reason": f"{last['day']} と比べられない番号（目録か試験が変わった）: {', '.join(apart[:5])}"}
    item = next(i for i in items if i["id"] == row["id"])
    if item.get("live"):
        return {**base, "state": "part", "reason": f"{last['day']} と全番号が同じ{note}。実物の確認が残る: {item['live']}"}
    return {**base, "state": "pass", "reason": f"{last['day']} と全番号が同じ{note}"}


def run(catalogue: Path, source: Path, only: list[str] | None = None, python: str | None = None, record: bool = True,
        principal: str = "unknown", now: datetime | None = None, seen: dict[str, dict] | None = None,
        jobs: int | None = None, check=evidence.check) -> dict:
    """seen を渡さなければ、この機械の割り当てた席の搭乗証を読む。check は evidence を判定する関数。"""
    from . import audit
    book = load(catalogue)
    source = source_dir(source)
    items = book["items"]
    if only:
        wanted = set(only)
        for item in items:  # needs の先も流す
            if item["id"] in wanted:
                wanted |= set(item.get("needs", []))
        unknown = set(only) - {i["id"] for i in items}
        if unknown:
            raise AcceptError(f"目録に無い番号: {', '.join(sorted(unknown))}")
        items = [i for i in items if i["id"] in wanted]
    names = all_tests(source)
    found = {i["id"]: list(dict.fromkeys(list(i.get("tests", [])) + by_name(i["id"], names))) for i in items}
    why: dict[str, str] = {}
    results = run_tests(source, sorted({t for ts in found.values() for t in ts}), python=python, jobs=jobs, why=why)
    now = now or datetime.now(timezone.utc)
    stamp, today = now.strftime("%Y%m%dT%H%M%S%fZ"), now.strftime("%Y-%m-%d")
    if seen is None and any(i.get("probe") for i in items):
        seen = seat_evidence()
    base = judge(items, results, found, seen, check)
    first = settle(items, base)  # 別の日の回とは、needs まで足した状態で比べる（残す記録もその状態）
    head = _head(source)
    this = {"head": head["head"], "catalogue": audit.digest(book)}
    for item in items:
        if item.get("across_days"):
            base[item["id"]] = across_days(base[item["id"]], items, first, today, this)
    states = settle(items, base)
    rows = [states[i["id"]] for i in items]
    counts = {s: sum(1 for r in rows if r["state"] == s) for s in STATES}
    from .. import __version__
    got = {"schema": "zeyin/acceptance@1", "at": now.isoformat(timespec="seconds"), "day": today, "stamp": stamp, "version": __version__,
           "principal": principal, "source": head, "only": sorted(only) if only else None,
           "catalogue": {"path": str(Path(catalogue).resolve()), "sha256": audit.digest(book)}, "counts": counts, "items": rows,
           "failures": dict(sorted(why.items())), "ok": counts["fail"] == 0}
    if record:
        path = folder() / f"{stamp}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        body = json.dumps(got, ensure_ascii=False, indent=1)
        path.write_text(body + "\n", encoding="utf-8")
        got["record"] = str(path)
        _event(stamp, audit.digest(got | {"record": None}), "pass" if got["ok"] else "fail", principal)
    return got


def _event(stamp: str, digest: str, outcome: str, principal: str) -> None:
    from ..engine.ledger import Ledger
    ledger = Ledger()
    try:
        with ledger.tx():
            ledger.event("acceptance.recorded", ref=("acceptance", stamp, digest), outcome=outcome, principal=principal)
    finally:
        ledger.close()


def history() -> dict:
    """残した回を全部。番号ごとに、何回流して何回合格したか（合格した回だけを数えない）。"""
    from ..engine.ledger import Ledger
    rows = records()
    ledger = Ledger()
    try:
        chained = {e["object"]["ref"]: e for e in ledger.events() if e.get("type") == "acceptance.recorded"}
    finally:
        ledger.close()
    tally: dict[str, dict] = {}
    for r in rows:
        for item in r.get("items", []):
            t = tally.setdefault(item["id"], {"runs": 0, "pass": 0, "days": set()})
            t["runs"] += 1
            t["pass"] += item["state"] == "pass"
            t["days"].add(r.get("day"))
    on_disk = {r.get("stamp") for r in rows}
    gone = sorted(set(chained) - on_disk)
    return {"runs": [{k: r.get(k) for k in ("at", "day", "stamp", "version", "counts", "ok", "only", "broken")} | {"head": (r.get("source") or {}).get("head")} for r in rows],
            "items": {k: {"runs": v["runs"], "pass": v["pass"], "days": len(v["days"])} for k, v in sorted(tally.items())},
            "days": sorted({r.get("day") for r in rows if r.get("day")}),
            "missing_records": gone, "unchained": sorted(on_disk - set(chained) - {None})}


def certify() -> dict:
    """1.0（商用認定）の条件。最新の全番号の回と台帳だけから出す。本人の承認の代行はしない。"""
    rows = [r for r in records() if not r.get("broken") and not r.get("only")]
    seen = history()
    blockers = []
    if not rows:
        return {"ok": False, "version": None, "blockers": ["全番号を流した受入の回が無い（zeyin acceptance --fresh REPO）"], "open": []}
    last = rows[-1]
    open_rows = [{"id": r["id"], "state": r["state"], "reason": r["reason"]} for r in last["items"] if r["state"] != "pass"]
    if open_rows:
        blockers.append(f"合格でない番号 {len(open_rows)} 件")
    if seen["missing_records"]:
        blockers.append("台帳にあるのに記録が無い回がある（消した回がある）")
    source = last.get("source") or {}
    if not source.get("head") or source.get("dirty"):
        blockers.append("最新の回が、コミットした版の置き場で流れていない")
    if not any(r.get("against") and r["state"] == "pass" for r in last["items"]):
        blockers.append("別の日の再現（A-13）が合格していない")
    return {"ok": not blockers, "version": last.get("version"), "at": last.get("at"), "head": source.get("head"), "record": last.get("stamp"),
            "blockers": blockers, "open": open_rows,
            "after": ["切替・1.0 への昇格・公開は、本人の承認を3つ別々に取る（O-07）"]}
