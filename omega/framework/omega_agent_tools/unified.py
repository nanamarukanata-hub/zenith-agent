"""Unified command surfaces, preserving native CLI functionality via explicit delegation."""
from __future__ import annotations
import argparse
import json
import shlex
import sqlite3
import subprocess
import sys
from pathlib import Path

from . import providers, curation
from .memory import Memory, MemoryError, DEFAULT_DB
from . import orchestrator as orch

ACTIONS = {"api","apis","api-config","memory","skills","bench","evolve","mcp","native","console","capabilities","claw"}
CAPABILITIES = {
    "planning": {"default":"claude","alternatives":["codex","opencode","antigravity","hermes","openclaw"]},
    "implementation": {"default":"codex","alternatives":["claude","opencode","antigravity"]},
    "review": {"default":"claude","alternatives":["codex","opencode","antigravity","hermes"]},
    "provider-routing": {"default":"opencode","alternatives":["omega api"]},
    "ui-work": {"default":"antigravity","alternatives":["native provider extensions"]},
    "memory-and-automation": {"default":"hermes","alternatives":["openclaw","omega memory"]},
    "openclaw-native": {"default":"zenith claw","alternatives":["zenith run --agent openclaw","zenith native openclaw"]},
    "skills": {"default":"omega skills","alternatives":["native skill commands"]},
    "mcp": {"default":"omega mcp","alternatives":["native MCP commands"]},
    "sessions-plugins-hooks-settings": {"default":"omega native","alternatives":[]},
}
# Small deterministic advisory smoke suite, not a broad intelligence benchmark.
CASES = [
    ("arithmetic", "Return exactly 42, no other text. What is 19 + 23?", "42"),
    ("unicode", "Return exactly the Japanese word 音楽, nothing else.", "音楽"),
    ("logic", "Return exactly YES or NO. All A are B, and C is A. Is C B?", "YES"),
]
SUITE = "omega-advisory-v1"

def _print(value):
    print(json.dumps(value,ensure_ascii=False,indent=2))

def _db(p):
    p.add_argument("--db",type=Path,default=DEFAULT_DB)

def _file(p):
    p.add_argument("text",nargs="?")
    p.add_argument("--file",type=Path)

def _text(args,limit=64000):
    if (args.text is None)==(args.file is None):
        raise ValueError("Provide text or --file, exactly one")
    if args.file and args.file.stat().st_size>limit:raise ValueError("Input file too large")
    value=args.text if args.text is not None else args.file.read_text(encoding="utf-8")
    if len(value.encode("utf-8"))>limit or not value.strip():raise ValueError("Input invalid or too large")
    return value

