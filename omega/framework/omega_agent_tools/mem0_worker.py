"""Local Mem0 2.2.1 worker. One operation per isolated process."""
import argparse
import json
import os
import re
from pathlib import Path


class Ruri:
    def __init__(self, model):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(model / "model_quantized.onnx"), opts,
                                            providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(model / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=256)

    def embed(self, text, memory_action=None):
        import numpy as np

        prefix = "検索クエリ: " if memory_action == "search" else "検索文書: "
        ids = np.array([self.tokenizer.encode(prefix + text).ids], dtype="int64")
        inputs = {"input_ids": ids, "attention_mask": np.ones_like(ids)}
        vector = self.session.run(None, inputs)[0][0].mean(0)
        norm = np.linalg.norm(vector)
        if vector.shape != (256,) or not np.isfinite(norm) or norm <= 0:
            raise ValueError("Expected a finite 256-dimensional Ruri embedding")
        return (vector / norm).tolist()

    def embed_batch(self, texts, memory_action=None):
        return [self.embed(t, memory_action) for t in texts]


def main():
    parser = argparse.ArgumentParser(prog="zenith mem0")
    parser.add_argument("--project", required=True)
    parser.add_argument("action", choices=["add", "search", "list"])
    parser.add_argument("text", nargs="?")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", args.project):
        parser.error("Invalid project slug")
    if args.action != "list" and not (args.text or "").strip():
        parser.error("Missing text")
    os.umask(0o077)
    os.environ["MEM0_TELEMETRY"] = "false"
    model = Path(os.environ["ZENITH_RURI_MODEL"])
    root = Path(os.environ.get("ZENITH_MEM0_HOME", Path.home() / ".zenith" / "mem0"))
    folder = root / args.project
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.environ["MEM0_DIR"] = str(folder)
    from importlib.metadata import version
    if version("mem0ai") != "2.2.1":
        parser.error("Use mem0ai==2.2.1 for this isolated adapter")
    from mem0 import Memory
    from mem0.utils.factory import EmbedderFactory, LlmFactory

    # Isolated process only. No remote provider or generation for explicit facts.
    encoder = Ruri(model)
    EmbedderFactory.create = staticmethod(lambda *a, **kw: encoder)
    LlmFactory.create = staticmethod(lambda *a, **kw: None)
    memory = Memory.from_config({
        "history_db_path": str(folder / "history.sqlite"),
        "vector_store": {"provider": "qdrant", "config": {
            "path": str(folder / "vectors"), "collection_name": "zenith",
            "embedding_model_dims": 256, "on_disk": True}},
    })
    scope = {"user_id": args.project}
    if args.action == "add":
        result = memory.add(args.text, infer=False, **scope)
    elif args.action == "search":
        result = memory.search(args.text, filters=scope, top_k=5)
    else:
        result = memory.get_all(filters=scope)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
