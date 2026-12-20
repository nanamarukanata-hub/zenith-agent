"""Promptfoo Python provider, synthetic data only."""

import sys, os, sqlite3, json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
from omega_agent_tools.retrieval import local, e5


def call_api(prompt, options, context):
    folder = os.environ.get("ZENITH_EVAL_E5")
    encoder = e5.Encoder(folder) if folder else None
    db = sqlite3.connect(":memory:")
    try:
        if encoder:
            e5.enable(db)
        local.index(
            db,
            "fixture",
            json.loads((ROOT / "passages.json").read_text(encoding="utf-8")),
            encoder,
        )
        rows = local.search(
            db,
            "fixture",
            prompt,
            int(context["vars"]["episode"]),
            ["canon", "save", "reference"],
            3,
            encoder,
        )
        return {"output": ",".join(r["ref"] for r in rows)}
    finally:
        db.close()