def setup():
    p=argparse.ArgumentParser(prog="omega")
    sub=p.add_subparsers(dest="action",required=True)
    sub.add_parser("apis",help="List API configuration requirements");sub.add_parser("capabilities",help="List routing capabilities");c=sub.add_parser("console",help="Interactive command palette");c.add_argument("--plain",action="store_true",help="Disable ANSI styling")
    cfg=sub.add_parser("api-config",help="Generate OpenCode V2 provider config fragment without changing installation")
    cfg.add_argument("--provider",choices=tuple(providers.PROVIDERS),required=True)
    cfg.add_argument("--model");cfg.add_argument("--allow-billable",action="store_true")
    evolve=sub.add_parser("evolve",help="Suggest routing changes from recorded evaluations; no automatic upgrade")
    _db(evolve);evolve.add_argument("--role",choices=tuple(orch.ROLES),default="general");evolve.add_argument("--min-samples",type=int,default=3);evolve.add_argument("--promote-to",type=Path)
    a=sub.add_parser("api",help="Chat-only OpenAI-compatible API adapter")
    a.add_argument("--provider",choices=tuple(providers.PROVIDERS))
    a.add_argument("--model");a.add_argument("--execute",action="store_true");a.add_argument("--allow-billable",action="store_true")
    a.add_argument("--timeout",type=int,default=90);a.add_argument("--max-tokens",type=int,default=1024);_file(a)
    n=sub.add_parser("native",help="Open the actual installed provider CLI without normalization")
    n.add_argument("--execute",action="store_true");n.add_argument("--allow-openclaw-native",action="store_true");n.add_argument("--cwd",type=Path,default=Path.cwd())
    n.add_argument("agent",choices=orch.AGENTS);n.add_argument("argv",nargs=argparse.REMAINDER)
    m=sub.add_parser("memory");_db(m);ms=m.add_subparsers(dest="op",required=True)
    put=ms.add_parser("put");put.add_argument("--title",required=True);put.add_argument("--source",default="user");_file(put)
    search=ms.add_parser("search");search.add_argument("query");search.add_argument("--limit",type=int,default=10)
    for op in ("get","delete"):
        q=ms.add_parser(op);q.add_argument("id",type=int)
        if op=="delete":q.add_argument("--confirm",action="store_true")
    link=ms.add_parser("link");link.add_argument("src",type=int);link.add_argument("dst",type=int);link.add_argument("--relation",required=True)
    ms.add_parser("graph");ex=ms.add_parser("export");ex.add_argument("destination",type=Path);ex.add_argument("--confirm-private-export",action="store_true")
    s=sub.add_parser("skills");ss=s.add_subparsers(dest="op",required=True)
    ss.add_parser("catalogs");au=ss.add_parser("audit");au.add_argument("roots",nargs="+",type=Path)
    improve=ss.add_parser("improve");improve.add_argument("roots",nargs="+",type=Path);improve.add_argument("--output",type=Path,required=True)
    fetch=ss.add_parser("fetch",help="Fetch pinned official skill sources for local review only")
    from .source_import import SOURCES
    fetch.add_argument("--provider",choices=tuple(SOURCES),required=True);fetch.add_argument("--revision",required=True)
    fetch.add_argument("--output",type=Path,required=True);fetch.add_argument("--execute",action="store_true")
    ss.add_parser("active",help="List reviewed pinned skill runtime availability")
    inv=ss.add_parser("inventory",help="List hash-pinned wider upstream catalogs; not hand-reviewed adaptations")
    inv.add_argument("--scope");inv.add_argument("--query");inv.add_argument("--summary",action="store_true")
    vs=ss.add_parser("verify-source",help="Verify exact local catalog original and optional pinned resource tree")
    vs.add_argument("name");vs.add_argument("--source",type=Path,required=True);vs.add_argument("--resources",action="store_true")
    detail=ss.add_parser("inspect-official");detail.add_argument("name");detail.add_argument("--skill-dir",type=Path);detail.add_argument("--section");detail.add_argument("--entrypoint",action="store_true")
    ss.add_parser("optimized",help="List exact reviewed upstream skill adaptations")
    opt=ss.add_parser("optimize",help="Adapt pinned official skills in a new local directory")
    opt.add_argument("--repository",required=True);opt.add_argument("--source",type=Path,required=True)
    opt.add_argument("--output",type=Path,required=True);opt.add_argument("--name",action="append",default=[])
    opt.add_argument("--apply",action="store_true")
    # Native OMEGA v0.1 commands remain available behind the same binary.
    for op in ("lock","verify","export"):
        q=ss.add_parser(op);q.add_argument("root",type=Path)
        if op=="verify":q.add_argument("--lock",required=True,type=Path)
        if op=="export":q.add_argument("--output",required=True,type=Path)
    b=sub.add_parser("bench");_db(b);bs=b.add_subparsers(dest="op",required=True)
    rank=bs.add_parser("rank");rank.add_argument("--suite",default=SUITE);rank.add_argument("--role",default="general");rank.add_argument("--min-samples",type=int,default=3)
    record=bs.add_parser("record");record.add_argument("--suite",required=True);record.add_argument("--role",required=True);record.add_argument("--target",required=True)
    record.add_argument("--score",required=True,type=float);record.add_argument("--latency-ms",required=True,type=int);record.add_argument("--evidence",required=True)
    run=bs.add_parser("run");run.add_argument("--agent",choices=orch.AGENTS,required=True);run.add_argument("--role",choices=tuple(orch.ROLES),default="general")
    run.add_argument("--model");run.add_argument("--execute",action="store_true");run.add_argument("--record",action="store_true");run.add_argument("--allow-hermes-native",action="store_true");run.add_argument("--allow-openclaw-native",action="store_true")
    run.add_argument("--timeout",type=int,default=90);run.add_argument("--cwd",type=Path,default=Path.cwd())
    g=sub.add_parser("mcp");gs=g.add_subparsers(dest="op",required=True);serve=gs.add_parser("serve")
    _db(serve);serve.add_argument("--allow-memory-read",action="store_true");serve.add_argument("--config",type=Path);serve.add_argument("--allow-reviewed-servers",action="store_true")
    host=gs.add_parser("config",help="Print host-specific MCP setup fragment")
    host.add_argument("host",choices=orch.AGENTS);_db(host);host.add_argument("--allow-memory-read",action="store_true")
    host.add_argument("--config",type=Path);host.add_argument("--allow-reviewed-servers",action="store_true")
    return p

