"""Optional offline Japanese cross-encoder. No downloads or repository code."""

from pathlib import Path
import math


def validate(path):
    if path is None:
        return
    root = Path(path)
    if not all(
        (root / name).is_file()
        for name in ("config.json", "tokenizer.json", "model.safetensors")
    ):
        raise ValueError(
            "Expected a local Japanese reranker directory with config, tokenizer and safetensors"
        )


def rerank(query, urls, merged, path):
    validate(path)
    if len(urls) < 2:
        return urls
    try:
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
    except ImportError:
        raise ValueError(
            "Install the rerank extra for local Japanese ranking"
        ) from None
    try:
        options = dict(local_files_only=True, trust_remote_code=False)
        tok = AutoTokenizer.from_pretrained(str(path), **options)
        model = AutoModelForSequenceClassification.from_pretrained(
            str(path), use_safetensors=True, **options
        ).eval()
        top = urls[:24]
        scores = []
        with torch.inference_mode():
            for i in range(0, len(top), 4):
                pairs = [
                    (query[:512], merged[u]["title"] + " " + merged[u]["excerpt"])
                    for u in top[i : i + 4]
                ]
                batch = tok(
                    pairs,
                    padding=True,
                    truncation=True,
                    max_length=512,
                    return_tensors="pt",
                )
                logits = model(**batch).logits
                if tuple(logits.shape) != (len(pairs), 1):
                    raise ValueError()
                scores.extend(logits[:, 0].tolist())
        if not all(map(math.isfinite, scores)):
            raise ValueError()
    except Exception:
        raise ValueError(
            "Local reranker failed; verify model files, dependency versions and single-score output"
        ) from None
    # Blend ordinal ranks, without mixing incomparable raw score scales.
    ranks = sorted(range(len(top)), key=scores.__getitem__, reverse=True)
    return blend(top, ranks) + urls[len(top) :]


def blend(top, ranks):
    semantic = {item: rank for rank, item in enumerate(ranks)}
    order = sorted(range(len(top)), key=lambda i: (i + 2 * semantic[i], semantic[i]))
    return [top[i] for i in order]
