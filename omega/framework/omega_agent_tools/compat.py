"""Feature-level compatibility ledger and safe local equivalents.

A native dispatch is not a claim of reimplementation. Keep the distinction
visible to users and never invoke external service mutations implicitly.
"""
from __future__ import annotations
import argparse
import datetime as dt
import hashlib
import json
import os
import secrets
import sys
from pathlib import Path

FEATURES=[
 ("all","agent routing, model selection, advisory workflow","independent","run, council, workflow"),
 ("all","skill discovery and progressive read","independent","skills inventory, skill"),
 ("all","MCP configuration and local tools","independent","mcp config, mcp serve"),
 ("all","native command interfaces","native","native --execute AGENT -- ARGS"),
 ("claude","ultrareview / parallel critique","independent","/ultrareview"),
 ("claude","side question /btw","independent","/btw"),
 ("claude","declarative before/after workspace tool hooks","independent","hooks, /code --hooks"),
 ("claude","native executable hooks, plugins and vendor events","native","native claude"),
 ("claude","remote sessions and account entitlements","unavailable","Use authenticated native product"),
 ("codex","goal and evidence ledger","independent","/goal"),
 ("codex","fork, resume, review and diff","independent","/fork, /resume, /review, /diff"),
 ("codex","native cloud worktree/app-server/IDE","native","native codex"),
 ("opencode","provider routing and local snapshot undo/redo","independent","apis, /undo, /redo"),
 ("opencode","session import/export and raw API","native","native opencode -- session --help"),
 ("opencode","TUI, desktop, plug-in runtime integration","native","native opencode"),
 ("antigravity","boost and swarm","independent","/swarm"),
 ("antigravity","scheduled instruction queue and explicit due-task execution","independent","/schedule"),
 ("antigravity","artifact inventory and integrity","independent","/artifact"),
 ("antigravity","native IDE panels / voice / live swarm board / marketplace","native","native antigravity"),
 ("hermes","persistent notes / graph / task scheduling","independent","memory, /schedule"),
 ("hermes","gateway, messaging and runtime-specific skill tools","native","native hermes"),
 ("openclaw","isolated one-shot and state inspection","native","/openclaw, claw"),
 ("openclaw","local scheduled instruction queue","independent","/schedule"),
 ("openclaw","Gateway channels and native cron execution","native","native openclaw"),
]

def matrix(agent=None):
    rows=[{"agent":a,"feature":f,"status":s,"route":r} for a,f,s,r in FEATURES if not agent or a in (agent,"all")]
    return {"features":rows,"note":"Independent = ZEYIN equivalent, not exact UI/state parity. Native = delegated to installed official CLI, not verified live. Unavailable = no independent or native bridge claim."}

def _read(path):
    p=Path(path)
    if p.is_symlink() or not p.is_file() or p.stat().st_size>2*1024*1024:raise ValueError("Invalid local task ledger")
    data=json.loads(p.read_text(encoding="utf-8"))
    if data.get("schema")!=1 or not isinstance(data.get("jobs"),list):raise ValueError("Invalid task ledger")
    return data

def _write_new(path,value):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"w",encoding="utf-8") as f:json.dump(value,f,ensure_ascii=False,indent=2)

def _utc(value):
    time=dt.datetime.fromisoformat(value.replace("Z","+00:00"))
    if time.tzinfo is None:raise ValueError("Timestamp requires explicit timezone offset")
    return time.astimezone(dt.timezone.utc)

def schedule_create(path,when,task,every_hours=None,apply=False):
    due=_utc(when)
    if not isinstance(task,str) or not task.strip() or len(task.encode())>12000:raise ValueError("Invalid task")
    if every_hours is not None and (type(every_hours) is not int or not 1<=every_hours<=8760):raise ValueError("Recurrence must be 1–8760 hours")
    data={"schema":1,"jobs":[{"id":secrets.token_hex(8),"due":due.isoformat(),"task":task,"every_hours":every_hours,"completed":False}],
          "note":"Local queue only. No timers, daemon, AI requests or external delivery are started."}
    if apply:_write_new(path,data)
    return {"applied":apply,**data}

def schedule_due(path,now=None):
    now=_utc(now) if now else dt.datetime.now(dt.timezone.utc)
    return {"due":[j for j in _read(path)["jobs"] if not j["completed"] and _utc(j["due"])<=now],"now":now.isoformat(),
            "note":"Instructions only; invoke an agent explicitly if desired."}

def schedule_complete(path,ident,output,now=None,apply=False):
    data=_read(path);t=_utc(now) if now else dt.datetime.now(dt.timezone.utc)
    rows=[j for j in data["jobs"] if j["id"]==ident]
    if len(rows)!=1 or rows[0]["completed"] or _utc(rows[0]["due"])>t:raise ValueError("Select an incomplete due job")
    j=rows[0];j["last_completed"]=t.isoformat()
    if j["every_hours"]:
        step=dt.timedelta(hours=j["every_hours"]);due=_utc(j["due"]);periods=(t-due)//step+1;j["due"]=(due+periods*step).isoformat()
    else:j["completed"]=True
    # New immutable snapshot instead of racing or overwriting the original.
    if apply:_write_new(output,data)
    return {"applied":apply,**data}


