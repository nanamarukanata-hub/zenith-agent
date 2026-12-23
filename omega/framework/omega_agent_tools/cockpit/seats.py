"""席の定義・旗の照合・搭乗証。core に席の名前は書かない。違いはすべて seats/*.yaml にある。"""
from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import yaml

from ..engine import contracts
from ..engine.paths import home, limits, suit_root

BASE_ENV = ("PATH", "LANG", "LC_ALL", "TZ", "TERM", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "http_proxy",
            "https_proxy", "no_proxy", "all_proxy", "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS")


class SeatError(ValueError):
    def __init__(self, name, why):
        super().__init__(why)
        self.name, self.why = name, why


def folders() -> list[Path]:
    """利用者が足した席（ZEYIN_HOME/seats）が、同じ名前なら優先する。"""
    return [suit_root() / "seats", home() / "seats"]


def all_seats() -> dict[str, dict]:
    found = {}
    for folder in folders():
        for path in sorted(folder.glob("*.yaml")):
            seat = yaml.safe_load(path.read_text(encoding="utf-8"))
            problems = contracts.check("seat", seat)
            if problems:
                raise SeatError("CARD_INVALID", f"席定義 {path.name} が契約に合わない: {problems[:3]}")
            found[seat["id"]] = seat
    return found


def get(name: str) -> dict:
    seat = all_seats().get(name)
    if not seat:
        raise SeatError("CARD_INVALID", f"登録されていない席: {name}")
    return seat


def binary(seat) -> str:
    return os.path.expanduser(seat["host"]["binary"] or "")


@functools.lru_cache(maxsize=None)
def _file_hash(path: str, stamp) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def binary_sha256(seat) -> str | None:
    path = os.path.realpath(binary(seat)) if seat["host"]["binary"] else ""
    if not os.path.isfile(path):
        return None
    info = os.stat(path)
    return _file_hash(path, (info.st_ino, info.st_ctime_ns, info.st_mtime_ns, info.st_size))


def persona_sha256(seat) -> str:
    target = seat["persona"]["target"]
    path = Path(os.path.expanduser(target)) if target else None
    return hashlib.sha256(path.read_bytes() if path and path.is_file() else b"").hexdigest()


def seat_env(seat) -> dict:
    """許可したものだけを渡す。席のログインは HOME の中にあるので、HOME は席の設定に従う。"""
    env = {k: os.environ[k] for k in BASE_ENV if k in os.environ}
    env["HOME"] = os.path.expanduser(seat["launch"].get("home") or "~")
    env.setdefault("PATH", "/usr/bin:/bin")
    for name in seat["launch"].get("env") or []:
        if name in os.environ:
            env[name] = os.environ[name]
    return env


def _run(argv, seat, timeout=60) -> str:
    done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, env=seat_env(seat), cwd="/")
    return (done.stdout + b"\n" + done.stderr).decode("utf-8", "replace")


@functools.lru_cache(maxsize=None)
def _help(path: str, args: tuple, name: str) -> str:
    return _run([path, *args], get(name))


def version_of(seat) -> str | None:
    if not os.access(binary(seat), os.X_OK):
        return None
    found = re.search(r"\d+\.\d+\.\d+[\w.-]*", _run([binary(seat), "--version"], seat))
    return found.group(0) if found else None


def flags_used(argv) -> list[str]:
    return sorted({a.split("=")[0] for a in argv if a.startswith("-") and len(a) > 1 and not a[1:2].isdigit()})


def check_flags(seat, argv, text: str | None = None) -> None:
    """使う旗を、その版のヘルプと照合する。ヘルプに無い旗は、確認済みの一覧にあるものだけ通す。"""
    text = text if text is not None else _help(binary(seat), tuple(seat["launch"].get("help_args") or ["--help"]), seat["id"])
    known = set(seat["launch"].get("verified_flags") or [])
    for flag in flags_used(argv):
        if flag not in known and not re.search(r"(?<![\w-])" + re.escape(flag) + r"(?![\w-])", text):
            raise SeatError("FLAG_INVALID", f"{seat['id']} {seat['host']['version']} のヘルプに無い旗: {flag}")


