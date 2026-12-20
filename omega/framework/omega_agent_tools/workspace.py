"""Portable local workspace tools inspired by Muse. No account or network required."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import unicodedata

from .contra import audit


def terms(text):
    words = re.findall(r"[a-z0-9]+|[ぁ-ヿ一-鿿々ー]+", unicodedata.normalize("NFKC", text).casefold())
    return {part for w in words for part in ([w] if w.isascii() or len(w) <= 2 else
                                            [w[i:i+2] for i in range(len(w)-1)])}


def skills(root, query):
    root = root.resolve(strict=True)
    tokens = terms(query)
    hits = []
    for path in root.glob("*/SKILL.md"):
        if path.resolve() != path or not path.is_file() or path.parent.name.startswith("."):
            continue
        with path.open("rb") as f:
            header = f.read(4096).decode("utf8", "replace").split("\n---", 1)[0]
        score = len(tokens & terms(path.parent.name + " " + header))
        if query.strip() and query.casefold() in path.parent.name.casefold():
            score += 4
        if score:
            hits.append((score, path.parent.name))
    return sorted(hits, key=lambda entry: (-entry[0], entry[1]))[:5]


def evidence(path):
    if not path.is_file() or path.resolve() != path:
        raise ValueError("expected a regular file")
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            digest.update(block)
            size += len(block)
    return {"bytes": size, "sha256": digest.hexdigest()}


def main(argv):
    p = argparse.ArgumentParser(prog="zeyin workspace")
    sub = p.add_subparsers(dest="action", required=True)
    for name in ("skills", "evidence", "review"):
        cmd = sub.add_parser(name)
        cmd.add_argument("path", type=Path)
        if name == "skills":
            cmd.add_argument("query")
        if name == "review":
            cmd.add_argument("--scope", nargs=3, metavar=("WORK", "WORLD", "EPISODE"))
    a = p.parse_args(argv)
    path = Path(os.path.abspath(a.path))
    try:
        if a.action == "evidence":
            result = evidence(path)
        elif a.action == "skills":
            if not path.is_dir():
                raise ValueError("skills root missing")
            result = skills(path, a.query)
        else:
            work, world, ep = a.scope or ("", "", None)
            r = audit(path, work, world, int(ep) if ep is not None else None)
            result = dict(scanned=r["scanned"], claims=r["claims"], skipped=len(r["skipped"]),
                          issues=[issue["kind"] for issue in r["issues"]])
            result["status"] = ("hold" if r["issues"] or r["skipped"] else
                                "unknown" if not r["claims"] else "reviewed")
    except (OSError, ValueError) as exc:
        p.error(str(exc))
    print(json.dumps(result, ensure_ascii=False))
    return 0
