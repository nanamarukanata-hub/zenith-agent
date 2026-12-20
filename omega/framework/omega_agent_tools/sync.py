"""Conflict-aware bidirectional synchronization of managed Markdown notes."""
from __future__ import annotations
import hashlib
import json
import os
import tempfile
from pathlib import Path
from .memory import Memory,MAX_NOTE

def digest(data):return hashlib.sha256(data).hexdigest()
def render(note):return ("# "+note["title"]+"\n\n"+note["body"]+"\n").encode("utf-8")

def _atomic(path,data):
    fd,name=tempfile.mkstemp(prefix=".zeyin-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:f.write(data)
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)

def parse(data):
    if len(data)>MAX_NOTE+1000:raise ValueError("Markdown too large")
    text=data.decode("utf-8").replace("\r\n","\n")
    title,sep,body=text.partition("\n\n")
    if not sep or not title.startswith("# ") or not title[2:].strip() or len(title[2:])>200 or not body.strip():
        raise ValueError("Managed markdown must start with '# Title' and a blank line")
    return title[2:],body.removesuffix("\n")

def synchronize(db,folder,apply=False):
    folder=Path(folder)
    if folder.is_symlink():raise ValueError("Symlinked vault disallowed")
    if folder.exists() and not folder.is_dir():raise ValueError("Vault is not a directory")
    manifest=folder/".zeyin-sync.json";base={}
    if not manifest.exists() and (folder/".zenith-sync.json").exists():manifest=folder/".zenith-sync.json"
    if manifest.exists():
        if manifest.is_symlink() or manifest.stat().st_size>1024*1024:raise ValueError("Unsafe sync manifest")
        raw=json.loads(manifest.read_text(encoding="utf-8"))
        if raw.get("schema")!=1 or not isinstance(raw.get("notes"),dict):raise ValueError("Invalid manifest")
        base=raw["notes"]
    changes=[];updated=dict(base)
    with Memory(db) as memory:
        notes=[dict(r) for r in memory.conn.execute("SELECT * FROM notes ORDER BY id")]
        if apply:folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        for note in notes:
            ident=str(note["id"]);path=folder/f"note-{ident}.md";canonical=render(note);dbhash=digest(canonical);old=base.get(ident)
            if "\n" in note["title"] or "\r" in note["title"]: 
                changes.append({"id":ident,"action":"conflict","reason":"multiline title unsupported"});continue
            if path.is_symlink():
                changes.append({"id":ident,"action":"conflict","reason":"symlink"});continue
            if not path.exists():
                action="conflict" if old else "export"
                changes.append({"id":ident,"action":action,"reason":"missing after sync" if old else "new note"})
                if apply and not old:
                    # Existing files must never be overwritten on initial sync.
                    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
                    with os.fdopen(fd,"wb") as f:f.write(canonical)
                    updated[ident]=dbhash
                continue
            if not path.is_file() or path.stat().st_size>MAX_NOTE+1000:
                changes.append({"id":ident,"action":"conflict","reason":"invalid file"});continue
            data=path.read_bytes();filehash=digest(data)
            if filehash==dbhash:
                if apply:updated[ident]=dbhash
                continue
            if old is None or (dbhash!=old and filehash!=old):
                changes.append({"id":ident,"action":"conflict","reason":"both sides changed or no baseline"});continue
            if filehash==old:
                changes.append({"id":ident,"action":"export"})
                if apply:_atomic(path,canonical);updated[ident]=dbhash
            elif dbhash==old:
                try:title,body=parse(data)
                except (ValueError,UnicodeError):
                    changes.append({"id":ident,"action":"conflict","reason":"invalid markdown"});continue
                changes.append({"id":ident,"action":"import"})
                if apply:
                    with memory.conn:
                        result=memory.conn.execute("UPDATE notes SET title=?,body=? WHERE id=? AND title=? AND body=?",(title,body,note["id"],note["title"],note["body"]))
                        if result.rowcount!=1:raise ValueError("Note changed concurrently")
                    # Canonical format is required; preserve exact local source otherwise conflict next time.
                    normalized=render({"title":title,"body":body})
                    if normalized!=data:_atomic(path,normalized)
                    updated[ident]=digest(normalized)
        for ident in base.keys()-{str(n["id"]) for n in notes}:
            changes.append({"id":ident,"action":"conflict","reason":"DB note missing; file not deleted"})
        if apply:_atomic(manifest,(json.dumps({"schema":1,"notes":updated},indent=2)+"\n").encode())
    return {"applied":apply,"changes":changes,"conflicts":sum(x["action"]=="conflict" for x in changes)}