def _native(args):
    argv=args.argv[1:] if args.argv[:1]==["--"] else args.argv
    if not args.execute:
        _print({"executed":False,"agent":args.agent,"argument_count":len(argv)});return 0
    if args.agent=="openclaw" and not args.allow_openclaw_native:raise ValueError("Explicit --allow-openclaw-native required")
    # Native CLI options are user-authored, not supplied by model output.
    # Refuse common blanket permission bypass switches; provider settings still govern.
    denied={"--yolo","--auto","--dangerously-skip-permissions","--allow-dangerously-skip-permissions",
            "--dangerously-bypass-approvals-and-sandbox","--dangerously-bypass-hook-trust","--force-install","--acknowledge-install-policy-warning"}
    if any(x.split("=")[0] in denied or x in {"danger-full-access","bypassPermissions"} or
           x.endswith("=danger-full-access") or x.endswith("=bypassPermissions") for x in argv):
        raise ValueError("Blanket permission-bypass options are not exposed")
    cwd=args.cwd.resolve(strict=True)
    command=[*orch.launcher_argv(args.agent,orch.executable_for(args.agent)),*argv]
    orch.validate_launch_size(command)
    return subprocess.call(command,cwd=cwd,shell=False)

def _benchmark(args):
    if args.op=="rank":
        with Memory(args.db) as mem:_print({"suite":args.suite,"role":args.role,"ranking":mem.rank(args.suite,args.role,args.min_samples),"note":"Observed records only; not a universal model ranking."})
        return 0
    if args.op=="record":
        if args.suite==SUITE:raise ValueError("The automatic smoke suite identifier is reserved")
        with Memory(args.db) as mem:mem.record(args.suite,args.role,args.target,args.score,args.latency_ms,args.evidence)
        _print({"recorded":True,"source":"user-supplied evaluation"});return 0
    if not args.execute:
        _print({"executed":False,"agent":args.agent,"cases":[x[0] for x in CASES],"max_agent_launches":len(CASES)});return 0
    orch.check_consent([orch.Stage(args.role,args.agent)],execute_now=True,cross=False,edits=False,hermes_native=args.allow_hermes_native,share=False,workflow=False,openclaw_native=args.allow_openclaw_native)
    exe=orch.executable_for(args.agent);stage=orch.Stage(args.role,args.agent,model=args.model)
    results=[]
    for name,task,expected in CASES:
        r=orch.execute(stage,task,args.cwd.resolve(strict=True),args.timeout,executable=exe)
        score=int(r.status=="ok" and r.output.strip()==expected)
        results.append({"case":name,"score":score,"status":r.status,"elapsed_ms":r.elapsed_ms})
        if r.status!="ok":break
    if args.record and len(results)==len(CASES):
        with Memory(args.db) as mem:mem.record(SUITE,args.role,args.agent if not args.model else args.agent+"@"+args.model,sum(r["score"] for r in results)/len(CASES),sum(r["elapsed_ms"] for r in results),"completed-exact-match-suite")
    _print({"suite":SUITE,"results":results,"complete":len(results)==len(CASES),"note":"Smoke tests, not a comprehensive intelligence evaluation."})
    return 0 if len(results)==len(CASES) and all(r["score"] for r in results) else 1

def _console(plain=False):
    from .terminal import console
    return console(plain)

