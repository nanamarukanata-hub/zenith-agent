"""Durable local objective and acceptance-evidence ledger."""
from __future__ import annotations
import json
import os
import tempfile
from pathlib import Path

MAX=1024*1024

def _text(value,limit):
    if not isinstance(value,str) or not value.strip() or len(value.encode())>limit:
        raise ValueError("Invalid goal text or size")
    return value.strip()

def create(path,objective,criteria,stop_condition):
    path=Path(path)
    if path.exists() or path.is_symlink():raise ValueError("Goal path must be new")
    objective=_text(objective,6000);stop_condition=_text(stop_condition,2000)
    if not 1<=len(criteria)<=20:raise ValueError("Goals require 1–20 explicit acceptance criteria")
    rows=[{"id":i+1,"criterion":_text(c,3000),"status":"pending","evidence":None} for i,c in enumerate(criteria)]
    if len({c["criterion"] for c in rows})!=len(rows):raise ValueError("Duplicate criteria")
    value={"schema":1,"objective":objective,"stop_condition":stop_condition,"criteria":rows,"status":"active"}
    data=json.dumps(value,ensure_ascii=False,indent=2)
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"w",encoding="utf-8") as stream:stream.write(data)
    return value

def read(path):
    path=Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size>MAX:raise ValueError("Missing or unsafe goal")
    doc=json.loads(path.read_text(encoding="utf-8"))
    if doc.get("schema")!=1 or not isinstance(doc.get("criteria"),list):raise ValueError("Invalid goal schema")
    return doc

def _save(path,doc):
    path=Path(path);fd,tmp=tempfile.mkstemp(prefix=".zeyin-goal-",dir=path.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as s:json.dump(doc,s,ensure_ascii=False,indent=2)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def check(path,ident,status,evidence,apply=False):
    doc=read(path)
    if doc["status"]!="active":raise ValueError("Goal is not active")
    if status not in {"pass","fail","blocked"}:raise ValueError("Invalid criterion status")
    row=next((r for r in doc["criteria"] if r["id"]==ident),None)
    if row is None:raise ValueError("Unknown criterion")
    row.update(status=status,evidence=_text(evidence,5000))
    if apply:_save(path,doc)
    return {"applied":apply,"goal":doc,"note":"Evidence supplied by user/operator; not an independent verification."}

def finish(path,apply=False):
    doc=read(path)
    if doc["status"]!="active":raise ValueError("Goal is not active")
    if any(r["status"]!="pass" or not r.get("evidence") for r in doc["criteria"]):raise ValueError("All acceptance criteria need passing evidence")
    doc["status"]="completed"
    if apply:_save(path,doc)
    return {"applied":apply,"goal":doc,"note":"Completion represents operator-supplied acceptance evidence."}


def transition(path,action,apply=False):
    """Explicit, reversible pause/resume; cancel preserves evidence."""
    doc=read(path)
    allowed={"pause":({"active"},"paused"),"resume":({"paused"},"active"),"cancel":({"active","paused"},"cancelled")}
    if action not in allowed or doc.get("status") not in allowed[action][0]:
        raise ValueError("Invalid goal state transition")
    doc["status"]=allowed[action][1]
    if apply:_save(path,doc)
    return {"applied":apply,"goal":doc,"note":"Local goal state only; no daemon, model request or active process is started/stopped."}
