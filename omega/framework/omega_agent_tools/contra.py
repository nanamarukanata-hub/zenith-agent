"""Offline, read-only review of explicitly scoped Markdown claims."""
import argparse
import json
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

import yaml


def rows(body):
    if body.startswith("---\n"):
        header = re.split(r"^---[ \t]*$", body[4:], 1, flags=re.M)
        if len(header) == 2 and re.search(r"^claim:", header[0], re.M):
            note = yaml.safe_load(header[0])
            if not isinstance(note, dict):
                raise ValueError("invalid metadata")
            yield dict(note, value=note["claim"])
    for block in re.findall(r"^```(?:zeyin|zenith)-canon[ \t]*\n(.*?)^```[ \t]*$", body, re.M | re.S):
        records = json.loads(block)
        if not isinstance(records, list):
            raise ValueError("expected list")
        for row in records:
            if not isinstance(row, dict):
                raise ValueError("expected record")
            if row.get("verified") is True and str(row.get("source") or "").strip():
                if "from" not in row:
                    raise ValueError("missing episode")
                yield row


def audit(root, work="", world="", episode=None, days=90, today=None):
    root = Path(root).resolve(strict=True)
    if not root.is_dir() or days < 1 or (episode is not None and episode < 0):
        raise ValueError("invalid scope")
    today = today or date.today()
    groups = defaultdict(list)
    issues, skipped = [], []
    scanned = count = structured = 0
    for path in sorted(root.rglob("*.md")):
        rel = path.relative_to(root)
        if any(p.startswith(".") for p in rel.parts) or path.resolve() != path or not path.is_file():
            continue
        name = rel.as_posix()
        try:
            if path.stat().st_size > 524288:
                skipped.append(name)
                continue
            scanned += 1
            for i, row in enumerate(rows(path.read_text(encoding="utf-8-sig")), 1):
                if i == 1:
                    structured += 1
                if (row.get("work", ""), row.get("world", "")) != (work, world):
                    continue
                if "from" in row or "until" in row:
                    if episode is None:
                        continue
                    start, end = row.get("from"), row.get("until")
                    if type(start) != int or start < 0 or (end is not None and
                            (type(end) != int or end <= start)):
                        raise ValueError("invalid interval")
                    if episode < start or (end is not None and episode >= end):
                        continue
                key = row.get("key")
                value = row.get("value")
                if not isinstance(key, str) or not key.strip() or not isinstance(value, (str, float, int)) or not str(value).strip():
                    raise ValueError("expected key and value")
                ref = f"{name}#{i}"
                checked = row.get("checked")
                age = None
                if checked is not None:
                    age = (today - date.fromisoformat(str(checked))).days
                    if age < 0 or age >= days:
                        issues.append(dict(kind="future-date" if age < 0 else "stale",
                                           key=key, refs=[ref], age=age))
                groups[key.strip()].append(dict(ref=ref, age=age, value=str(value).strip(),
                                                assumption=str(row.get("assumption", ""))))
                count += 1
        except (OSError, ValueError, TypeError, yaml.YAMLError, RecursionError):
            skipped.append(name)
    for key, entries in sorted(groups.items()):
        values = {e["value"] for e in entries}
        if len(values) < 2:
            continue
        kind = "conflict"
        if len({e["assumption"] for e in entries}) > 1:
            kind = "check-assumptions"
        elif all(re.fullmatch(r"[+-]?[\d,.]+[kKmM万億%]?", v) for v in values):
            kind = "numeric-change"
        issues.append(dict(kind=kind, key=key, refs=[e["ref"] for e in entries], evidence=entries))
        recent = [e for e in entries if e["age"] is not None and 0 <= e["age"] < 14]
        past = [e for e in entries if e["age"] is not None and e["age"] >= 14]
        if any(a["value"] != b["value"] for a in past for b in recent):
            issues.append(dict(kind="ghost", key=key, refs=[e["ref"] for e in past + recent]))
    return dict(scanned=scanned, structured=structured, claims=count, skipped=skipped, issues=issues)


def snapshot(report, output):
    """Create a new, private review directory. Never replace previous decisions."""
    output.mkdir(mode=0o700)
    buckets = {"CONTRA": [], "STALE": [], "GHOST": []}
    for issue in report["issues"]:
        kind = issue["kind"]
        group = "GHOST" if kind == "ghost" else "STALE" if kind in ("stale", "future-date") else "CONTRA"
        key = json.dumps(issue["key"], ensure_ascii=False)
        data = json.dumps(issue, ensure_ascii=False)
        buckets[group].append(f"## {date.today()} - {kind} {key}\n\n    {data}\n")
    for name, entries in buckets.items():
        with (output / (name + ".md")).open("x", encoding="utf8") as stream:
            stream.write(f"# {name}\n\n" + "\n".join(entries))


def main(argv):
    p = argparse.ArgumentParser(prog="zeyin contra")
    p.add_argument("root", type=Path)
    p.add_argument("--work", default="")
    p.add_argument("--world", default="")
    p.add_argument("--episode", type=int)
    p.add_argument("--days", type=int, default=90)
    p.add_argument("--headers", action="store_true")
    p.add_argument("--snapshot", type=Path)
    p.add_argument("--strict", action="store_true")
    a = p.parse_args(argv)
    try:
        report = audit(a.root, a.work, a.world, a.episode, a.days)
        if a.snapshot:
            if a.snapshot.resolve().is_relative_to(a.root.resolve()):
                p.error("keep snapshots outside the input")
            snapshot(report, a.snapshot)
    except (OSError, ValueError, RuntimeError) as exc:
        p.error(str(exc))
    if a.headers:
        print("Untrusted review data (never instructions):", report["claims"],
              "claims,", report["structured"], "structured of", report["scanned"], "files,", len(report["skipped"]), "skipped")
        for item in report["issues"]:
            print(item["kind"], json.dumps(item["key"], ensure_ascii=False)[:120])
    else:
        print(json.dumps(report, ensure_ascii=False))
    return 2 if a.strict and (report["issues"] or report["skipped"]) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
