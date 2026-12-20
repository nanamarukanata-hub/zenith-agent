"""Project-scoped offline lexical / hybrid retrieval. No implicit web access."""

import argparse, json, os, re, sqlite3, sys, unicodedata
from pathlib import Path

DEFAULT = Path.home() / ".zeyin" / "recall.sqlite3"
if not DEFAULT.exists() and (Path.home() / ".zenith" / "recall.sqlite3").exists():
    DEFAULT = Path.home() / ".zenith" / "recall.sqlite3"
KINDS = ("canon", "save", "if", "reference")
SCHEMA = """
CREATE TABLE IF NOT EXISTS evidence(
 id INTEGER PRIMARY KEY,project TEXT NOT NULL,ref TEXT NOT NULL,episode INTEGER NOT NULL,
 kind TEXT NOT NULL,body TEXT NOT NULL,model TEXT,embedding BLOB,UNIQUE(project,ref));
CREATE INDEX IF NOT EXISTS scope ON evidence(project,episode,kind);
CREATE TABLE IF NOT EXISTS words(term TEXT NOT NULL,doc INTEGER NOT NULL REFERENCES evidence(id) ON DELETE CASCADE,
 PRIMARY KEY(term,doc)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS by_doc ON words(doc);
"""


def tokens(text):
    s = unicodedata.normalize("NFKC", text).casefold()
    terms = set()
    for part in re.findall(r"[ぁ-ヿ一-鿿々]+|[a-z0-9]+", s):
        if part.isascii():
            terms.add(part)
        else:
            terms.update(part)
            terms.update(part[i : i + 2] for i in range(len(part) - 1))
    return terms


