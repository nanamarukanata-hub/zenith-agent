"""Explicit, read-only links to local engine installations and evidence tables."""
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from contextlib import closing

from .scene import number, require, label


def read_text(path, limit=8 * 1024 * 1024):
    path = Path(path)
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= limit,
            "expected a bounded, regular input file")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(len(data) <= limit, "input too large")
    return data.decode("utf-8-sig")


def distinct(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate JSON key")
    return result


def load(path):
    return json.loads(read_text(path), object_pairs_hook=distinct)


def bind(directory):
    import yaml
    root = Path(directory).resolve(strict=True)
    manifest_file = root / "current-manifest.json"
    raw = read_text(manifest_file)
    manifest = json.loads(raw, object_pairs_hook=distinct)
    rows = manifest["resources"]
    require(isinstance(rows, dict) and "SESSION-CONTRACT.yaml" in rows, "missing session contract")
    found = []
    for rel, digest in rows.items():
        path = (root / rel).resolve(strict=True)
        require(path.is_relative_to(root) and path == root / rel and not Path(rel).is_absolute()
                and path.is_file(), "unsafe resource path")
        hash_ = sha256()
        with path.open("rb") as src:
            for chunk in iter(lambda: src.read(65536), b""):
                hash_.update(chunk)
        require(hash_.hexdigest() == digest, "engine manifest digest mismatch")
        if path.name == "current-save.yaml":
            found.append(path)
    require(len(found) == 1, "expected a single current SAVE")
    data = read_text(found[0], 2*1024*1024)
    save = yaml.safe_load(data)
    through = number(save["confirmed_through_episode"])
    require(number(save["next_rewrite_episode"]) == through + 1, "SAVE successor mismatch")
    return dict(revision=label(manifest["revision"]), confirmed=through, next=through+1,
                manifest_sha256=sha256(manifest_file.read_bytes()).hexdigest(), resources=len(rows),
                save_sha256=sha256(data.encode()).hexdigest())


def lookup(database, speaker, listener):
    """Never infer a chronology from an undated address table."""
    path = Path(database).resolve(strict=True)
    require(path.is_file(), "expected local SQLite database")
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=2)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        require(db.execute("SELECT type FROM sqlite_master WHERE name='addresses'").fetchone()
                == ("table",), "no address table")
        rows = db.execute(
            "SELECT id, substr(observed_address,1,120), substr(evidence_id,1,120) "
            "FROM addresses WHERE from_name=? AND to_name=? ORDER BY id LIMIT 20",
            (label(speaker), label(listener))).fetchall()
    return {"status": "undated_candidates_only", "rows": rows, "approved": False}


def request(doc, task, report, location, session=None):
    """Map the validated scene to the existing production preflight, in test mode."""
    state = task["state"]
    serial = doc.get("binding")
    scope = "replica" if serial else "generic"
    names = {k: v["name"] for k, v in state["cast"].items()}
    require(len(set(names.values())) == len(names), "disambiguate names before v46 export")
    profiles = {}
    for who, person in state["cast"].items():
        knowledge = [slot + "=" + f["value"] for slot, f in report["selected"].items()
                     if who in f["known"]]
        addresses = [names[k] + "→" + v for k, v in person["address"].items()]
        profiles[names[who]] = {
            "voice": person["voice"], "values": person["aim"], "decision": person["boundary"],
            "relationships": "、".join(addresses) or "関係は未確認。補完しない。",
            "knowledge": "。".join(knowledge) or "場面で直接観察した範囲に限る。",
            "source": "scene/" + report["scene_sha256"]}
    card = dict(location=label(location), participants=list(names.values()), pov=names[doc["pov"]],
                purpose=doc["goal"], change=doc["stop"], kind="fiction",
                planned_actions=state["beats"], resources_before=state["before"],
                resources_after=state["after"])
    result = dict(scope=scope, mode="test", episode=doc["episode"], profiles=profiles, scenes=[card],
                  continuity=json.dumps([doc["series"], doc["branch"], doc["scope"]], ensure_ascii=False),
                  request_text="試作のみ。" + doc["goal"])
    if serial:
        require(session is not None and session["scope"] == scope and
                session["manifest"] == serial["manifest_sha256"] and
                session["save_sha256"] == serial["save_sha256"] and
                session["next_episode"] == serial["next"], "provide matching bootstrap via --session")
        result["resume_binding"] = label(session["binding"])
    return result
