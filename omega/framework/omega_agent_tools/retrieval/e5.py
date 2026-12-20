"""CPU E5 encoder using local ONNX and tokenizer assets only."""

import hashlib
from pathlib import Path


class Encoder:
    def __init__(self, folder):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        root = Path(folder)
        model = root / "model_qint8_avx512_vnni.onnx"
        tokenizer = root / "tokenizer.json"
        digest = hashlib.sha256(b"zenith-mean-384-v1")
        for path in (model, tokenizer):
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
        self.key = digest.hexdigest()
        self.tokenizer = Tokenizer.from_file(str(tokenizer))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        self.session = ort.InferenceSession(
            str(model), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self.np = np

    def encode(self, texts, query=False):
        np = self.np
        out = []
        for offset in range(0, len(texts), 8):
            batch = self.tokenizer.encode_batch(
                [
                    ("query: " if query else "passage: ") + s
                    for s in texts[offset : offset + 8]
                ]
            )
            mask = np.asarray([x.attention_mask for x in batch], dtype=np.int64)
            inputs = {
                "input_ids": np.asarray([x.ids for x in batch], dtype=np.int64),
                "attention_mask": mask,
                "token_type_ids": np.zeros_like(mask),
            }
            hidden = self.session.run(
                None, {i.name: inputs[i.name] for i in self.session.get_inputs()}
            )[0]
            if hidden.shape != (*mask.shape, 384):
                raise ValueError("Expected 384-dimensional multilingual E5")
            vectors = (hidden * mask[:, :, None]).sum(axis=1) / mask.sum(
                axis=1, keepdims=True
            )
            vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
            if not np.isfinite(vectors).all():
                raise ValueError("Nonfinite embedding")
            out.extend(v.astype("float32").tobytes() for v in vectors)
        return out


def enable(db):
    import sqlite_vec

    if not hasattr(db, "enable_load_extension"):
        raise ValueError("SQLite lacks extension support")
    db.enable_load_extension(True)
    try:
        sqlite_vec.load(db)
    finally:
        db.enable_load_extension(False)
