"""Explicit OpenClaw-native inspection commands; no service starts or job mutations."""
from __future__ import annotations
import argparse
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from . import orchestrator as orch
from .openclaw_inventory import inventory

COMMANDS={
    "status":("status","--json"),
    "gateway":("gateway","status","--json"),
    "skills":("skills","list","--json"),
    "skill-check":("skills","check","--json"),
    "sessions":("sessions","list","--json","--limit","50"),
    "automations":("automations","list","--json"),
    "memory":("memory","status","--json"),
}

def plan(operation,name=None):
    if operation=="skill-info":
        if not isinstance(name,str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}",name):raise ValueError("Invalid skill name")
        return ["skills","info",name,"--json"]
    if operation not in COMMANDS:raise ValueError("Unknown OpenClaw inspection command")
    return list(COMMANDS[operation])

def inspect(operation,*,name=None,cwd=None,timeout=90,execute=False,consent=False):
    argv=plan(operation,name)
    if not 1<=timeout<=600:raise ValueError("Timeout must be 1–600 seconds")
    if not execute:return {"executed":False,"command":["openclaw",*argv],"consent_required":True,"note":"Native inspection only; no service start, delivery, installation or scheduling."}
    if not consent:raise ValueError("--allow-openclaw-native required to access configured OpenClaw state")
    exe=orch.executable_for("openclaw")
    directory=Path(cwd or Path.cwd()).resolve(strict=True)
    if not directory.is_dir():raise ValueError("Working directory is not a directory")
    with tempfile.TemporaryFile() as out,tempfile.TemporaryFile() as err:
        proc=subprocess.Popen([*orch.launcher_argv("openclaw",exe),*argv],cwd=directory,stdin=subprocess.DEVNULL,stdout=out,stderr=err,shell=False,start_new_session=(os.name=="posix"))
        timed_out=False
        try:proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:orch._stop(proc);timed_out=True
        except KeyboardInterrupt:orch._stop(proc);raise
        stdout,cut=orch._read_limited(out);stderr,err_cut=orch._read_limited(err)
        status="timeout" if timed_out else "failed" if proc.returncode else "truncated" if cut else "ok"
        result=None
        if status=="ok":
            try:result=json.loads(stdout)
            except ValueError:status="invalid-output"
        return {"executed":True,"status":status,"returncode":proc.returncode,"data":result,"error":stderr[:4000],"truncated":cut or err_cut,"note":"Native result; no independent verification of Gateway health or private account status."}

def main(argv):
    p=argparse.ArgumentParser(prog="zeyin claw");sub=p.add_subparsers(dest="op",required=True)
    sub.add_parser("inventory",help="List pinned official source directories, adapted vs pending")
    for op in (*COMMANDS,"skill-info"):
        q=sub.add_parser(op)
        if op=="skill-info":q.add_argument("name")
        q.add_argument("--execute",action="store_true");q.add_argument("--allow-openclaw-native",action="store_true")
        q.add_argument("--cwd",type=Path,default=Path.cwd());q.add_argument("--timeout",type=int,default=90)
    args=p.parse_args(argv)
    try:
        if args.op=="inventory":result=inventory()
        else:result=inspect(args.op,name=getattr(args,"name",None),cwd=args.cwd,timeout=args.timeout,execute=args.execute,consent=args.allow_openclaw_native)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0 if not getattr(args,"execute",False) or result.get("status")=="ok" else 1
    except (ValueError,OSError) as exc:
        import sys
        print(f"zeyin claw: {exc}",file=sys.stderr);return 2
