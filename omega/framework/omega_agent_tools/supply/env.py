"""作業環境を作る。目録（equipment/environment.yaml）といまの機械の差を出し、足りない物だけを、ハッシュを確かめて入れる。

  plan … 何も変えない。差と、同じ入力なら同じ番号を出す
  apply … 番号が合うときだけ実行する。版ごとのフォルダへ入れてから、起動子を1つずつ付け替える
  verify … いま使われる実行ファイルの版とハッシュを照合する
  rollback … 1回分の付け替えを、逆の順に戻す
起動子の先に、この命令が入れたのではない物があれば、上書きせずに退避してから替える。sudo は使わない。
"""
from __future__ import annotations

import bz2
import hashlib
import http.client
import io
import json
import os
import platform
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

import yaml

from ..engine.paths import home, suit_root
from ..govern import audit
from ..govern.redact import mask, secret_values

HOSTS = ("https://github.com/",)
LIMIT = 400 * 1024 * 1024


class EnvError(RuntimeError):
    pass


def manifest() -> dict:
    data = yaml.safe_load((suit_root() / "equipment/environment.yaml").read_text(encoding="utf-8"))
    local = home() / "environment.yaml"
    if local.exists():
        mine = yaml.safe_load(local.read_text(encoding="utf-8")) or {}
        for part in ("tools", "system", "links"):
            ids = {t["id"] for t in mine.get(part) or []}
            data[part] = [t for t in data.get(part) or [] if t["id"] not in ids] + (mine.get(part) or [])
    problems = check(data)
    if problems:
        raise EnvError("目録が正しくない: " + "／".join(problems[:5]))
    return data


def check(data) -> list[str]:
    out, seen = [], set()
    if data.get("schema") != "zeyin/env@1":
        out.append("schema が違う")
    for t in data.get("tools") or []:
        name = t.get("id")
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", str(name)) or name in seen:
            out.append(f"id が無いか、重なっている: {name}")
        seen.add(name)
        if not re.fullmatch(r"[0-9][0-9A-Za-z.+-]*", str(t.get("version"))):
            out.append(f"{name}: 版が決まっていない")
        for b in t.get("bin") or [{}]:
            if not re.fullmatch(r"[A-Za-z0-9._-]+", str(b.get("name"))) or ".." in str(b.get("path", "")) or str(b.get("path", "")).startswith("/"):
                out.append(f"{name}: 起動子の名前か場所が正しくない")
        if t.get("method") in ("archive", "binary"):
            d = t.get("download") or {}
            if not str(d.get("url", "")).startswith(HOSTS) or not re.fullmatch(r"[0-9a-f]{64}", str(d.get("sha256"))):
                out.append(f"{name}: 配布元かハッシュが無い")
            if not all(re.fullmatch(r"[0-9a-f]{64}", str(b.get("sha256"))) for b in t["bin"]):
                out.append(f"{name}: 実行ファイルのハッシュが無い")
        elif t.get("method") == "npm":
            if not re.fullmatch(r"(@[a-z0-9-]+/)?[a-z0-9._-]+", str(t.get("npm"))):
                out.append(f"{name}: npm の名前が正しくない")
        elif t.get("method") != "present":
            out.append(f"{name}: 入れ方が分からない")
    return out


# --- いまの機械 ------------------------------------------------------------------
def bin_dir() -> Path:
    return Path(os.environ.get("ZEYIN_BIN") or Path.home() / ".local/bin").expanduser()


def tools_dir() -> Path:
    return home() / "tools"


def sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _clean_env() -> dict:
    keep = ("PATH", "HOME", "LANG", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS")
    return {k: os.environ[k] for k in keep if k in os.environ} | {"NO_COLOR": "1", "CI": "1"}


def _version(argv) -> str | None:
    try:
        done = subprocess.run([str(a) for a in argv], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90, env=_clean_env())
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"(\d+(?:\.\d+)+(?:[-+][0-9A-Za-z.]+)?)", done.stdout + done.stderr)
    return m[1] if m else None