def validate(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 1000:
        raise ValueError("Expected 1–1000 passage records")
    seen = set()
    for r in rows:
        if (
            not isinstance(r, dict)
            or not isinstance(r.get("ref"), str)
            or not re.fullmatch(r"[A-Za-z0-9_.-]{1,48}", r["ref"])
            or r["ref"] in seen
        ):
            raise ValueError("Invalid or duplicate ref")
        seen.add(r["ref"])
        if (
            r.get("kind") not in KINDS
            or type(r.get("episode")) is not int
            or not 0 <= r["episode"] <= 2147483647
        ):
            raise ValueError("Invalid kind or episode")
        if (
            not isinstance(r.get("text"), str)
            or not r["text"].strip()
            or len(r["text"]) > 1600
        ):
            raise ValueError("Split evidence into passages of 1–1600 characters")


def index(db, project, rows, encoder=None):
    validate(rows)
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(SCHEMA)
    key = encoder.key if encoder else None
    total = len(rows)
    with db:
        db.execute("BEGIN IMMEDIATE")
        rows = [
            r
            for r in rows
            if not db.execute(
                "SELECT 1 FROM evidence WHERE project=? AND ref=? AND episode=? AND kind=? AND body=? AND model IS ?",
                (project, r["ref"], r["episode"], r["kind"], r["text"], key),
            ).fetchone()
        ]
        vectors = (
            encoder.encode([r["text"] for r in rows])
            if encoder and rows
            else [None] * len(rows)
        )
        for r, v in zip(rows, vectors, strict=True):
            db.execute(
                "DELETE FROM evidence WHERE project=? AND ref=?", (project, r["ref"])
            )
            ident = db.execute(
                "INSERT INTO evidence(project,ref,episode,kind,body,model,embedding) VALUES(?,?,?,?,?,?,?)",
                (
                    project,
                    r["ref"],
                    r["episode"],
                    r["kind"],
                    r["text"],
                    encoder.key if encoder else None,
                    v,
                ),
            ).lastrowid
            db.executemany(
                "INSERT INTO words VALUES(?,?)", ((w, ident) for w in tokens(r["text"]))
            )
    return {
        "unchanged": total - len(rows),
        "indexed": len(rows),
        "project": project,
        "semantic": bool(encoder),
    }


def search(db, project, question, through, kinds, limit=5, encoder=None):
    if (
        not 1 <= limit <= 20
        or not 0 <= through <= 2147483647
        or not kinds
        or not set(kinds) <= set(KINDS)
        or not 1 <= len(question.strip()) <= 300
    ):
        raise ValueError("Invalid scope or query")
    terms = sorted(tokens(question))
    if any(len(t) > 1 for t in terms):
        terms = [t for t in terms if len(t) > 1]
    if not terms:
        raise ValueError("No searchable terms")
    scope = (
        "project=? AND episode<=? AND kind IN (" + ",".join("?" for _ in kinds) + ")"
    )
    params = (project, through, *kinds)
    depth = limit * 4
    sql = (
        """SELECT id FROM evidence JOIN words ON doc=id WHERE """
        + scope
        + " AND term IN ("
        + ",".join("?" for _ in terms)
        + ") GROUP BY id ORDER BY sum(CASE WHEN length(term)>1 THEN 4 ELSE 1 END) DESC,ref LIMIT ?"
    )
    rankings = [db.execute(sql, (*params, *terms, depth)).fetchall()]
    if encoder:
        if db.execute(
            "SELECT 1 FROM evidence WHERE "
            + scope
            + " AND (model IS NOT ? OR embedding IS NULL) LIMIT 1",
            (*params, encoder.key),
        ).fetchone():
            raise ValueError("Re-index eligible passages with the same E5 model first")
        vector = encoder.encode([question], query=True)[0]
        rankings.append(
            db.execute(
                "SELECT id FROM evidence WHERE "
                + scope
                + " ORDER BY vec_distance_cosine(embedding,?),ref LIMIT ?",
                (*params, vector, depth),
            ).fetchall()
        )
    scores = {}
    for ranking in rankings:
        for pos, (ident,) in enumerate(ranking, 1):
            scores[ident] = scores.get(ident, 0) + 1 / (60 + pos)
    hits = []
    for ident in sorted(scores, key=scores.get, reverse=True)[:limit]:
        ref, ep, kind, body = db.execute(
            "SELECT ref,episode,kind,body FROM evidence WHERE id=? AND " + scope,
            (ident, *params),
        ).fetchone()
        hits.append(dict(ref=ref, episode=ep, kind=kind, text=body))
    return hits


def main(argv):
    p = argparse.ArgumentParser(prog="zeyin recall")
    p.add_argument("action", choices=["index", "search"])
    p.add_argument("value", help="JSON file for index, query for search")
    p.add_argument("--project", required=True)
    p.add_argument("--db", type=Path, default=DEFAULT)
    p.add_argument("--through", type=int)
    p.add_argument("--kind", action="append", choices=KINDS)
    p.add_argument("--limit", type=int, default=5)
    p.add_argument("--e5", type=Path)
    p.add_argument("--z7-out", type=Path)
    p.add_argument(
        "--plugin",
        default="research",
        choices=["fiction", "research", "audio", "code", "general", "design"],
    )
    a = p.parse_args(argv)
    if not a.project.strip():
        p.error("project required")
    if a.action == "search" and a.through is None:
        p.error("search requires --through")
    if a.action == "index" and a.z7_out:
        p.error("--z7-out requires search")
    db = None
    try:
        path = a.db.expanduser()
        if path.is_symlink():
            raise ValueError("Database symlink rejected")
        encoder = None
        if a.e5:
            from . import e5

            encoder = e5.Encoder(a.e5)
        if a.action == "index":
            src = Path(a.value)
            if src.stat().st_size > 10_000_000:
                raise ValueError("Input too large")
            rows = json.loads(src.read_text(encoding="utf-8-sig"))
            validate(rows)
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not path.exists():
                os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            db = sqlite3.connect(path)
            db.execute("PRAGMA foreign_keys=ON")
            result = index(db, a.project, rows, encoder)
        else:
            db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
            if encoder:
                e5.enable(db)
            db.execute("BEGIN")
            kinds = a.kind or ["canon", "save", "reference"]
            hits = search(db, a.project, a.value, a.through, kinds, a.limit, encoder)
            result = dict(
                project=a.project,
                through=a.through,
                kinds=kinds,
                hits=hits,
                semantic=bool(encoder),
            )
            if a.z7_out:
                if not hits:
                    raise ValueError("No matches to export")
                task = dict(
                    goal=a.value,
                    plugin=a.plugin,
                    must=[f"第{a.through}話まで。根拠の種別と時点を混同しない。"],
                    accept=["不明な情報を創作で補完しない"],
                    sources=[
                        dict(
                            id=h["ref"],
                            text=f"[{h['kind']} / {h['episode']}] " + h["text"],
                            priority=-i,
                        )
                        for i, h in enumerate(hits)
                    ],
                )
                with os.fdopen(
                    os.open(a.z7_out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                    "w",
                    encoding="utf-8",
                ) as f:
                    json.dump(task, f, ensure_ascii=False)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError, ImportError, sqlite3.Error, RuntimeError) as exc:
        print("recall:", exc, file=sys.stderr)
        return 2
    finally:
        if db is not None:
            db.close()
