"""作業環境を作る。目録（equipment/environment.yaml）といまの機械の差を出し、足りない物だけを、ハッシュを確かめて入れる。

  plan … 何も変えない。差と、同じ入力なら同じ番号を出す
  apply … 番号が合うときだけ実行する。版ごとのフォルダへ入れてから、起動子を1つずつ付け替える
  verify … いま使われる実行ファイルの版とハッシュを照合する
  rollback … 1回分の付け替えを、逆の順に戻す
  capture … いまの機械を写し取り、目録に無い道具を ZEYIN_HOME/environment.yaml の行にする（--execute で書く）
起動子の先に、この命令が入れたのではない物があれば、上書きせずに退避してから替える。sudo は使わない。

入れ方（method）
  archive / binary … GitHub の配布物。配布物と実行ファイルの両方のハッシュを照合する
  npm  … npm の版を固定して、版ごとのフォルダへ入れる
  uv   … PyPI の版を固定して、uv tool で版ごとのフォルダへ入れる
  local … 配布元の無い実行ファイル。ZEYIN_HOME/store に写した物を、ハッシュで照合して戻す
  present … 入れない。あるかどうかと、版かハッシュだけを確かめる（イメージが用意する物など）
版（check）
  既定は「--version を動かして読む」。meta は動かさずに、npm の package.json か Python の dist-info から読む。
  present と local は、全部の実行ファイルにハッシュがあれば、版を書かなくてよい（ハッシュで固定する）。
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
HEX = re.compile(r"[0-9a-f]{64}")
METHODS = ("archive", "binary", "npm", "uv", "local", "present")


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
        method, bins = t.get("method"), t.get("bin") or [{}]
        hashed = all(HEX.fullmatch(str(b.get("sha256"))) for b in bins)
        if not (t.get("version") is None and method in ("present", "local") and hashed) and not re.fullmatch(r"[0-9][0-9A-Za-z.+-]*", str(t.get("version"))):
            out.append(f"{name}: 版が決まっていない（present と local は、ハッシュで固定するなら版を書かなくてよい）")
        if t.get("check") not in (None, "meta") and not isinstance(t.get("check"), list):
            out.append(f"{name}: check は引数の並びか meta")
        if t.get("check") == "meta" and method not in ("npm", "uv"):
            out.append(f"{name}: meta で版を読めるのは npm と uv だけ")
        for b in bins:
            if not re.fullmatch(r"[A-Za-z0-9._-]+", str(b.get("name"))) or ".." in str(b.get("path", "")) or str(b.get("path", "")).startswith("/"):
                out.append(f"{name}: 起動子の名前か場所が正しくない")
        for where in t.get("at") or []:
            if not str(where).startswith(("/", "~/")):
                out.append(f"{name}: at は絶対パスか ~/ で書く")
        if method in ("archive", "binary"):
            d = t.get("download") or {}
            if not str(d.get("url", "")).startswith(HOSTS) or not HEX.fullmatch(str(d.get("sha256"))):
                out.append(f"{name}: 配布元かハッシュが無い")
            if not hashed:
                out.append(f"{name}: 実行ファイルのハッシュが無い")
        elif method == "npm":
            if not re.fullmatch(r"(@[a-z0-9-]+/)?[a-z0-9._-]+", str(t.get("npm"))):
                out.append(f"{name}: npm の名前が正しくない")
        elif method == "uv":
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", str(t.get("pypi"))):
                out.append(f"{name}: PyPI の名前が正しくない")
            if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._\[\],<>=!~-]*", str(w)) for w in t.get("with") or []):
                out.append(f"{name}: with の書き方が正しくない")
        elif method == "local":
            if not hashed:
                out.append(f"{name}: 保管庫から戻すには、実行ファイルのハッシュが要る")
        elif method != "present":
            out.append(f"{name}: 入れ方が分からない（{'・'.join(METHODS)}）")
    return out


# --- いまの機械 ------------------------------------------------------------------
def bin_dir() -> Path:
    return Path(os.environ.get("ZEYIN_BIN") or Path.home() / ".local/bin").expanduser()


def tools_dir() -> Path:
    return home() / "tools"


def store() -> Path:
    """配布元の無い実行ファイルの保管庫。ファイル名は中身の SHA-256。"""
    return home() / "store" / "sha256"


def uv_tools_dir() -> Path:
    return Path(os.environ.get("UV_TOOL_DIR") or Path.home() / ".local/share/uv/tools").expanduser()


def _uv() -> str | None:
    for path in (bin_dir() / "uv", shutil.which("uv")):
        if path and os.access(path, os.X_OK):
            return str(path)
    return None


def sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _clean_env() -> dict:
    keep = ("PATH", "HOME", "LANG", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS",
            "REQUESTS_CA_BUNDLE", "UV_NATIVE_TLS", "UV_INDEX_URL", "UV_DEFAULT_INDEX", "UV_EXTRA_INDEX_URL", "PIP_INDEX_URL", "npm_config_registry", "NPM_CONFIG_REGISTRY")
    return {k: os.environ[k] for k in keep if k in os.environ} | {"NO_COLOR": "1", "CI": "1"}


def _version(argv, timeout=90) -> str | None:
    try:
        done = subprocess.run([str(a) for a in argv], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, env=_clean_env())
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"(\d+(?:\.\d+)+(?:[-+][0-9A-Za-z.]+)?)", done.stdout + done.stderr)
    return m[1] if m else None


def _norm(name) -> str:
    return re.sub(r"[-_.]+", "_", str(name)).lower()


def _npm_root(real: Path, package: str | None = None) -> tuple[str, Path] | None:
    """実体の道筋から、それを含む npm の包み（名前・場所）を探す。いちばん内側の node_modules を採る。"""
    parts = real.parts
    for i in range(len(parts) - 2, -1, -1):
        if parts[i] != "node_modules" or parts[i + 1] == ".bin":
            continue
        scoped = parts[i + 1].startswith("@") and i + 2 < len(parts)
        name = "/".join(parts[i + 1:i + 3]) if scoped else parts[i + 1]
        root = Path(*parts[:i + (3 if scoped else 2)])
        if (root / "package.json").is_file() and (package is None or name == package):
            return name, root
    return None


def _shim_npm(path: Path, package: str | None = None) -> tuple[str, Path] | None:
    """pnpm などの shim（台本）が指す npm の包みを、台本に書かれた絶対パスからたどる。台本は動かさない。"""
    try:
        with open(path, "rb") as f:
            text = f.read(65536).decode("utf-8", "replace")
    except OSError:
        return None
    if not text.startswith("#!"):
        return None
    found = []
    for m in re.finditer(r"(/[^\s'\":]*?/node_modules/(?:@[^/\s'\":]+/)?[^/\s'\":.][^/\s'\":]*)", text):
        hit = _npm_root(Path(m[1]) / "package.json", package)
        if hit and hit not in found:
            found.append(hit)
    return next((h for h in found if h[0].split("/")[-1] == path.name), found[0] if found else None)


def _dist_version(real: Path, package: str) -> str | None:
    """Python の環境の dist-info から版を読む。実体から上へ3段までの環境を見る。"""
    want = _norm(package)
    for up in list(real.parents)[:3]:
        for info in up.glob("lib/python*/site-packages/*.dist-info"):
            name, _, version = info.name[:-len(".dist-info")].rpartition("-")
            if _norm(name) == want:
                return version
    return None


def _meta_version(path, tool) -> str | None:
    """npm と uv で入れた物は、動かさずに入れ物の記録から版を読む。"""
    real = Path(os.path.realpath(path))
    if tool.get("method") == "npm":
        found = _npm_root(real, tool.get("npm")) or _shim_npm(real, tool.get("npm"))
        if not found:
            return None
        try:
            return json.loads((found[1] / "package.json").read_text(encoding="utf-8")).get("version")
        except (OSError, ValueError):
            return None
    if tool.get("method") == "uv":
        return _dist_version(real, tool.get("pypi"))
    return None


def tool_version(path, tool) -> str | None:
    if tool.get("version") is None:
        return None
    if tool.get("check") == "meta":
        return _meta_version(path, tool)
    return _version([path, *(tool.get("check") or ["--version"])])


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
        version = tool_version(path, tool)
        digest = sha256(real) if b.get("sha256") and real.is_file() else None
        same = tool.get("version") is None or version == tool["version"]
        good = same and (not b.get("sha256") or digest == b["sha256"])
        why = None if good else f"版 {version}（目録 {tool['version']}）" if not same else "ハッシュが目録と違う"
        rows.append({"name": b["name"], "state": "ok" if good else "differs", "path": str(path), "version": version, "why": why})
    return {"id": tool["id"], "role": tool.get("role"), "want": tool.get("version") or "（ハッシュで固定）", "method": tool.get("method"), "required": tool.get("required", False), "bins": rows,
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
        if tool["method"] == "uv" and not _uv():
            need.append("uv")
        if tool["method"] == "local":
            need += [f"保管庫の {b['name']}" for b in tool["bin"] if not (store() / b["sha256"]).is_file()]
        if tool["method"] == "present" or need:
            blocked.append({"id": s["id"], "why": f"先に要る物: {', '.join(need)}" if need else "自動では入れられない。手で用意する"})
            continue
        actions.append({"id": s["id"], "do": "install" if s["state"] == "missing" else "replace", "version": tool.get("version"), "method": tool["method"],
                        "from": source(tool), "to": str(folder(tool)), "links": [str(bin_dir() / b["name"]) for b in tool["bin"]], "why": [b["why"] for b in s["bins"] if b.get("why")]})
    body = {"schema": "zeyin.env-plan", "platform": data["platform"], "actions": actions, "manifest": audit.digest(data)}
    return {**body, "plan_digest": audit.digest(body), "tools": tools, "system": base, "blocked": blocked}


def source(tool) -> str:
    m = tool["method"]
    if m == "npm":
        return f"npm:{tool['npm']}@{tool['version']}"
    if m == "uv":
        return f"pypi:{tool['pypi']}=={tool['version']}" + "".join(f" +{w}" for w in tool.get("with") or [])
    if m == "local":
        return "store:" + ",".join(b["sha256"][:12] for b in tool["bin"])
    return tool["download"]["url"]


def folder(tool) -> Path:
    return tools_dir() / tool["id"] / (tool.get("version") or tool["bin"][0]["sha256"][:12])


def binpath(tool, b) -> str:
    return b.get("path") or (f"bin/{b['name']}" if tool["method"] == "uv" else b["name"])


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


def _install_uv(tool, final: Path) -> None:
    """uv の環境は自分の場所を書き込むので、移さずに版のフォルダへ直に作る。落ちたら消して、前の物を戻す。"""
    final.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    old = final.with_name(final.name + ".old-" + uuid.uuid4().hex[:6]) if final.exists() else None
    if old:
        final.rename(old)
    final.mkdir(mode=0o755)
    argv = [_uv(), "tool", "install", "--quiet", f"{tool['pypi']}=={tool['version']}", *[x for w in tool.get("with") or [] for x in ("--with", w)],
            *(["--python", str(tool["python"])] if tool.get("python") else [])]
    try:
        done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=900,
                              env=_clean_env() | {"UV_TOOL_DIR": str(final / "venvs"), "UV_TOOL_BIN_DIR": str(final / "bin"), "UV_NO_MODIFY_PATH": "1"})
        if done.returncode:
            raise EnvError(f"uv が失敗: {mask((done.stderr or done.stdout)[-400:], secret_values(dict(os.environ)))[0]}")
        for b in tool["bin"]:
            got = tool_version(final / binpath(tool, b), tool)
            if got != tool["version"]:
                raise EnvError(f"入れた物の版が違う: {b['name']} は {got}（目録 {tool['version']}）")
    except BaseException:
        shutil.rmtree(final, ignore_errors=True)
        if old:
            old.rename(final)
        raise


def _install(tool, final: Path) -> None:
    """別の場所で作り、確かめてから、版のフォルダへ一度に移す。"""
    if tool["method"] == "uv":
        return _install_uv(tool, final)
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
        elif tool["method"] == "local":
            for b in tool["bin"]:
                raw = (store() / b["sha256"]).read_bytes()
                if hashlib.sha256(raw).hexdigest() != b["sha256"]:
                    raise EnvError(f"保管庫の中身が名前のハッシュと違う: {b['name']}")
                (work / b["name"]).write_bytes(raw)
                (work / b["name"]).chmod(0o755)
        else:
            data = fetch(tool["download"]["url"], tool["download"]["sha256"])
            for b in tool["bin"]:
                raw = member(data, tool["download"]["url"], b.get("member"))
                if hashlib.sha256(raw).hexdigest() != b["sha256"]:
                    raise EnvError(f"実行ファイルのハッシュが目録と違う: {b['name']}")
                (work / b["name"]).write_bytes(raw)
                (work / b["name"]).chmod(0o755)
        for b in tool["bin"]:
            path = work / binpath(tool, b)
            got = tool_version(path, tool)
            if tool.get("version") is not None and got != tool["version"]:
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
    where = journal(stamp)
    where.mkdir(parents=True, mode=0o700)
    log = {"kind": "environment", "id": stamp, "plan_digest": expect, "swaps": [], "done": [], "failed": None}
    path = where / "journal.json"
    save = lambda: path.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    save()
    for a in planned["actions"]:
        tool, final = by_id[a["id"]], Path(a["to"])
        say(f"{a['id']} {a['version']} を入れる")
        try:
            _install(tool, final)
            for b in tool["bin"]:
                log["swaps"].append(_swap(bin_dir() / b["name"], final / binpath(tool, b), where / "before"))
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


def read_journal(stamp) -> dict:
    path = journal(stamp) / "journal.json"
    if not re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{4}", stamp) or not path.is_file():
        raise EnvError(f"記録が無い: {stamp}")
    log = json.loads(path.read_text(encoding="utf-8"))
    if log.get("id") != stamp or not isinstance(log.get("swaps"), list):
        raise EnvError("復元記録の番号か内容が正しくない")
    return log


def rollback(stamp, *, environment_only=False, expected=None) -> dict:
    """逆の順に戻す。替えたあとで誰かが変えた起動子には触らず、そう報告する。"""
    from ..govern import audit
    log, back, left = read_journal(stamp), [], []
    if expected is not None and audit.digest(log) != expected:
        raise EnvError("承認後に復元記録が変わった")
    if environment_only:
        launchers = _launcher_names()
        if (log.get("kind") == "launchers" or any(Path(s["link"]).name in launchers for s in log["swaps"])
                or ("kind" not in log and log["swaps"] and not log.get("done"))):
            raise EnvError("起動子を戻すには launchers restore を使う")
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


def _launcher_names() -> set[str]:
    from . import launchers
    try:
        return set(launchers.table())
    except EnvError:
        return set()


def _kind(real: Path) -> dict:
    """実体の場所から入れ方を見分ける。npm と uv は入れ物の記録から版を読み、何も動かさない。"""
    found = _npm_root(real) or _shim_npm(real)
    if found:
        name, root = found
        try:
            pkg = json.loads((root / "package.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pkg = {}
        scripts = pkg.get("scripts") or {}
        return {"key": f"npm:{name}", "method": "npm", "npm": name, "version": pkg.get("version"), "check": "meta",
                **({"scripts": True} if any(k in scripts for k in ("preinstall", "install", "postinstall")) else {})}
    if real.is_relative_to(uv_tools_dir()):
        name = real.relative_to(uv_tools_dir()).parts[0]
        return {"key": f"uv:{name}", "method": "uv", "pypi": name, "version": _dist_version(real, name), "check": "meta"}
    try:
        with open(real, "rb") as f:
            elf = f.read(4) == b"\x7fELF"
    except OSError:
        elf = False
    return {"key": f"file:{real}", "method": "present", "elf": elf}


def _tilde(path) -> str:
    text, mine = str(path), str(Path.home())
    return "~" + text[len(mine):] if text == mine or text.startswith(mine + "/") else text


def _seat_bins() -> dict[str, Path]:
    """ZEYIN_HOME/seats の席が使う実体（host.binary）。"""
    out = {}
    for f in sorted((home() / "seats").glob("*.yaml")):
        try:
            seat = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            continue
        b = (seat.get("host") or {}).get("binary") if isinstance(seat, dict) else None
        if b:
            out[str(seat.get("id") or f.stem)] = Path(os.path.expanduser(str(b)))
    return out


def capture(keep: bool = False, execute: bool = False) -> dict:
    """いまの機械を写し取り、目録に無い道具を ZEYIN_HOME/environment.yaml の行にする。

    npm と uv で入れた物は、包みの名前と版を記録から読む（動かさない）。それ以外の実行ファイルは present として
    ハッシュで固定し、版は ELF にだけ --version を短く聞く（台本は動かさない）。keep を付けると、ELF を保管庫へ写して
    local にする（配布元が無くても、退避から作り直せる）。目録の道具が起動子の場所に無く、PATH の別の場所にあれば、
    その場所を at に書いた present の行で上書きする（イメージが用意する物）。設定・認証・環境変数には触れない。
    """
    data = manifest()
    known = {b["name"] for t in data["tools"] for b in t["bin"]}
    skip = known | _launcher_names()
    groups: dict[str, dict] = {}
    broken = []
    seats = _seat_bins()
    for sid, path in seats.items():  # 起動子の場所の外にある席の実体（pnpm の shim など）
        if path.parent == bin_dir() or path.name in known or not path.is_file() or not os.access(path, os.X_OK):
            continue
        real = Path(os.path.realpath(path))
        kind = _kind(real)
        g = groups.setdefault(kind["key"], {**kind, "names": [], "real": real, "at": []})
        if path.name not in g["names"]:
            g["names"].append(path.name)
            g["at"].append(_tilde(path))
    for path in sorted(bin_dir().iterdir()) if bin_dir().is_dir() else ():
        if path.is_symlink() and not path.exists():
            broken.append({"name": path.name, "to": _tilde(os.readlink(path)), "why": "行き先が無い（入れた物が消えている）"})
            continue
        if path.name in skip or path.name.startswith(".") or path.is_dir() or not os.access(path, os.X_OK) or not re.fullmatch(r"[A-Za-z0-9._-]+", path.name):
            continue
        real = Path(os.path.realpath(path))
        if not real.is_file():
            continue
        kind = _kind(real)
        g = groups.setdefault(kind["key"], {**kind, "names": [], "real": real, "at": []})
        if path.name not in g["names"]:
            g["names"].append(path.name)
    rows, kept = [], []
    for key, g in sorted(groups.items()):
        method = g["method"]
        if method in ("npm", "uv"):
            ident = g["npm"].split("/")[-1] if method == "npm" else g["pypi"]
            row = {"id": ident, "role": "写し取った道具", "version": g["version"], "method": method,
                   **({"npm": g["npm"]} if method == "npm" else {"pypi": g["pypi"]}), **({"scripts": True} if g.get("scripts") else {}),
                   "bin": [{"name": n, **({"path": f"node_modules/.bin/{n}"} if method == "npm" else {})} for n in g["names"]], "check": "meta"}
        else:
            real, names = g["real"], g["names"]
            ident = real.name if real.name in names else names[0]
            digest = sha256(real)
            version = _version([bin_dir() / ident, "--version"], timeout=10) if g["elf"] else None
            row = {"id": ident, "role": "写し取った道具", "version": version, "method": "present", "bin": [{"name": n, "sha256": digest} for n in names]}
            if keep and g["elf"] and real.stat().st_size <= LIMIT:
                row["method"] = "local"
                kept.append((real, digest))
            if not g["elf"]:
                row["note"] = f"台本。実体 {_tilde(real)} の環境ごとは固定しない"
        if g["at"]:
            row["at"] = g["at"]
            row["note"] = (row.get("note", "") + " 席の実体（起動子の場所の外）").strip()
        row["id"] = re.sub(r"[^a-z0-9_-]", "-", row["id"].lower()).strip("-") or "tool"
        if row["version"] is not None and not re.fullmatch(r"[0-9][0-9A-Za-z.+-]*", str(row["version"])):
            row["version"] = None
        rows.append(row)
    # 目録の道具が起動子の場所に無い。席の実体にあれば、入れ方はそのままで場所（at）だけを足す
    by_name = {p.name: p for p in seats.values() if p.is_file()}
    for t in data["tools"]:
        if t.get("at") or all((bin_dir() / b["name"]).exists() for b in t["bin"]):
            continue
        if all(b["name"] in by_name for b in t["bin"]):
            rows.append({**t, "at": [_tilde(by_name[b["name"]]) for b in t["bin"]], "note": "席の実体（ZEYIN_HOME/seats）を使う"})
            continue
        # 次に、PATH の別の場所にある物（イメージが用意する物など）
        where = [shutil.which(b["name"], path=os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if Path(p).expanduser() != bin_dir())) for b in t["bin"]]
        if not all(where):
            continue
        version = _version([where[0], *(t.get("check") if isinstance(t.get("check"), list) else ["--version"])], timeout=30)
        rows.append({"id": t["id"], "role": t.get("role"), "version": version, "method": "present", "at": [_tilde(w) for w in where],
                     "bin": [{"name": b["name"], "sha256": sha256(os.path.realpath(w))} for b, w in zip(t["bin"], where)],
                     **({"login": t["login"]} if t.get("login") else {}), "note": f"目録は {t['method']} {t['version']}。この機械では {_tilde(Path(where[0]).parent)} の物を使う"})
    seen: dict[str, int] = {}
    for row in rows:  # id の重なりは番号を付けて分ける
        n = seen.get(row["id"], 0)
        seen[row["id"]] = n + 1
        if n:
            row["id"] = f"{row['id']}-{n + 1}"
    out = {"captured": rows, "broken": broken, "file": str(home() / "environment.yaml"), "written": False, "kept": len(kept)}
    if not execute:
        return out | {"note": "予行。--execute で ZEYIN_HOME/environment.yaml に足す（同じ id の行は書き換えない）"}
    path = home() / "environment.yaml"
    before = path.read_text(encoding="utf-8") if path.exists() else None
    mine = (yaml.safe_load(before) if before else None) or {}
    have = {t["id"] for t in mine.get("tools") or []}
    added = [r for r in rows if r["id"] not in have]
    for real, digest in kept:
        dest = store() / digest
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            temp = dest.with_name(f".{digest}.{uuid.uuid4().hex[:6]}")
            shutil.copy2(real, temp)
            if sha256(temp) != digest:
                temp.unlink()
                raise EnvError(f"保管庫へ写す途中で中身が変わった: {_tilde(real)}")
            temp.chmod(0o500)
            os.replace(temp, dest)
    mine = {"schema": "zeyin/env@1", **{k: v for k, v in mine.items() if k != "schema"}, "tools": (mine.get("tools") or []) + added}
    head = "# この機械だけの作業環境の目録（zeyin env capture が書いた。手で直してよい）。配布物の目録の同じ id を上書きする。\n"
    if before is not None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        journal(stamp).mkdir(parents=True, mode=0o700)
        (journal(stamp) / "environment.yaml.before").write_text(before, encoding="utf-8")
    temp = path.with_name(f".environment.yaml.{uuid.uuid4().hex[:6]}")
    temp.write_text(head + yaml.safe_dump(mine, allow_unicode=True, sort_keys=False, width=200), encoding="utf-8")
    os.replace(temp, path)
    try:
        manifest()
    except EnvError:
        if before is None:
            path.unlink()
        else:
            path.write_text(before, encoding="utf-8")
        raise
    return out | {"written": True, "added": [r["id"] for r in added], "kept_ids": [r["id"] for r in rows if r["method"] == "local"]}