def _found(tool, b) -> Path | None:
    """使われる場所: 目録で決めた場所 → 起動子。PATH の別の版は、使わないので見ない。"""
    for path in [*(Path(p).expanduser() for p in tool.get("at") or []), bin_dir() / b["name"]]:
        if path.exists():
            return path
    return None


def state(tool) -> dict:
    rows = []
    for b in tool["bin"]:
        path = _found(tool, b)
        if not path:
            rows.append({"name": b["name"], "state": "missing", "path": None, "version": None})
            continue
        real = Path(os.path.realpath(path))
        version = _version([path, *tool.get("check", ["--version"])])
        digest = sha256(real)
        good = version == tool["version"] and (not b.get("sha256") or digest == b["sha256"])
        why = None if good else f"版 {version}（目録 {tool['version']}）" if version != tool["version"] else "ハッシュが目録と違う"
        rows.append({"name": b["name"], "state": "ok" if good else "differs", "path": str(path), "version": version, "why": why})
    return {"id": tool["id"], "role": tool.get("role"), "want": tool["version"], "required": tool.get("required", False), "bins": rows,
            "state": "ok" if all(r["state"] == "ok" for r in rows) else "missing" if any(r["state"] == "missing" for r in rows) else "differs"}


def system(data) -> list[dict]:
    rows = []
    for s in data.get("system") or []:
        got = _version(s["command"])
        num = lambda v: [int(x) for x in re.findall(r"\d+", v)[:3]]
        ok = got is not None and num(got) >= num(s["at_least"])
        rows.append({"id": s["id"], "version": got, "at_least": s["at_least"], "state": "ok" if ok else "missing" if got is None else "too_old", "for": s.get("for")})
    return rows


def plan(only=None) -> dict:
    data = manifest()
    if data["platform"] != f"{platform.system().lower()}-{platform.machine()}":
        raise EnvError(f"この目録は {data['platform']} 用")
    unknown = set(only or []) - {t["id"] for t in data["tools"]}
    if unknown:
        raise EnvError(f"目録に無い: {', '.join(sorted(unknown))}")
    tools = [state(t) for t in data["tools"] if not only or t["id"] in only]
    base = system(data)
    lacking = {s["id"]: s for s in base if s["state"] != "ok"}
    actions, blocked = [], []
    by_id = {t["id"]: t for t in data["tools"]}
    for s in tools:
        if s["state"] == "ok":
            continue
        tool = by_id[s["id"]]
        need = [i for i, row in lacking.items() if row["for"] is None or s["id"] in row["for"]]
        if tool["method"] == "present" or need:
            blocked.append({"id": s["id"], "why": f"先に要る物: {', '.join(need)}" if need else "自動では入れられない。手で用意する"})
            continue
        actions.append({"id": s["id"], "do": "install" if s["state"] == "missing" else "replace", "version": tool["version"], "method": tool["method"],
                        "from": (tool.get("download") or {}).get("url") or f"npm:{tool['npm']}@{tool['version']}",
                        "to": str(tools_dir() / s["id"] / tool["version"]), "links": [str(bin_dir() / b["name"]) for b in tool["bin"]], "why": [b["why"] for b in s["bins"] if b.get("why")]})
    body = {"schema": "zeyin.env-plan", "platform": data["platform"], "actions": actions, "manifest": audit.digest(data)}
    return {**body, "plan_digest": audit.digest(body), "tools": tools, "system": base, "blocked": blocked}


# --- 入れる ------------------------------------------------------------------------
def _download(url) -> bytes:
    """curl があれば curl で、無ければ標準ライブラリで。どちらも環境のプロキシ設定に従い、https 以外へは移らない。"""
    curl = shutil.which("curl")
    if not curl:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "zeyin-env"}), timeout=120) as r:
            if not r.geturl().startswith("https://"):
                raise EnvError("https でない場所へ移された")
            return r.read(LIMIT + 1)
    with tempfile.TemporaryDirectory(prefix="zeyin-fetch-") as tmp:
        out = Path(tmp) / "file"
        done = subprocess.run([curl, "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https", "--max-filesize", str(LIMIT), "-A", "zeyin-env", "-m", "600", "-o", str(out), url],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=660, env=_clean_env())
        if done.returncode:
            raise OSError(f"curl 終了コード {done.returncode}: {done.stderr.strip()}")
        return out.read_bytes()


