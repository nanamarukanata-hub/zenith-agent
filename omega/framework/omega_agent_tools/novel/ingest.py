"""Parse data-only fan formats. This file also runs alone inside bubblewrap."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

LIMIT = 2 * 1024 * 1024


def parse(raw):
    if len(raw) > LIMIT:
        raise ValueError("fan input exceeds 2 MiB")
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    result = dict(approved=False, status="candidates_only", digest=hashlib.sha256(raw).hexdigest())
    if isinstance(data.get("progress"), dict) and "current_chapter" in data["progress"]:
        chapter = data["progress"]["current_chapter"]
        if type(chapter) is not int or chapter < 0:
            raise ValueError("invalid current_chapter")
        return dict(result, format="webnovel-state", current_chapter=chapter)
    if data.get("spec") == "chara_card_v2":
        card = data["data"]
        # No executable extensions, system prompts, example dialogue or post-history commands.
        result.update(format="chara_card_v2", character={
            k: card[k][:3000] for k in ("name", "description", "personality", "scenario")
            if isinstance(card.get(k), str)})
        entries = (card.get("character_book") or {}).get("entries", [])
    elif "entries" in data:
        result["format"] = "world-info"
        entries = data["entries"]
    else:
        raise ValueError("unsupported fan format")
    if isinstance(entries, dict):
        entries = list(entries.values())
    if not isinstance(entries, list) or len(entries) > 2000:
        raise ValueError("invalid lorebook or more than 2000 entries")
    rows = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ValueError("invalid lore entry")
        if entry.get("disable") or entry.get("enabled", True) is not True:
            continue
        keys = entry.get("keys", entry.get("key", []))
        body = entry.get("content")
        if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys) or not isinstance(body, str):
            raise ValueError("invalid lore keys or content")
        rows.append(dict(index=index, keys=keys[:24], content=body[:4000],
                         truncated=len(keys)>24 or len(body)>4000))
    return dict(result, entries=rows)


def ingest(path, sandbox=False):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected regular file")
    with path.open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("fan input exceeds 2 MiB")
    if not sandbox:
        return parse(raw)
    # Only the fixed, standard-library reader is executable. Pass the payload on stdin.
    if sys.platform != "linux" or not Path("/usr/bin/bwrap").is_file():
        raise ValueError("sandbox requires Linux, bubblewrap and /usr/bin/python3")
    args = ["/usr/bin/bwrap", "--unshare-all", "--new-session", "--die-with-parent",
            "--clearenv", "--ro-bind", "/usr", "/usr"]
    for name in ("/lib", "/lib64"):
        if Path(name).exists():
            args += ["--ro-bind", name, name]
    args += ["--ro-bind", str(Path(__file__).resolve()), "/reader.py", "--chdir", "/",
             "/usr/bin/python3", "-I", "-S", "-B", "/reader.py"]
    run = subprocess.run(args, input=raw, capture_output=True, timeout=8, env={})
    if run.returncode:
        raise ValueError("sandbox unavailable or format rejected, no fallback")
    return json.loads(run.stdout)


if __name__ == "__main__":
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (160 << 20, 160 << 20))
    resource.setrlimit(resource.RLIMIT_CPU, (4, 4))
    print(json.dumps(parse(sys.stdin.buffer.read(LIMIT + 1))))
