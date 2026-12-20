"""Declarative workspace tool hooks (no shell, subprocess, scripts, or network)."""
from __future__ import annotations
import argparse
import fnmatch
import hashlib
import json
import sys
from pathlib import Path,PurePosixPath

TOOLS={"list_files","read_file","write_file","list_skill_sections","read_skill_section"}
class HookError(ValueError):pass

def load(path):
    p=Path(path)
    if p.is_symlink() or not p.is_file() or p.stat().st_size>65536:raise HookError("Select a reviewed local hook configuration")
    raw=p.read_bytes();d=json.loads(raw)
    if not isinstance(d,dict) or d.get("schema")!=1 or not isinstance(d.get("rules"),list) or len(d["rules"])>64:raise HookError("Invalid hook schema")
    names=set()
    for r in d["rules"]:
        if not isinstance(r,dict) or set(r)-{"id","tool","path","event","action","message"}:raise HookError("Invalid hook rule fields")
        if not isinstance(r.get("id"),str) or not r["id"] or len(r["id"])>100 or r["id"] in names:raise HookError("Duplicate or invalid hook rule ID")
        names.add(r["id"])
        if r.get("tool") not in TOOLS|{"*"} or r.get("event") not in {"before","after"} or r.get("action") not in {"deny","warn"}:raise HookError("Invalid hook event, tool or action")
        if r["event"]=="after" and r["action"]=="deny":raise HookError("After hooks cannot roll back; deny only before")
        if "path" in r and (not isinstance(r["path"],str) or len(r["path"])>300 or "\\" in r["path"] or ":" in r["path"] or ".." in PurePosixPath(r["path"]).parts or r["path"].startswith("/")):raise HookError("Invalid path glob")
        if not isinstance(r.get("message",""),str) or len(r.get("message",""))>500:raise HookError("Invalid hook message")
    return {"sha256":hashlib.sha256(raw).hexdigest(),"rules":d["rules"]}

def evaluate(config,event,tool,args):
    if event not in {"before","after"} or tool not in TOOLS:raise HookError("Unknown hook event/tool")
    if not config:return []
    path=args.get("path") if isinstance(args,dict) else None
    if isinstance(path,str):path=PurePosixPath(path).as_posix()
    matched=[]
    for rule in config["rules"]:
        if rule["event"]!=event or rule["tool"] not in {tool,"*"}:continue
        if "path" in rule and (not isinstance(path,str) or not fnmatch.fnmatchcase(path,rule["path"])):continue
        matched.append({"id":rule["id"],"action":rule["action"],"event":event,"tool":tool,"message":rule.get("message","")})
    return matched

def main(argv):
    p=argparse.ArgumentParser(prog="zeyin hooks");s=p.add_subparsers(dest="op",required=True)
    v=s.add_parser("validate");v.add_argument("file",type=Path)
    t=s.add_parser("check");t.add_argument("file",type=Path);t.add_argument("--tool",required=True,choices=sorted(TOOLS));t.add_argument("--path");t.add_argument("--event",choices=("before","after"),default="before")
    a=p.parse_args(argv)
    try:
        config=load(a.file)
        if a.op=="validate":result={"sha256":config["sha256"],"rules":len(config["rules"]),"valid":True}
        else:
            matches=evaluate(config,a.event,a.tool,{"path":a.path})
            result={"matches":matches,"denied":any(m["action"]=="deny" for m in matches)}
        print(json.dumps(result,ensure_ascii=False,indent=2));return 0
    except (ValueError,OSError) as exc:
        print(f"zeyin hooks: {exc}",file=sys.stderr);return 2
