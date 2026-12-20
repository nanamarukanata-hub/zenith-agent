"""Private project journals and evidence-based skill proposals."""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen


def identifier(value):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", value):
        raise argparse.ArgumentTypeError("Use a lowercase ASCII slug")
    return value


def note(value):
    if not value.strip() or len(value) > 2000 or any(ord(c) < 32 for c in value):
        raise argparse.ArgumentTypeError("Expected one nonempty line up to 2000 characters")
    return value.strip()


def discover(query, roots, public=False):
    matches = []
    for root in roots:
        for file in sorted(root.glob("**/SKILL.md")):
            if not file.is_file() or file.is_symlink() or not file.resolve().is_relative_to(root.resolve()):
                continue
            with file.open(encoding="utf8", errors="replace") as stream:
                header = stream.read(2048)
            if query.casefold() in (file.parent.name + " " + header).casefold():
                matches.append(str(file))
                if len(matches) == 10:
                    return {"local": matches}
    if matches or not public:
        return {"local": matches}
    links = {}
    for name, url in [
        ("skills", "https://skills.sh/api/search?"),
        ("github", "https://api.github.com/search/repositories?"),
    ]:
        try:
            if name == "skills" and os.environ.get("ZENITH_SKILLS_MODULE"):
                # Pass a trusted, pinned module path and an untrusted query as separate arguments.
                script = """
                import {pathToFileURL} from 'node:url';
                const api = await import(pathToFileURL(process.argv[1]).href);
                const data = await api.searchSkills(process.argv[2], {limit: 5});
                console.log(JSON.stringify(data.skills.map(item => item.source)));
                """
                output = subprocess.run(
                    ["node", "--input-type=module", "-e", script, "--",
                     os.environ["ZENITH_SKILLS_MODULE"], query],
                    capture_output=True, check=True, timeout=20)
                links[name] = json.loads(output.stdout)
                continue
            params = {"q": query, "limit" if name == "skills" else "per_page": 5}
            with urlopen(url + urlencode(params), timeout=8) as response:
                data = json.loads(response.read(512000))
            rows = data["skills" if name == "skills" else "items"]
            links[name] = [row["id" if name == "skills" else "full_name"] for row in rows[:5]]
        except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as error:
            links[name] = {"unavailable": type(error).__name__}
    return {"local": [], "untrusted_candidates": links}


def evidence(path):
    if not path.is_file() or not 0 < path.stat().st_size <= 16 * 1024**2:
        raise ValueError("Evidence must be a nonempty file up to 16 MiB")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def review(rows):
    current = [r for r in rows if r["kind"] != "memory"]
    successes = [r for r in current if r["kind"] == "pass"]
    ready = (len(successes) >= 5 and len({r["change"] for r in successes if r["change"]}) >= 2
             and current[-1]["kind"] == "pass")
    return {"passes": len(successes), "eligible": ready,
            "last_failure": next((r["body"] for r in reversed(current) if r["kind"] == "fail"), None)}


def journal(db, args):
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS log(
        id INTEGER PRIMARY KEY, project TEXT, topic TEXT, kind TEXT, body TEXT,
        stamp INTEGER, digest TEXT, change TEXT, UNIQUE(project,topic,digest))""")
    scope = (args.project, args.topic)
    op = args.action
    now = int(time.time())
    if op == "import-mem0":
        data = json.loads(args.export.read_text(encoding="utf8"))
        records = data["results"] if isinstance(data, dict) else data
        if not isinstance(records, list):
            raise ValueError("Expected Mem0 results")
        selected = [r for r in records if r.get("id") == args.record]
        if len(selected) != 1 or not isinstance(selected[0].get("memory"), str):
            raise ValueError("Expected one matching memory")
        args.body = note(selected[0]["memory"])
        op = "memory"
    if op in ("pass", "fail", "memory"):
        digest = evidence(args.proof) if op == "pass" else None
        db.execute("INSERT INTO log VALUES(NULL,?,?,?,?,?,?,?)",
                   (*scope, op, args.body, now, digest, getattr(args, "change", None)))
    rows = [dict(r) for r in db.execute(
        "SELECT * FROM log WHERE project=? AND topic=? ORDER BY id", scope)]
    state = review(rows)
    if op == "draft":
        if not state["eligible"]:
            raise ValueError("Need five distinct successes, two improvements and latest outcome pass")
        title = args.topic.replace("_", "-")
        lines = ["---", "name: " + title, "description: Review candidate for " + title,
                 "---", "", "## Proposed procedure", next(r["body"] for r in reversed(rows) if r["kind"] == "pass"),
                 "", "## Evidence and lessons"]
        for row in rows:
            if row["kind"] == "pass":
                lines.append("- " + row["digest"] + " " + (row["change"] or ""))
            elif row["kind"] == "fail":
                lines.append("- Prior failure: " + row["body"])
        return {"draft": "\n".join(lines) + "\n"}
    memories = [r for r in rows if r["kind"] == "memory"]
    if op == "curate":
        seen, pending = set(), []
        for r in reversed(memories):
            reasons = []
            if r["body"] in seen:
                reasons.append("duplicate")
            elif seen:
                reasons.append("possible conflict")
            if now - r["stamp"] >= 86400 * args.days:
                reasons.append("stale")
            if reasons:
                pending.append({"id": r["id"], "review": reasons})
            seen.add(r["body"])
        return {"review_only": pending}
    if op == "show":
        state["recent"] = rows[-10:]
        state["latest_memory_candidate"] = memories[-1] if memories else None
    return state


def main(argv=None):
    parser = argparse.ArgumentParser(prog="zenith learn")
    parser.add_argument("--project", required=True, type=identifier)
    sub = parser.add_subparsers(dest="action", required=True)
    find = sub.add_parser("find")
    find.add_argument("query", type=note)
    find.add_argument("--root", type=Path, action="append")
    find.add_argument("--public", action="store_true", help="Send query to skills.sh and GitHub on local miss")
    importer = sub.add_parser("import-mem0", help="Import one selected memory from local get_all JSON")
    importer.add_argument("topic", type=identifier)
    importer.add_argument("export", type=Path)
    importer.add_argument("record", type=note)
    for op in ("show", "memory", "pass", "fail", "draft", "curate"):
        cmd = sub.add_parser(op)
        cmd.add_argument("topic", type=identifier)
        if op in ("memory", "pass", "fail"):
            cmd.add_argument("body", type=note)
        if op == "pass":
            cmd.add_argument("--proof", required=True, type=Path)
            cmd.add_argument("--change", type=note)
        if op == "curate":
            cmd.add_argument("--days", type=int, default=90)
    args = parser.parse_args(argv)
    try:
        if args.action == "find":
            result = discover(args.query, args.root or [Path.home()/".agents"/"skills",
                              Path.home()/".hermes"/"skills"], args.public)
        else:
            root = Path(os.environ.get("ZENITH_LEARN_HOME", Path.home()/".zenith"/"learning"))
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            db = sqlite3.connect(root/"journal.sqlite3")
            try:
                with db:
                    result = journal(db, args)
            finally:
                db.close()
        print(result["draft"] if "draft" in result else json.dumps(result, ensure_ascii=False))
        return 0
    except (sqlite3.Error, OSError, ValueError, KeyError, AttributeError, argparse.ArgumentTypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