def fetch(url, want) -> bytes:
    if not url.startswith(HOSTS):
        raise EnvError(f"目録に無い配布元: {url}")
    data, why = None, ""
    for _ in range(3):  # 途中で切れるのは一時障害として、合計3回まで。ハッシュ違いは再試行しない
        try:
            data = _download(url)
            break
        except (OSError, EOFError, http.client.HTTPException, subprocess.TimeoutExpired) as e:
            why = str(e)
    if data is None:
        raise EnvError("取れない: " + mask(f"{url}（{why[-300:]}）", secret_values(dict(os.environ)))[0])
    if len(data) > LIMIT:
        raise EnvError("配布物が大きすぎる")
    got = hashlib.sha256(data).hexdigest()
    if got != want:
        raise EnvError(f"配布物のハッシュが目録と違う。入れない: {url}（{got[:12]}…）")
    return data


def member(data: bytes, url: str, name: str | None) -> bytes:
    """要る1ファイルだけを取り出す。書庫の中の道筋は、そのままは使わない。"""
    if url.endswith(".bz2") and not url.endswith(".tar.bz2"):
        return bz2.decompress(data)
    if url.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return z.read(name)
    if url.endswith((".tar.gz", ".tgz", ".tar.xz", ".tar.bz2")):
        with tarfile.open(fileobj=io.BytesIO(data)) as t:
            f = t.extractfile(name)
            if f is None:
                raise EnvError(f"書庫に {name} が無い")
            return f.read()
    return data


def _install(tool, final: Path) -> None:
    """別の場所で作り、確かめてから、版のフォルダへ一度に移す。"""
    final.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    work = Path(tempfile.mkdtemp(prefix=f".{tool['id']}-", dir=final.parent))
    try:
        if tool["method"] == "npm":
            argv = ["npm", "install", "--prefix", str(work), "--no-audit", "--no-fund", "--loglevel=error", f"{tool['npm']}@{tool['version']}"]
            if not tool.get("scripts"):
                argv.insert(2, "--ignore-scripts")
            done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=900, env=_clean_env())
            if done.returncode:
                raise EnvError(f"npm が失敗: {mask((done.stderr or done.stdout)[-400:], secret_values(dict(os.environ)))[0]}")
        else:
            data = fetch(tool["download"]["url"], tool["download"]["sha256"])
            for b in tool["bin"]:
                raw = member(data, tool["download"]["url"], b.get("member"))
                if hashlib.sha256(raw).hexdigest() != b["sha256"]:
                    raise EnvError(f"実行ファイルのハッシュが目録と違う: {b['name']}")
                (work / b["name"]).write_bytes(raw)
                (work / b["name"]).chmod(0o755)
        for b in tool["bin"]:
            path = work / (b.get("path") or b["name"])
            got = _version([path, *tool.get("check", ["--version"])])
            if got != tool["version"]:
                raise EnvError(f"入れた物の版が違う: {b['name']} は {got}（目録 {tool['version']}）")
        if final.exists():
            final.rename(final.with_name(final.name + ".old-" + uuid.uuid4().hex[:6]))
        work.rename(final)
        final.chmod(0o755)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _swap(link: Path, target: Path, keep: Path) -> dict:
    """起動子を替える。前の物は keep に残す。"""
    link.parent.mkdir(parents=True, exist_ok=True)
    before = None
    if link.is_symlink():
        before = {"link": os.readlink(link)}
    elif link.exists():
        keep.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copy2(link, keep / link.name)
        before = {"file": str(keep / link.name), "sha256": sha256(link)}
    temp = link.with_name(f".{link.name}.{uuid.uuid4().hex[:6]}")
    temp.symlink_to(target)
    os.replace(temp, link)
    return {"link": str(link), "before": before, "after": str(target)}


def journal(stamp) -> Path:
    return home() / "state" / "env" / stamp