def main(argv):
    if argv and argv[0]=="claw":
        from .claw import main as claw_main
        return claw_main(argv[1:])
    args=setup().parse_args(argv)
    try:
        if args.action=="apis":_print(providers.catalog());return 0
        if args.action=="api-config":_print(providers.opencode_config(args.provider,args.model,args.allow_billable));return 0
        if args.action=="evolve":
            if args.promote_to:
                from .policy import promote
                _print(promote(args.db,args.role,orch.route(args.role),args.promote_to,orch.AGENTS));return 0
            with Memory(args.db) as mem:ranking=mem.rank(SUITE,args.role,args.min_samples)
            candidate=next((r for r in ranking if r["target"] in orch.AGENTS),None)
            _print({"role":args.role,"default":orch.route(args.role),"suggested":candidate,"ranked_records":ranking,
                    "apply":"Use run --ranked after reviewing evidence; no files or agent defaults are rewritten."})
            return 0
        if args.action=="capabilities":_print({"capabilities":CAPABILITIES,"selection":"Initial defaults by role; use bench rank for observed local results.","native":"Full native interface via direct delegation, not cloned internal features."});return 0
        if args.action=="console":return _console(args.plain)
        if args.action=="native":return _native(args)
        if args.action=="api":
            args.provider = args.provider or providers.configured() or "openrouter"
            task=_text(args,24000);model=providers.model_for(args.provider,args.model,args.allow_billable)
            if not args.execute:_print({"executed":False,"provider":args.provider,"model":model,"capability":"advice-only"});return 0
            _print(providers.query(args.provider,model,task,timeout=args.timeout,max_tokens=args.max_tokens,allow_billable=args.allow_billable));return 0
        if args.action=="memory":
            if args.op=="export" and not args.confirm_private_export:raise ValueError("Export may include private notes; confirm via --confirm-private-export")
            if args.op=="delete" and not args.confirm:raise ValueError("Deletion requires --confirm")
            with Memory(args.db) as mem:
                if args.op=="put":value={"id":mem.put(args.title,_text(args),args.source)}
                elif args.op=="search":value=mem.search(args.query,args.limit)
                elif args.op=="get":value=mem.get(args.id)
                elif args.op=="delete":value={"deleted":mem.delete(args.id)}
                elif args.op=="link":mem.link(args.src,args.dst,args.relation);value={"linked":True}
                elif args.op=="graph":value=mem.graph()
                else:value={"exported":mem.export(args.destination)}
            _print(value);return 0
        if args.action=="skills":
            if args.op=="catalogs":_print(curation.CATALOGS);return 0
            if args.op=="fetch":
                if not args.execute:_print({"executed":False,"provider":args.provider,"revision":args.revision});return 0
                from .source_import import fetch
                _print(fetch(args.provider,args.revision,args.output));return 0
            if args.op=="verify-source":
                from .catalog_runtime import verify_source
                data=verify_source(args.name,args.source,args.resources)
                _print(data);return 0 if not args.resources or data["resource_hashes_verified"] else 1
            if args.op=="inventory":
                from .catalog_runtime import inventory
                data=inventory(args.scope,args.query)
                if args.summary:data.pop("entries")
                _print(data);return 0
            if args.op=="active":
                from .active_skills import registry
                _print(registry());return 0
            if args.op=="inspect-official":
                from .active_skills import activate
                active=activate(args.name,local_dir=args.skill_dir)
                if active is None:raise ValueError("Select an official skill")
                _print(active.section(args.section) if args.section else {"skill":active.summary(),"sections":active.index(),**({"entrypoint":active.optimized} if args.entrypoint else {})});return 0
            if args.op=="optimized":
                from .upstream_skills import catalog
                _print(catalog());return 0
            if args.op=="optimize":
                from .upstream_skills import optimize
                _print(optimize(args.source,args.output,args.repository,args.name,args.apply));return 0
            if args.op=="audit":_print(curation.audit(args.roots));return 0
            if args.op=="improve":_print(curation.improvement_plan(args.roots,args.output));return 0
            from .cli import main as skill_main
            native=[args.op,str(args.root)]
            if args.op=="verify":native+=["--lock",str(args.lock)]
            if args.op=="export":native+=["--output",str(args.output)]
            return skill_main(native)
        if args.action=="bench":return _benchmark(args)
        if args.action=="mcp":
            if args.config and not args.allow_reviewed_servers:raise ValueError("Review configured server executables and tools; add --allow-reviewed-servers")
            from .gateway import create_gateway,read_config,host_config
            if args.op=="config":_print(host_config(args.host,args.db,args.config,args.allow_memory_read,args.allow_reviewed_servers));return 0
            create_gateway(args.db if args.allow_memory_read else None,read_config(args.config)).run(transport="stdio")
            return 0
    except (ValueError,OSError,sqlite3.Error,ImportError) as exc:
        print(f"omega: {exc}",file=sys.stderr);return 2
    except KeyboardInterrupt:return 130
