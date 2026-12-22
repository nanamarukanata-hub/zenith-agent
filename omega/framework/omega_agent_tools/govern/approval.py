"""承認の3段。

  1 依頼に含まれる … 予行・模擬席・独立コピーの中の編集。ここでは扱わない（方針がそのまま許す）
  2 はっきりした許可 … 会話での明示の許可。発言の場所（どこで言ったか）を必ず残す
  3 強い確認       … 本人の別の端末にある鍵での署名（ssh-keygen -Y sign）。鍵の登録も本人が行う

段3の鍵が登録されていない間、段3の操作は断る。搭乗者・Bridge・予約からの承認は、どの段でも断る。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from ..engine.paths import home, limits
from . import audit

TIER3 = {"repo.push", "release.promote", "visibility.change", "governance.edit", "stop.release"}
NAMESPACE = "zeyin-approval"


class Refused(PermissionError):
    pass


def tier(action: str) -> int:
    return 3 if action in TIER3 else 2


def signers() -> Path:
    return home() / "state" / "allowed_signers"


def challenge(action, scope, request_sha256, nonce) -> bytes:
    """署名する文。対象・版・宛先・期限の全部を含むので、別の操作には使い回せない。"""
    return audit.canonical({"for": NAMESPACE, "action": action, "scope": scope, "request_sha256": request_sha256, "nonce": nonce}) + b"\n"


def request_strong(action, scope, request_sha256) -> Path:
    """署名待ちの紙を作る。本人はこのファイルを別の端末へ運び、署名を付けて返す。"""
    folder = home() / "state" / "challenges"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    nonce = uuid.uuid4().hex
    path = folder / f"{nonce}.txt"
    path.write_bytes(challenge(action, scope, request_sha256, nonce))
    return path


def _verify_signature(paper: Path, signature: Path) -> None:
    if not signers().is_file():
        raise Refused("強い確認の鍵が登録されていない。段3の操作は実行できない")
    tool = shutil.which("ssh-keygen")
    if not tool:
        raise Refused("ssh-keygen が無いので、署名を確かめられない")
    with open(paper, "rb") as f:
        done = subprocess.run([tool, "-Y", "verify", "-f", str(signers()), "-I", "owner", "-n", NAMESPACE, "-s", str(signature)],
                              stdin=f, capture_output=True, timeout=20)
    if done.returncode:
        raise Refused("署名が、登録された本人の鍵と合わない")


def grant(ledger, action, scope, *, principal, request_sha256=None, proof="", standing=False, hours=24.0,
          paper: Path | None = None, signature: Path | None = None) -> dict:
    if principal != "owner":
        raise Refused(f"承認できるのは本人だけ（いまの発端: {principal}）")
    if standing and action != "provider.share":
        raise Refused("常設にできるのは、外部の席へ資料を送る許可だけ")
    if not standing and not request_sha256:
        raise Refused("1回限りの承認には、対象の版（ハッシュ）が要る")
    if tier(action) == 3:
        if not paper or not signature:
            raise Refused("段3の操作には、別の端末での署名が要る")
        nonce = Path(paper).stem
        if Path(paper).read_bytes() != challenge(action, scope, request_sha256, nonce):
            raise Refused("署名した紙の内容が、いまの対象と違う")
        used = home() / "state" / "used_nonces"
        if used.exists() and nonce in used.read_text().split():
            raise Refused("この署名は使用済み")
        _verify_signature(Path(paper), Path(signature))
        with open(used, "a") as f:
            f.write(nonce + "\n")
        proof = f"ssh-signature:{nonce}"
    elif not proof.strip():
        raise Refused("本人がどこで許可したか（発言の場所）を書く")
    until = timedelta(days=limits()["standing_approval_days"]) if standing else timedelta(hours=hours)
    body = {"schema": "zeyin/approval@1", "id": "AP-" + uuid.uuid4().hex[:10], "action": action, "scope": scope,
            "request_sha256": None if standing else request_sha256, "standing": standing, "uses_left": 1, "granted_by": "owner",
            "granted_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "expires_at": (datetime.now().astimezone() + until).isoformat(timespec="seconds"), "proof": proof}
    ledger.add_approval(body)
    return body
