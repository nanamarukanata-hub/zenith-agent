"""Local RustXNG JSON client and deterministic multi-query fusion."""

import json
import os
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode, urlsplit, urlunsplit, unquote_plus
from . import rerank_ja
from .providers import _NoRedirect
from .research import _public_url

MODES = ("hybrid", "local_only", "local_first", "external_only")


def endpoint():
    raw = os.getenv("ZENITH_RUSTXNG_URL", "http://127.0.0.1:29483").rstrip("/")
    if (
        not re.fullmatch(r"http://(?:127\.0\.0\.1|\[::1\]|localhost):[0-9]{1,5}", raw)
        or not urlsplit(raw).port
    ):
        raise ValueError("Use a loopback RustXNG URL with an explicit port")
    return raw + "/search"


def canonical(url):
    if not _public_url(url) or re.search(r"[\x00-\x20\\]", url):
        return None
    p = urlsplit(url)
    if p.username is not None:
        return None
    parts = [
        x
        for x in p.query.split("&")
        if not re.fullmatch(
            r"utm_.*|fbclid|gclid|msclkid", unquote_plus(x.split("=")[0]).lower()
        )
    ]
    return urlunsplit(("https", p.hostname, p.path or "/", "&".join(parts), ""))


def excerpt(text, query):
    # Keep the most relevant window even when boilerplate precedes the answer.
    text = " ".join(text[:64000].split())
    words = set(re.findall(r"[a-z0-9]{2,}|[ぁ-ヿ一-鿿]+", query.lower()))
    terms = set()
    for word in words:
        if re.search("[ぁ-ヿ一-鿿]", word) and len(word) > 2:
            terms.update(word[i : i + 2] for i in range(len(word) - 1))
        else:
            terms.add(word)
    windows = [text[i : i + 480] for i in range(0, len(text), 360)]

    def score(w):
        value = w.lower()
        return sum(term in value for term in terms)

    return max(windows, key=score, default="")


def request(q, mode, language, extract, engines):
    params = dict(
        q=q,
        format="json",
        mode=mode,
        language=language,
        max_results=5 if extract else 12,
        include_raw_content=int(extract),
    )
    if engines:
        params.update(engines=engines, strict_engines=1)
    req = urllib.request.Request(
        endpoint() + "?" + urlencode(params), headers={"Accept": "application/json"}
    )
    opener = urllib.request.build_opener(_NoRedirect(), urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=25) as r:
            data = r.read(4194305)
        if len(data) > 4194304:
            raise ValueError()
        payload = json.loads(data)
        rows = payload["results"]
        failed = payload.get("unresponsive_engines", [])
        if not isinstance(failed, list):
            failed = []
        if not isinstance(rows, list):
            raise ValueError()
    except (OSError, KeyError, ValueError, TypeError):
        raise ValueError(
            "RustXNG unavailable or invalid response; check local /healthz. No fallback."
        ) from None
    output = {}
    for row in rows[: params["max_results"]]:
        if not isinstance(row, dict):
            continue
        url = canonical(row.get("url"))
        if not url or url in output:
            continue
        raw = (
            row.get("raw_content")
            if extract and row.get("raw_content_status", "ok") == "ok"
            else None
        )
        page = isinstance(raw, str) and bool(raw.strip())
        body = raw if page else row.get("content")
        if not isinstance(body, str) or not body.strip():
            continue
        engines = row.get("engines", [])
        output[url] = dict(
            url=url,
            title=str(row.get("title") or "")[:180],
            excerpt=excerpt(body, q),
            status="page-window" if page else "search-snippet",
            engines=(
                [e[:48] for e in engines[:8] if isinstance(e, str)]
                if isinstance(engines, list)
                else []
            ),
        )
    return list(output.values()), len(failed)


def validate(mode, language, extract, engines=None, reranker=None):
    rerank_ja.validate(reranker)
    if engines and (
        mode == "local_only"
        or not re.fullmatch(
            r"[a-zA-Z0-9_.-]{1,48}(?:,[a-zA-Z0-9_.-]{1,48}){0,9}", engines
        )
    ):
        raise ValueError("Use up to 10 comma-separated engines outside local_only")
    if mode not in MODES or not re.fullmatch(
        r"[a-z]{2,3}(?:-[A-Za-z]{2,4})?", language
    ):
        raise ValueError("Invalid RustXNG mode or language")
    if mode == "local_only" and extract:
        raise ValueError("Disable page extraction in local_only")