def launch_argv(seat, *, write: bool, workdir: Path, model: str | None = None) -> list[str]:
    """6つを固定する。1つでも空なら CARD_INVALID（起動しない）。"""
    model = model or seat["pilot"]["model"]
    template = seat["launch"].get("argv_write") if write else seat["launch"]["argv"]
    if not binary(seat).startswith("/"):
        raise SeatError("CARD_INVALID", f"{seat['id']}: 実行ファイルの絶対パスが無い")
    if not model:
        raise SeatError("CARD_INVALID", f"{seat['id']}: モデルが決まっていない")
    if not template:
        raise SeatError("CARD_INVALID", f"{seat['id']}: {'書く' if write else '読む'}ときの引数が決まっていない")
    if "patch" not in (seat.get("capabilities") or []) and write:
        raise SeatError("CARD_INVALID", f"{seat['id']}: 書く能力を確かめていない")
    return [binary(seat), *(a.replace("{workdir}", str(workdir)).replace("{model}", model) for a in template)]


# --- 返答の取り出し ---------------------------------------------------------
def _lines(text):
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                yield json.loads(line)
            except ValueError:
                continue


def _dig(value, path):
    for key in path.split("."):
        value = value.get(key) if isinstance(value, dict) else None
    return value


def reply(seat, text: str) -> dict:
    """席の出力から、返答・答えたモデル・使用量を取り出す。取り出し方も席定義に書く。"""
    how = seat["launch"].get("reply") or {"format": "text"}
    if how["format"] == "text":
        return {"text": text.strip(), "model": None, "usage": None}
    if how["format"] == "json":
        start = text.find("{")
        try:
            events = [json.loads(text[start:])] if start >= 0 else []
        except ValueError:
            events = list(_lines(text))
    else:
        events = list(_lines(text))
    if not events:
        raise SeatError("CONTRACT_VIOLATION", "返答が JSON として読めない")
    out = {"text": "", "model": None, "usage": {}}
    for event in events:
        if how.get("error") and _dig(event, how["error"]) is True:
            raise SeatError("PROVIDER_ERROR", "席が失敗を返した")
        when = how.get("when")
        if not when or all(_dig(event, k) == v for k, v in when.items()):
            piece = _dig(event, how["text"])
            if isinstance(piece, str) and piece:
                out["text"] = out["text"] + piece if how.get("join") else piece
        found = _dig(event, how["model"]) if how.get("model") else None
        if isinstance(found, dict) and found:
            found = max(found, key=lambda k: (found[k] or {}).get("outputTokens", 0) if isinstance(found[k], dict) else 0)
        if isinstance(found, str):
            out["model"] = found
        for name in ("input_tokens", "output_tokens"):
            n = _dig(event, how.get(name, "")) if how.get(name) else None
            if isinstance(n, int):
                out["usage"][name] = out["usage"].get(name, 0) + n if how.get("join") else n
    if not out["text"].strip():
        raise SeatError("CONTRACT_VIOLATION", "返答の本文が空")
    out["text"] = out["text"].strip()
    return out


# --- 搭乗証 -----------------------------------------------------------------
def card_path(name) -> Path:
    folder = home() / "state" / "cards"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder / f"{name}.json"


def fingerprint(seat) -> dict:
    return {"host_version": seat["host"]["version"], "binary_sha256": binary_sha256(seat), "model": seat["pilot"]["model"],
            "persona_sha256": persona_sha256(seat), "isolation": "clone+cgroup"}


def _digest(data):
    # 0.28 の発行記録と同じ表記。
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _issued(name, held, seat):
    """最新の発行または失効記録に照合。予行で台帳を新規作成しない。"""
    path = home() / "ledger.db"
    if not path.is_file():
        return False
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        rows = db.execute("SELECT body FROM events WHERE type IN ('card.issued','card.revoked') ORDER BY seq DESC")
        for row in rows:
            event = json.loads(row[0])
            if event["object"]["ref"] == name:
                if event["type"] != "card.issued" or event["object"]["sha256"] != _digest(held):
                    return False
                binding = db.execute("SELECT value FROM meta WHERE key=?", ("seat:" + name,)).fetchone()
                return not binding or binding[0] == _digest(seat)
        return False
    finally:
        db.close()


