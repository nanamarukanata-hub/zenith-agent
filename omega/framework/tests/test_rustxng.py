import contextlib, io, json, os, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit, quote
from omega_agent_tools import rustxng as rx, research, orchestrator
from omega_agent_tools.harness.z7 import load, build


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        p = urlsplit(self.path)
        d = {k: v[0] for k, v in parse_qs(p.query).items()}
        self.server.calls.append((p.path, d, self.headers.get("Authorization")))
        q = d["q"]
        if q == "redirect":
            self.send_response(302)
            self.send_header("Location", "/other")
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        shared = dict(
            title="Source",
            url="https://docs.org/one?utm_source=" + quote(q) + "#ref",
            engines=["a"],
            content="抜粋",
        )
        if d["include_raw_content"] == "1":
            shared.update(
                raw_content="先頭" * 600 + "音楽の一次資料", raw_content_status="ok"
            )
        rows = [
            dict(url="https://other.org/" + str(len(q)), content=q),
            shared,
            shared,
            dict(url="https://127.0.0.1/test", content="invalid"),
            dict(url="https://mirror.org", content="抜粋"),
        ]
        if q == "down":
            rows = []
        self.wfile.write(
            json.dumps(
                dict(
                    results=rows,
                    unresponsive_engines=[["x", "Timeout"]] if not rows else [],
                )
            ).encode()
        )


class RustTests(unittest.TestCase):
    def setUp(self):
        s = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.calls = s.calls = []
        threading.Thread(target=s.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        env = patch.dict(
            os.environ,
            ZENITH_RUSTXNG_URL=f"http://127.0.0.1:{s.server_port}",
            TAVILY_API_KEY="sentinel",
        )
        env.start()
        self.addCleanup(env.stop)

    def cli(self, *args, code=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(orchestrator.main(list(args)), code)
        return json.loads(out.getvalue()) if out.getvalue() else None

    def test_fusion(self):
        hits, log = rx.collect(["音楽", "音楽", "音楽 制作"])
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(hits[0]["url"], "https://docs.org/one")
        self.assertEqual(len(hits), 3)
        self.assertEqual(hits[0]["tracks"], ["音楽", "音楽 制作"])
        self.assertEqual(log[1]["sources"][0], "W1")
        for path, d, auth in self.calls:
            self.assertIsNone(auth)
            self.assertEqual(
                (path, d["language"], d["format"]), ("/search", "ja", "json")
            )

    def test_standalone(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            research.providers, "query", side_effect=AssertionError
        ):
            p = Path(tmp) / "task.json"
            self.assertFalse(self.cli("/search", "音楽")["executed"])
            self.assertFalse(self.calls)
            args = ["search", "音楽", "--execute", "--z7-out", str(p), "--extract"]
            self.cli(*args)
            s, m = build(load(p), count=len)
            self.assertIn("音楽の一次資料", s)
            self.cli(*args, code=2)
            self.assertEqual(len(self.calls), 1)

    def test_deep(self):
        with patch.object(research, "_post", side_effect=AssertionError), patch.object(
            research.providers,
            "query",
            side_effect=[
                dict(output='["音楽","音楽 制作","制作"]'),
                dict(output="回答 [W1]"),
                dict(output="確認"),
            ],
        ):
            result = self.cli(
                "/deepresearch",
                "音楽",
                "--backend",
                "rustxng",
                "--execute",
                "--share-sources",
            )
        self.assertEqual(result["backend"], "rustxng")
        self.assertEqual(result["citation_audit"]["unknown_ids"], [])
        self.assertEqual(len(self.calls), 3)

    def test_consent(self):
        self.cli("research", "x", "--backend", "rustxng", "--execute", code=2)
        self.cli(
            "search",
            "x",
            "--search-mode",
            "local_only",
            "--extract",
            "--execute",
            code=2,
        )
        with patch.dict(os.environ, ZENITH_RUSTXNG_URL="https://example.org"):
            self.cli("search", "x", "--execute", code=2)
        self.assertFalse(self.calls)

    def test_failure(self):
        for q in ["down", "redirect"]:
            with self.assertRaises(ValueError):
                rx.collect([q])
        self.assertEqual(len(self.calls), 2)

    def test_domain(self):
        items = [
            dict(
                url=f"https://a.org/{n}",
                excerpt=str(n),
                status="search-snippet",
                engines=[],
            )
            for n in range(6)
        ]
        with patch.object(rx, "request", return_value=(items, 0)):
            self.assertEqual(len(rx.collect(["x"])[0]), 2)

    def test_semantic_rank_tiebreak(self):
        from omega_agent_tools.rerank_ja import blend

        self.assertEqual(blend(["A", "B", "C"], [2, 0, 1]), ["C", "A", "B"])

    def test_strict_engines(self):
        self.cli("search", "test", "--engines", "github,crates.io", "--execute")
        self.assertEqual(self.calls[0][1]["strict_engines"], "1")
        self.cli("search", "q", "--engines", "github&foo", "--execute", code=2)
        self.assertEqual(len(self.calls), 1)