def queries_for(tracks, limit):
    if (
        not 1 <= len(tracks) <= 5
        or not 1 <= limit <= 12
        or any(not q.strip() or len(q) > 350 for q in tracks)
    ):
        raise ValueError("Supply 1–5 nonempty queries up to 350 characters, limit 1–12")
    return list(dict.fromkeys(q.strip() for q in tracks))


def collect(
    tracks,
    mode="hybrid",
    language="ja",
    extract=False,
    limit=8,
    *,
    engines=None,
    reranker=None,
    question=None
):
    validate(mode, language, extract, engines, reranker)
    queries = queries_for(tracks, limit)
    with ThreadPoolExecutor(max_workers=3) as pool:
        batches = list(
            pool.map(lambda q: request(q, mode, language, extract, engines), queries)
        )
    scores = {}
    merged = {}
    for q, (rows, _) in zip(queries, batches):
        for rank, row in enumerate(rows, 1):
            url = row["url"]
            scores[url] = scores.get(url, 0) + 1 / (60 + rank)
            hit = merged.setdefault(url, {**row, "tracks": []})
            hit["tracks"].append(q)
            hit["engines"] = sorted(set(hit["engines"] + row["engines"]))[:8]
            if row["status"] == "page-window" and hit["status"] != "page-window":
                hit.update(status=row["status"], excerpt=row["excerpt"])
    chosen = []
    domains = {}
    seen = set()
    ranked = sorted(scores, key=scores.get, reverse=True)
    if reranker:
        ranked = rerank_ja.rerank(question or queries[0], ranked, merged, reranker)
    for url in ranked:
        host = urlsplit(url).hostname.removeprefix("www.")
        hit = merged[url]
        key = hit["excerpt"].casefold()
        if domains.get(host, 0) >= 2 or key in seen:
            continue
        domains[host] = domains.get(host, 0) + 1
        seen.add(key)
        chosen.append(dict(hit, id="W" + str(len(chosen) + 1)))
        if len(chosen) == limit:
            break
    log = [
        dict(
            query=q,
            unresponsive_engines=failed,
            sources=[r["id"] for r in chosen if q in r["tracks"]],
        )
        for q, (_, failed) in zip(queries, batches)
    ]
    if not chosen and any(failed for _, failed in batches):
        raise ValueError(
            "No usable evidence; RustXNG reports unresponsive engines. Check provider connectivity or timeouts."
        )
    return chosen, log


def standalone(args):
    validate(args.search_mode, args.language, args.extract, args.engines, args.reranker)
    queries = queries_for([args.task, *args.track], args.limit)
    report = dict(
        executed=args.execute,
        backend="rustxng",
        endpoint=endpoint(),
        queries=queries,
        mode=args.search_mode,
        language=args.language,
        extract=args.extract,
        limit=args.limit,
        generative_model_calls=0,
        engines=args.engines,
        local_reranking=bool(args.reranker),
    )
    if not args.execute:
        return report
    if args.z7_out and (args.z7_out.exists() or args.z7_out.is_symlink()):
        raise ValueError("Choose a new task file")
    hits, log = collect(
        queries,
        args.search_mode,
        args.language,
        args.extract,
        args.limit,
        engines=args.engines,
        reranker=args.reranker,
    )
    report.update(results=hits, track_log=log)
    if args.z7_out:
        if not hits:
            raise ValueError("No sources; task file not created")
        task = dict(
            goal=args.task,
            plugin="research",
            must=["各主張の根拠IDを示す。抜粋を全文と扱わない。"],
            accept=["確認済みの事実、推定、未確認事項を分ける"],
            sources=[
                dict(
                    id=r["id"],
                    text=json.dumps(
                        {k: r[k] for k in ("title", "url", "status", "excerpt")},
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                    priority=len(hits) - i,
                )
                for i, r in enumerate(hits)
            ],
        )
        with args.z7_out.open("x", encoding="utf-8") as f:
            json.dump(task, f, ensure_ascii=False, indent=2)
        report["task_file"] = str(args.z7_out)
    return report