def schedule_run(path,ident,output,provider,model=None,*,now=None,execute=False,share_task=False,allow_billable=False,timeout=90,max_tokens=1024,query=None):
    """Explicit service call for one due instruction, with an immutable result snapshot."""
    from . import providers
    data=_read(path)
    t=_utc(now) if now else dt.datetime.now(dt.timezone.utc)
    rows=[j for j in data["jobs"] if j["id"]==ident and not j["completed"] and _utc(j["due"])<=t]
    if len(rows)!=1:raise ValueError("Select an incomplete due job")
    model=providers.model_for(provider,model,allow_billable)
    if not 1<=timeout<=600 or not 1<=max_tokens<=8192:raise ValueError("Invalid limits")
    plan={"executed":execute,"id":ident,"provider":provider,"model":model,"output":str(output),"max_requests":1,
          "note":"One explicitly selected due task; no background process or automatic retry."}
    if not execute:return plan
    if not share_task:raise ValueError("--share-task required to send the selected task to its provider")
    # Reserve the new evidence path exclusively before invoking the API. A failed
    # request leaves a failure record and the original queue remains unchanged.
    destination=Path(output)
    fd=os.open(destination,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"w",encoding="utf-8") as f:
        request=query or providers.query
        try:
            response=request(provider,model,rows[0]["task"],allow_billable=allow_billable,timeout=timeout,max_tokens=max_tokens)
            updated=schedule_complete(path,ident,output,t.isoformat(),False)
            result={**plan,"status":"ok","usage":response.get("usage"),"response":response.get("output"),"returned_model":response.get("returned_model"),"elapsed_ms":response.get("elapsed_ms"),"schema":updated["schema"],"jobs":updated["jobs"]}
        except (ValueError,OSError) as exc:
            result={**plan,"status":"failed","error":str(exc)}
        json.dump(result,f,ensure_ascii=False,indent=2)
    return result


def artifacts(root):
    root=Path(root)
    if root.is_symlink() or not root.is_dir():raise ValueError("Select an explicit artifact directory")
    rows=[]
    for p in sorted(root.rglob("*")):
        if p.is_symlink():continue
        if not p.is_file() or any(parent.is_symlink() for parent in p.parents if parent==root or root in parent.parents):continue
        if len(rows)>=200:raise ValueError("Artifact count limit; select a smaller directory")
        size=p.stat().st_size
        if size>16*1024*1024:raise ValueError("Artifact size limit; select a smaller set")
        rows.append({"path":str(p.relative_to(root)),"bytes":size,"sha256":hashlib.sha256(p.read_bytes()).hexdigest()})
    return {"files":rows,"note":"Integrity inventory only; does not render or visually assess artifacts, and never uploads them."}

def main(argv):
    p=argparse.ArgumentParser(prog="zeyin compat");s=p.add_subparsers(dest="op",required=True)
    m=s.add_parser("matrix");m.add_argument("--agent",choices=("claude","codex","opencode","antigravity","hermes","openclaw"))
    from . import command_compat
    commands=s.add_parser("commands",help="Documented vendor slash-command inventory")
    commands.add_argument("--agent",choices=tuple(command_compat.VENDOR));commands.add_argument("--query");commands.add_argument("--summary",action="store_true")
    cmd=s.add_parser("command",help="Plan one vendor-qualified command, never execute it")
    cmd.add_argument("agent",choices=tuple(command_compat.VENDOR));cmd.add_argument("command")
    probe=s.add_parser("probe",help="Inspect installed vendor --version and command --help")
    probe.add_argument("--agent",choices=tuple(command_compat.VENDOR),required=True);probe.add_argument("--execute",action="store_true");probe.add_argument("--timeout",type=int,default=10)
    a=s.add_parser("artifact");a.add_argument("root",type=Path)
    q=s.add_parser("schedule");ss=q.add_subparsers(dest="schedule_op",required=True)
    c=ss.add_parser("create");c.add_argument("path",type=Path);c.add_argument("when");c.add_argument("task");c.add_argument("--every-hours",type=int);c.add_argument("--apply",action="store_true")
    for op in ("list","due","complete"):
        r=ss.add_parser(op);r.add_argument("path",type=Path)
        if op!="list":r.add_argument("--now")
        if op=="complete":
            r.add_argument("id");r.add_argument("output",type=Path);r.add_argument("--apply",action="store_true")
    rr=ss.add_parser("run");rr.add_argument("path",type=Path);rr.add_argument("id");rr.add_argument("output",type=Path);rr.add_argument("--now")
    from . import providers
    rr.add_argument("--provider",choices=tuple(providers.PROVIDERS),default="openrouter");rr.add_argument("--model");rr.add_argument("--execute",action="store_true");rr.add_argument("--share-task",action="store_true");rr.add_argument("--allow-billable",action="store_true");rr.add_argument("--timeout",type=int,default=90);rr.add_argument("--max-tokens",type=int,default=1024)
    a=p.parse_args(argv)
    try:
        if a.op=="matrix":r=matrix(a.agent)
        elif a.op=="commands":
            r=command_compat.inventory(a.agent,a.query)
            if a.summary:r.pop("entries")
        elif a.op=="command":r=command_compat.plan(a.agent,a.command)
        elif a.op=="probe":r=command_compat.probe(a.agent,a.execute,a.timeout)
        elif a.op=="artifact":r=artifacts(a.root)
        elif a.schedule_op=="create":r=schedule_create(a.path,a.when,a.task,a.every_hours,a.apply)
        elif a.schedule_op=="list":r=_read(a.path)
        elif a.schedule_op=="due":r=schedule_due(a.path,a.now)
        elif a.schedule_op=="run":r=schedule_run(a.path,a.id,a.output,a.provider,a.model,now=a.now,execute=a.execute,share_task=a.share_task,allow_billable=a.allow_billable,timeout=a.timeout,max_tokens=a.max_tokens)
        else:r=schedule_complete(a.path,a.id,a.output,a.now,a.apply)
        print(json.dumps(r,ensure_ascii=False,indent=2));return 1 if r.get("status") in {"failed","missing-executable","probe-failed"} else 0
    except (ValueError,OSError) as exc:
        print(f"zeyin compat: {exc}",file=sys.stderr);return 2