def apply(expect: str, only=None, say=lambda s: None) -> dict:
    planned = plan(only)
    if planned["plan_digest"] != expect:
        raise EnvError("予行のあとで、機械か目録が変わった。予行からやり直す")
    if planned["blocked"]:
        say("飛ばす: " + "、".join(f"{b['id']}（{b['why']}）" for b in planned["blocked"]))
    by_id = {t["id"]: t for t in manifest()["tools"]}
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    folder = journal(stamp)
    folder.mkdir(parents=True, mode=0o700)
    log = {"id": stamp, "plan_digest": expect, "swaps": [], "done": [], "failed": None}
    path = folder / "journal.json"
    save = lambda: path.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    save()
    for a in planned["actions"]:
        tool, final = by_id[a["id"]], Path(a["to"])
        say(f"{a['id']} {a['version']} を入れる")
        try:
            _install(tool, final)
            for b in tool["bin"]:
                log["swaps"].append(_swap(bin_dir() / b["name"], final / (b.get("path") or b["name"]), folder / "before"))
                save()
            now = state(tool | {"at": []})
            if now["state"] != "ok":
                raise EnvError(f"入れたあとの確認に落ちた: {[b.get('why') for b in now['bins']]}")
        except (EnvError, OSError, subprocess.TimeoutExpired, KeyError, zipfile.BadZipFile, tarfile.TarError) as e:
            log["failed"] = {"id": a["id"], "why": str(e)[:600]}
            save()
            break
        log["done"].append(a["id"])
        save()
    return {**log, "left": [a["id"] for a in planned["actions"] if a["id"] not in log["done"]], "blocked": planned["blocked"]}


def rollback(stamp) -> dict:
    """逆の順に戻す。替えたあとで誰かが変えた起動子には触らず、そう報告する。"""
    path = journal(stamp) / "journal.json"
    if not re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{4}", stamp) or not path.is_file():
        raise EnvError(f"記録が無い: {stamp}")
    log, back, left = json.loads(path.read_text(encoding="utf-8")), [], []
    for s in reversed(log["swaps"]):
        link = Path(s["link"])
        if not link.is_symlink() or os.readlink(link) != s["after"]:
            left.append(s["link"])
            continue
        before = s["before"]
        if before is None:
            link.unlink()
        elif "link" in before:
            temp = link.with_name(f".{link.name}.{uuid.uuid4().hex[:6]}")
            temp.symlink_to(before["link"])
            os.replace(temp, link)
        else:
            if sha256(before["file"]) != before["sha256"]:
                left.append(s["link"])
                continue
            temp = link.with_name(f".{link.name}.{uuid.uuid4().hex[:6]}")
            shutil.copy2(before["file"], temp)
            os.replace(temp, link)
        back.append(s["link"])
    return {"id": stamp, "restored": back, "changed_since": left}


def verify(only=None) -> dict:
    p = plan(only)
    bad = [t["id"] for t in p["tools"] if t["state"] != "ok" and t["required"]] + [s["id"] for s in p["system"] if s["state"] != "ok" and s["for"] is None]
    return {"ok": not bad, "bad": bad, "optional_missing": [t["id"] for t in p["tools"] if t["state"] != "ok" and not t["required"]], "tools": p["tools"], "system": p["system"]}


def capture() -> dict:
    """いまの機械から、目録に無い道具の一覧を作る。版とハッシュだけを書き、設定・認証・環境変数には触れない。"""
    known = {b["name"] for t in manifest()["tools"] for b in t["bin"]}
    rows = []
    for path in sorted(bin_dir().iterdir()) if bin_dir().is_dir() else ():
        if path.name in known or path.name.startswith(".") or not os.access(path, os.X_OK) or path.is_dir():
            continue
        real = os.path.realpath(path)
        rows.append({"id": re.sub(r"[^a-z0-9_-]", "-", path.name.lower()), "path": str(path).replace(str(Path.home()), "~"), "real": real.replace(str(Path.home()), "~"),
                     "sha256": sha256(real) if os.path.isfile(real) else None})
    return {"captured": rows, "note": "版は確かめていない。method: present の行として environment.yaml に写す"}
