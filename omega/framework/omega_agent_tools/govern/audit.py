"""監査の鎖。各イベントが直前のハッシュを含む。

鎖だけで見つかるもの  : 書き換え・途中の削除・入れ替え
控えが要るもの       : 末尾の切り落とし・全体の作り直し
控えは台帳とは別の場所に、台帳と別の鍵で署名して置く。同じ VM の中なので、VM ごと奪われた場合には効かない。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime
from pathlib import Path

ZERO = "0" * 64


def canonical(obj) -> bytes:
    """ハッシュの対象にする唯一の表記: キー順・区切りに空白なし・UTF-8・非数なし。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(obj) -> str:
    return hashlib.sha256(canonical(obj)).hexdigest()


def event_hash(event: dict) -> str:
    return digest({k: v for k, v in event.items() if k != "hash"})


def link(body: dict, last: dict | None) -> dict:
    event = {**body, "seq": last["seq"] + 1 if last else 0, "prev": last["hash"] if last else ZERO}
    event["hash"] = event_hash(event)
    return event


def verify(events, checkpoint: dict | None = None) -> list[str]:
    """問題の一覧を返す。空なら合格。checkpoint は署名を確かめ終えた控えを渡す。"""
    prev, problems, hashes = ZERO, [], []
    for n, event in enumerate(events):
        if event.get("seq") != n:
            problems.append(f"{n} 件目: 番号が {event.get('seq')}（抜け・入れ替え）")
        if event.get("prev") != prev:
            problems.append(f"{n} 件目: 直前とつながらない")
        if event_hash(event) != event.get("hash"):
            problems.append(f"{n} 件目: 中身が書き換わっている")
        prev = event.get("hash")
        hashes.append(prev)
    if checkpoint:
        n = checkpoint["count"]
        if len(hashes) < n:
            problems.append(f"控えは {n} 件、現物は {len(hashes)} 件（末尾の切り落とし）")
        elif n and hashes[n - 1] != checkpoint["head"]:
            problems.append("控えの時点のハッシュと一致しない（鎖の作り直し）")
    return problems


class Checkpoints:
    """署名した控え。追記だけのファイルで、最後の1件を照合に使う。"""

    def __init__(self, folder: Path | None = None):
        default = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "zeyin-checkpoints"
        self.folder = Path(folder or os.environ.get("ZEYIN_CHECKPOINTS") or default)

    def _key(self) -> bytes:
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = self.folder / "key"
        if not path.exists():
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(secrets.token_bytes(32))
        return path.read_bytes()

    def _sign(self, body: dict) -> str:
        return hmac.new(self._key(), canonical(body), hashlib.sha256).hexdigest()

    def write(self, ledger_id: str, count: int, head: str) -> dict:
        body = {"ledger": ledger_id, "count": count, "head": head,
                "at": datetime.now().astimezone().isoformat(timespec="seconds")}
        row = {**body, "signature": self._sign(body)}
        with open(self.folder / f"{ledger_id}.jsonl", "ab") as f:
            f.write(canonical(row) + b"\n")
            f.flush()
            os.fsync(f.fileno())
        return row

    def last(self, ledger_id: str) -> tuple[dict | None, list[str]]:
        path = self.folder / f"{ledger_id}.jsonl"
        if not path.exists():
            return None, ["控えが無い（末尾の切り落としと作り直しは確かめられない）"]
        row = json.loads(path.read_bytes().splitlines()[-1])
        body = {k: v for k, v in row.items() if k != "signature"}
        if not hmac.compare_digest(self._sign(body), row.get("signature", "")):
            return None, ["控えの署名が合わない"]
        return row, []
