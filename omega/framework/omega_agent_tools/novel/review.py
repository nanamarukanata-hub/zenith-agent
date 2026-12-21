"""Literal contracts are checks. Style signals are observations for a human reader."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets
import statistics

from .scene import norm, require, prepare

PAIR = {"「": "」", "『": "』", "“": "”", "«": "»", '"': '"'}
RUBRIC = [
    "この時点の原作で裏付けられない主張、採用IFとの衝突はどこか。",
    "名前を伏せても相手との距離や選択の理由で話者を判別できるか。",
    "誰の行動を取り除くと結果が変わるか。消費や位置関係に飛躍はないか。",
    "視点の移動、重複説明、同じ文末が読みにくさを生む箇所はどこか。",
    "指定終点を越えた記述、未決事項の断定、次話へ残る矛盾はないか。",
]


def quotes(text):
    stack, spans, errors = [], [], []
    start = 0
    for index, char in enumerate(text):
        if stack and stack[-1] == char:
            stack.pop()
            if not stack:
                spans.append((start, index))
        elif char in PAIR:
            if not stack:
                start = index
            stack.append(PAIR[char])
        elif char in PAIR.values():
            errors.append(index)
    if stack:
        errors.append(start)
    return spans, errors


def inspect(doc, text, speakers=None, binding=None):
    _, report, barred = prepare(doc, binding)
    require(isinstance(text, str) and text.strip(), "empty manuscript")
    errors, flags = [], []
    clean = norm(text)
    size = len(text.strip())
    if not doc["length"][0] <= size <= doc["length"][1]:
        errors.append("length")
    if any(norm(term) in clean for term in barred):
        errors.append("sealed_literal")
    pos = 0
    for b in doc["beats"]:
        if "marker" in b:
            token = norm(b["marker"])
            idx = clean.find(token, pos)
            if idx < 0:
                errors.append("marker:" + b["id"])
            else:
                pos = idx + len(token)
    spans, unbalanced = quotes(text)
    if unbalanced:
        flags.append("quotation_boundaries")
    if speakers is not None:
        require(isinstance(speakers, list) and len(speakers) == len(spans)
                and not unbalanced, "quote count mismatch")
        for i, (who, (a, b)) in enumerate(zip(speakers, spans), 1):
            require(who in doc["cast"], "unknown speaker")
            quote = norm(text[a+1:b])
            if any(norm(x) in quote for x in doc["cast"][who].get("avoid", [])):
                flags.append(f"voice:{i}")
            restricted = {v["id"] for v in report["selected"].values() if who not in v["known"]}
            if any(norm(t) in quote for f in doc["facts"] if f["id"] in restricted
                   for t in f.get("seal", [])):
                flags.append(f"speaker_knowledge:{i}")
    elif spans:
        flags.append("speakers_unchecked")
    narration, left = [], 0
    for a, b in spans:
        narration.append(text[left:a])
        left = b + 1
    narration.append(text[left:])
    prose = "\n".join(narration)
    sentences = [s.strip() for s in re.split(r"[。！？!?\n]+|(?<=\.)\s+", prose) if s.strip()]
    repeats = sum(n - 1 for n in Counter(norm(s) for s in sentences if len(s) >= 8).values() if n > 1)
    endings = [s[-1] for s in sentences]
    if any(a == b == c and a in "たるだすい" for a, b, c in zip(endings, endings[1:], endings[2:])):
        flags.append("repeated_endings")
    if repeats:
        flags.append("repeated_sentence")
    if any(all(len(s) < 15 for s in sentences[i:i+4]) for i in range(len(sentences)-3)):
        flags.append("short_run")
    if any(prose.count(x) >= 3 for x in ("その瞬間", "ほんの少し", "ただ、それだけだった")):
        flags.append("stock_phrases")
    if len(spans) >= 4 and not sentences:
        flags.append("dialogue_only")
    return dict(scene_sha256=report["scene_sha256"], draft_sha256=sha256(text.encode()).hexdigest(),
                errors=errors, review=flags, rubric=RUBRIC, review_required=True, save_advanced=False,
                metrics=dict(chars=size, quotes=len(spans), repeated_sentences=repeats,
                             dialogue_fraction=round(sum(b-a-1 for a, b in spans)/size, 4),
                             median_sentence=statistics.median(map(len, sentences)) if sentences else 0))


def blind(first, second, out):
    require(first.strip() and second.strip() and first.strip() != second.strip(), "need two distinct drafts")
    directory = Path(out)
    directory.mkdir(mode=0o700)
    review = directory / "review"
    review.mkdir(mode=0o700)
    order = [("first", first), ("second", second)]
    secrets.SystemRandom().shuffle(order)
    mapping = {}
    for name, (source, body) in zip("AB", order):
        # Preserve the input's exact newline bytes on Windows as well as POSIX.
        payload = body.encode("utf-8")
        (review / f"{name}.txt").write_bytes(payload)
        mapping[name] = dict(input=source, sha256=sha256(payload).hexdigest())
    (directory / "key.json").write_text(json.dumps(mapping, indent=2), encoding="utf-8")
    (review / "ballot.md").write_text(
        "# 各軸で A・B・同等・保留 のいずれかを選び、本文位置と理由を記入\n\n" +
        "\n\n".join(f"{i}. {v}\n\n判定　　根拠　　" for i, v in enumerate(RUBRIC, 1)), encoding="utf-8")
    return {"review_dir": str(review), "reviewed": False}
