"""zeyin novel | local by default, with a separate explicit public-search path."""
import argparse
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import yaml

from .binding import bind, load, lookup, read_text, request
from .hosts import STUDIO, adapt, bundle, routes
from .ingest import ingest
from .review import inspect, blind
from .scene import prepare, require, without


def options():
    parser = argparse.ArgumentParser(prog="zeyin novel", description=__doc__)
    sub = parser.add_subparsers(dest="op", required=True)
    sub.add_parser("routes", help="show six upstream pins and their roles")
    sub.add_parser("bundle", help="export project skills and plugin manifests").add_argument("out")
    sub.add_parser("bind", help="validate a local engine snapshot").add_argument("engine")
    a = sub.add_parser("adapt", help="verify pinned local SKILL.md files and optimize privately")
    a.add_argument("source")
    a.add_argument("out")
    a = sub.add_parser("init", help="create an editable demonstration scene")
    a.add_argument("out")
    a.add_argument("--engine")
    a = sub.add_parser("lookup", help="look up undated address candidates")
    a.add_argument("db")
    a.add_argument("speaker")
    a.add_argument("listener")
    a = sub.add_parser("ingest", help="preview unverified lore, cards or webnovel state")
    a.add_argument("file")
    a.add_argument("--sandbox", action="store_true")
    a = sub.add_parser("search", help="preview or explicitly search public terms via RustXNG")
    a.add_argument("terms", nargs="+")
    a.add_argument("--public", action="store_true", help="send these terms to configured search engines")
    a.add_argument("--language", default="ja")
    a.add_argument("--limit", type=int, default=6)
    a = sub.add_parser("blind", help="randomize two manuscripts for a separate reviewer")
    a.add_argument("first")
    a.add_argument("second")
    a.add_argument("--out", required=True)
    a = sub.add_parser("without", help="drop one beat (a decision) and list the later beats that lose their basis")
    a.add_argument("scene")
    a.add_argument("--beat", required=True)
    for key in ("plan", "inspect"):
        a = sub.add_parser(key, help="compile an offline scene" if key == "plan" else "audit UTF-8 prose")
        a.add_argument("scene")
        a.add_argument("--engine")
        if key == "plan":
            a.add_argument("--format", choices=["report", "z7", "prompt", "studio", "request"], default="report")
            a.add_argument("--location", help="location for v46 test request")
            a.add_argument("--session", help="local production bootstrap JSON")
            a.add_argument("--budget", type=int, default=8000, help="Z7 prompt budget, UTF-8 bytes")
            a.add_argument("--model", choices=["wonder", "muse", "claude", "gpt"], default="wonder")
        else:
            a.add_argument("draft")
            a.add_argument("--speakers", help="JSON list of IDs in outer quotation order")
    return parser


def dispatch(a):
    if a.op == "routes":
        return routes()
    if a.op == "bundle":
        return bundle(a.out)
    if a.op == "adapt":
        return adapt(a.source, a.out)
    if a.op == "bind":
        return bind(a.engine)
    if a.op == "init":
        scene = load(Path(__file__).with_name("starter.json"))
        if a.engine:
            info = bind(a.engine)
            scene = dict(schema=1, binding=info, confirmed=info["confirmed"], episode=info["next"],
                         series="", branch="", scope={}, pov="", cast={}, style="", goal="", stop="",
                         balance="balanced", sources={}, facts=[], required=[], stock={}, beats=[],
                         avoid=[], length=[4000, 7000])
        with Path(a.out).open("x", encoding="utf-8") as f:
            json.dump(scene, f, ensure_ascii=False, indent=2)
        return dict(path=a.out, sample=not bool(a.engine), save_advanced=False)
    if a.op == "lookup":
        return lookup(a.db, a.speaker, a.listener)
    if a.op == "ingest":
        return ingest(a.file, a.sandbox)
    if a.op == "search":
        from .. import rustxng
        tracks = rustxng.queries_for(a.terms, a.limit)
        if not a.public:
            return dict(executed=False, terms=tracks, approved=False)
        hits, log = rustxng.collect(tracks, language=a.language, limit=a.limit)
        return dict(executed=True, candidates=hits, tracks=log, approved=False)
    if a.op == "blind":
        return blind(read_text(a.first), read_text(a.second), a.out)
    doc = load(a.scene)
    if a.op == "without":
        return without(doc, a.beat)
    binding = bind(a.engine) if a.engine else None
    if a.op == "inspect":
        return inspect(doc, read_text(a.draft), load(a.speakers) if a.speakers else None, binding)
    task, report, _ = prepare(doc, binding)
    if a.format == "request":
        session = load(a.session)["session"] if a.session else None
        require(a.location, "--location required for a test request")
        return request(doc, task, report, a.location, session)
    if a.format == "z7":
        return task
    from ..harness.z7 import build
    require(0 < a.budget <= 1000000, "invalid byte budget")
    prompt, ledger = build(task, model=a.model, budget=a.budget, count=lambda s: len(s.encode()))
    if a.format == "studio":
        return dict(system_instruction=STUDIO, user_prompt=prompt, sent=False)
    if a.format == "prompt":
        return prompt
    report["packet"] = ledger
    report["evidence"] = {r: doc["sources"][r] for v in report["selected"].values() for r in v["refs"]}
    return report


def main(argv=None):
    a = options().parse_args(argv)
    try:
        result = dispatch(a)
        if isinstance(result, str):
            sys.stdout.write(result)
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(a.op == "inspect" and bool(result["errors"]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError,
            sqlite3.Error, yaml.YAMLError, subprocess.TimeoutExpired) as exc:
        message = str(exc) if type(exc) is ValueError else type(exc).__name__
        print("zeyin novel: " + message, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