def issue(ledger, seat, tests: list[dict], capabilities: list[str], provisional: bool) -> dict:
    level = "L3" if "plan" in capabilities and "patch" in capabilities else "L2" if "patch" in capabilities else "L1" if "read" in capabilities else "L0"
    at = datetime.now().astimezone()
    card = {"schema": "zeyin/card@1", "seat": seat["id"], **fingerprint(seat), "level": level, "provisional": provisional,
            "issued_at": at.isoformat(timespec="seconds"), "capabilities": sorted(capabilities),
            "expires_at": (at + timedelta(days=limits()["card_valid_days"])).isoformat(timespec="seconds"), "tests": tests}
    problems = contracts.check("card", card)
    if problems:
        raise SeatError("CARD_INVALID", f"搭乗証を出せない: {problems[:3]}")
    path = card_path(seat["id"])
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as f:
        tmp = Path(f.name)
        json.dump(card, f, ensure_ascii=False, indent=1)
    try:
        with ledger.tx():
            ledger.event("card.issued", ref=("card", seat["id"], _digest(card)), outcome="provisional" if provisional else "valid")
            ledger.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", ("seat:" + seat["id"], _digest(seat)))
            tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return card


def withdraw(ledger, name: str) -> dict | None:
    """搭乗証を取り下げる。最新の実席の試験で落ちた席に、前の搭乗証を使わせない。消さずに名前を変えて残し、台帳に書く。"""
    path = card_path(name)
    if not path.is_file():
        return None
    with ledger.tx():
        held = json.loads(path.read_text(encoding="utf-8"))
        ledger.event("card.revoked", ref=("card", name, _digest(held)), outcome="revoked")
        path.rename(path.with_name(f"{name}.json.revoked-{datetime.now().astimezone():%Y%m%dT%H%M%S%f}"))
    return held


def card(seat) -> tuple[str, dict | None, str]:
    """(valid・provisional・none, 搭乗証, 理由)。版・実行ファイル・モデル・人格のどれかが変わっていれば無効。"""
    path = card_path(seat["id"])
    if not path.is_file():
        return "none", None, "搭乗証が無い"
    try:
        held = json.loads(path.read_text(encoding="utf-8"))
        if contracts.check("card", held) or held["seat"] != seat["id"]:
            return "none", None, "搭乗証の形式か席名が違う"
        expiry = datetime.fromisoformat(held["expires_at"])
        if expiry.tzinfo is None:
            return "none", None, "搭乗証の期限に時差が無い"
    except (OSError, ValueError, TypeError):
        return "none", None, "搭乗証を読めない"
    names = {"host_version": "席の版", "binary_sha256": "実行ファイル", "model": "モデル", "persona_sha256": "人格", "isolation": "隔離のやり方"}
    current = fingerprint(seat)
    for key, label in names.items():
        if held.get(key) != current[key]:
            return "none", held, f"{label}が、搭乗証を出した時から変わった"
    try:
        if not _issued(seat["id"], held, seat):
            return "none", None, "最新の発行記録・席定義と一致しないか、失効済み"
    except (sqlite3.Error, KeyError, ValueError, TypeError):
        return "none", None, "発行記録を確認できない"
    if datetime.now().astimezone() >= expiry:
        return "none", held, "搭乗証の期限が切れた"
    expires = seat["auth"]["expires"]
    if expires and datetime.now().astimezone().date().isoformat() > expires:
        return "none", held, f"席の認証が切れた（{expires}）"
    return ("provisional" if held["provisional"] else "valid"), held, "有効"


def expiring(seat, days=30) -> str | None:
    expires = seat["auth"]["expires"]
    if expires and (datetime.fromisoformat(expires).date() - datetime.now().date()).days <= days:
        return expires
    return None
