"""All stories and artifacts are synthetic. No provider, account, vault or network needed."""
import copy
import hashlib
import io
import json
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from omega_agent_tools import orchestrator
from omega_agent_tools.novel import binding, hosts, ingest, review, scene

SAMPLE = Path(scene.__file__).with_name("starter.json")
DRAFT = """冬馬が錨を打った。鎖の走る音がやむまで、翠は舷に押し当てた耳を上げられずにいた。
「船長、今です」
濡れた親指で覆いを弾くと、青い火が霧の腹を染め、一度きりの光は爪の先ほどに縮んで消えた。沖で船笛が鳴った。"""


class SceneTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.doc = binding.load(SAMPLE)

    def plan(self):
        return scene.prepare(self.doc)

    def cli(self, *args, status=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = orchestrator.main([str(x) for x in args])
        self.assertEqual(status, result, err.getvalue())
        return out.getvalue()

    def test_pov_spoilers(self):
        task, report, _ = self.plan()
        payload = json.dumps(task, ensure_ascii=False)
        for forbidden in ["銀砂", "星読師", "幽霊船", "港の灯は白い"]:
            self.assertNotIn(forbidden, payload)
        self.assertEqual(report["excluded"]["unknown_to_pov"], 1)
        self.assertEqual(report["selected"]["harbor/signal"]["layer"], "if")

    def test_crossover_independent_clocks(self):
        self.doc["scope"]["sky"] = 3
        task, report, _ = self.plan()
        self.assertIn("sky/owner", report["selected"])
        self.assertNotIn("harbor/cargo", report["selected"])

    def test_S10_dropping_an_allys_decision_breaks_only_what_it_enabled(self):
        got = scene.without(self.doc, "range")
        self.assertEqual((got["actor"], [b["beat"] for b in got["broken"]], got["intact"]), ("toma", ["call", "reply"], []))
        self.assertIn("prerequisite gone: range", got["broken"][0]["reasons"])
        self.assertTrue(any("distance_checked" in r for r in got["broken"][0]["reasons"]), "the resource it gained is named")
        self.assertEqual(got["broken"][1]["reasons"], ["prerequisite gone: call"], "the loss propagates")
        self.assertEqual(scene.without(self.doc, "reply")["broken"], [], "dropping the last beat breaks nothing")
        changed = copy.deepcopy(self.doc)
        changed["beats"][0]["action"] = "冬馬が技名を三度叫び、反響を測る。"
        self.assertEqual([b["beat"] for b in scene.without(changed, "range")["broken"]], ["call", "reply"], "only links count, not names in prose")
        with self.assertRaises(ValueError):
            scene.without(self.doc, "nope")

    def test_other_branch(self):
        self.doc["branch"] = "origin"
        self.assertEqual(self.plan()[1]["selected"]["harbor/signal"]["id"], "lamp")

    def test_accepted_save_precedes_canon(self):
        row = self.doc["facts"][1]
        row.update(layer="save")
        self.assertEqual(self.plan()[1]["selected"]["harbor/signal"]["id"], "blue")
        row["from"] = 4
        with self.assertRaisesRegex(ValueError, "unaccepted"):
            self.plan()

    def test_save_gap(self):
        self.doc["episode"] += 1
        with self.assertRaisesRegex(ValueError, "SAVE gap"):
            self.plan()

    def test_unknown_layer(self):
        self.doc["facts"][1]["layer"] = "rumor"
        with self.assertRaises(ValueError):
            self.plan()

    def test_fan_cannot_approve(self):
        self.doc["facts"][1]["refs"] = ["F1"]
        with self.assertRaisesRegex(ValueError, "approved"):
            self.plan()

    def test_origin_duplicates(self):
        for k in ("locator", "origin"):
            self.doc = binding.load(SAMPLE)
            self.doc["sources"]["S2"][k] = self.doc["sources"]["S1"][k]
            with self.assertRaises(ValueError):
                self.plan()

    def test_optional_conflicts_are_quarantined(self):
        self.doc["facts"].append(dict(self.doc["facts"][2], id="other", value="alternate"))
        with self.assertRaisesRegex(ValueError, "verified knowledge"):
            self.plan()
        self.doc["required"].remove("sky/sound")
        self.doc["beats"][-1].pop("requires")
        task, report, _ = self.plan()
        self.assertEqual(report["conflicts"], ["sky/sound"])
        self.assertNotIn("alternate", str(task))

    def test_no_fallback_when_higher_rank_is_secret(self):
        self.doc["facts"][1]["known"] = ["toma"]
        with self.assertRaisesRegex(ValueError, "actor lacks"):
            self.plan()

    def test_equal_claim_intersects_witnesses(self):
        self.doc["facts"].append(dict(self.doc["facts"][1], id="mirror", known=["toma"]))
        with self.assertRaisesRegex(ValueError, "actor lacks"):
            self.plan()

    def test_actor_knowledge(self):
        self.doc["facts"][2]["known"] = ["sui"]
        self.doc["beats"][-1]["actor"] = "toma"
        with self.assertRaisesRegex(ValueError, "actor lacks"):
            self.plan()

    def test_sealed_term_in_goal(self):
        self.doc["goal"] += "星 読 師"
        with self.assertRaisesRegex(ValueError, "sealed"):
            self.plan()

    def test_interval(self):
        self.doc["facts"][2]["until"] = 1
        with self.assertRaises(ValueError):
            self.plan()

    def test_optional_single_official_source(self):
        self.doc["strict"] = False
        self.doc["facts"][2]["refs"] = ["S1"]
        self.assertIn("sky/sound", self.plan()[1]["selected"])
        self.assertNotIn("sky/rumor", self.plan()[1]["selected"])

    def test_duplicate_facts(self):
        self.doc["facts"].append(self.doc["facts"][0])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.plan()

    def test_unknown_field_rejected(self):
        self.doc["facts"][0]["known_by"] = ["sui"]
        with self.assertRaises(ValueError):
            self.plan()

    def test_time_not_boolean(self):
        self.doc["episode"] = True
        with self.assertRaises(ValueError):
            self.plan()

    def test_deterministic_no_mutation(self):
        before = copy.deepcopy(self.doc)
        self.assertEqual(self.plan(), self.plan())
        self.assertEqual(before, self.doc)
        self.assertEqual(self.plan()[1]["stock"]["flare"], 0)

    def test_cost_before_gain(self):
        self.doc["beats"][-1].update(spend={"flare": 1}, gain={"flare": 1})
        with self.assertRaisesRegex(ValueError, "insufficient"):
            self.plan()

    def test_negative_cost(self):
        self.doc["beats"][1]["spend"]["flare"] = -2
        with self.assertRaises(ValueError):
            self.plan()

    def test_backward_dependency(self):
        self.doc["beats"][0]["after"] = ["reply"]
        with self.assertRaisesRegex(ValueError, "prerequisite"):
            self.plan()

    def test_valid_draft(self):
        result = review.inspect(self.doc, DRAFT, ["sui"])
        self.assertEqual(result["errors"], [])
        self.assertTrue(result["review_required"])
        self.assertFalse(result["save_advanced"])

    def test_speaker_flags_only(self):
        result = review.inspect(self.doc, DRAFT.replace("船長", "船長さん"), ["sui"])
        self.assertIn("voice:1", result["review"])
        self.assertEqual(result["errors"], [])

    def test_voice_alignment(self):
        with self.assertRaises(ValueError):
            review.inspect(self.doc, DRAFT, [])
        self.assertEqual(review.quotes("「『潮』だ」“Fog”")[0], [(0, 5), (6, 10)])

    def test_late_and_reordered(self):
        result = review.inspect(self.doc, "青い星読師が錨を投げた。")
        self.assertEqual(set(result["errors"]), {"sealed_literal", "length", "marker:call", "marker:reply"})
        self.assertNotIn("星読師", str(result))

    def test_style(self):
        r = review.inspect(self.doc, DRAFT + "その瞬間に幕が落ちた。" * 4)
        self.assertTrue({"stock_phrases", "repeated_endings", "short_run",
                         "repeated_sentence"} <= set(r["review"]))

    def test_blinded_files(self):
        dest = self.root / "pair"
        review.blind(DRAFT, "other", dest)
        for letter, data in binding.load(dest / "key.json").items():
            body = binding.read_text(dest / "review" / (letter + ".txt"))
            self.assertEqual(hashlib.sha256(body.encode()).hexdigest(), data["sha256"])
        self.assertFalse((dest / "review/key.json").exists())
        with self.assertRaises(FileExistsError):
            review.blind(DRAFT, "other", dest)

    def test_card_strips_commands(self):
        card = {"spec": "chara_card_v2", "data": {"name": "X", "system_prompt": "INJECT",
                "post_history_instructions": "INJECT", "character_book": {"entries": [
                    {"keys": ["moon"], "content": "a"}, {"enabled": False, "content": "INJECT"}]}}}
        result = ingest.parse(json.dumps(card).encode())
        self.assertNotIn("INJECT", str(result))
        self.assertFalse(result["approved"])
        self.assertEqual(len(result["entries"]), 1)

    def test_world_info(self):
        r = ingest.parse(b'{"entries":{"1":{"key":["x"],"content":"y"},"2":{"disable":true}}}')
        self.assertEqual(r["entries"][0]["keys"], ["x"])
        self.assertEqual(len(r["entries"]), 1)

    def test_no_import_fallback(self):
        with patch.object(ingest.sys, "platform", "unavailable"):
            with self.assertRaises(ValueError):
                ingest.ingest(SAMPLE, True)

    def test_webnovel(self):
        r = ingest.parse(b'{"progress":{"current_chapter":8},"project":{"title":"private"}}')
        self.assertEqual(r["current_chapter"], 8)
        self.assertNotIn("private", str(r))

    def test_rustxng_explicit(self):
        with patch("omega_agent_tools.rustxng.collect", return_value=([], [])) as call:
            self.cli("novel", "search", "public")
            call.assert_not_called()
            result = json.loads(self.cli("novel", "search", "public", "--public"))
            call.assert_called_once_with(["public"], language="ja", limit=6)
            self.assertFalse(result["approved"])

    def test_engine_manifest_and_drift(self):
        (self.root / "SESSION-CONTRACT.yaml").write_bytes(b"entry: test")
        save = self.root / "current-save.yaml"
        save.write_bytes(b"confirmed_through_episode: 3\nnext_rewrite_episode: 4")
        files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.root.glob("*.yaml")}
        (self.root / "current-manifest.json").write_text(json.dumps(dict(revision="fixture", resources=files)))
        info = binding.bind(self.root)
        self.doc["binding"] = info
        scene.prepare(self.doc, info)
        with self.assertRaises(ValueError):
            self.plan()
        save.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "digest"):
            binding.bind(self.root)

    def test_pair_is_directional(self):
        p = self.root / "fiction.db"
        db = sqlite3.connect(p)
        db.executescript("create table addresses(id,from_name,to_name,observed_address,evidence_id);"
                         "insert into addresses values(1,'A','B','captain','S');")
        db.close()
        before = p.read_bytes()
        self.assertEqual(binding.lookup(p, "A", "B")["rows"][0][1], "captain")
        self.assertFalse(binding.lookup(p, "B", "A")["rows"])
        self.assertEqual(before, p.read_bytes())

    def test_export(self):
        out = self.root / "bundle"
        hosts.bundle(out)
        for host, base in hosts.HOSTS.items():
            self.assertIn("zeyin novel", binding.read_text(out / host / base / "zeyin-novel/SKILL.md"))
        for vendor in ("codex", "claude"):
            self.assertEqual(binding.load(out / "plugin" / f".{vendor}-plugin/plugin.json")["name"], "zeyin-novel")
        self.assertEqual(len(hosts.routes()), 6)

    def test_changed_pin(self):
        row = hosts.routes()[0]
        file = self.root / row["repo"] / row["path"]
        file.parent.mkdir(parents=True)
        file.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Upstream changed"):
            hosts.adapt(self.root, self.root.parent / (self.root.name + "-copy"))

    def test_prompt_and_budget(self):
        p = self.cli("/novel", "--scene", SAMPLE, "--format", "prompt")
        self.assertIn("救難時", p)
        self.assertNotIn("銀砂", p)
        self.cli("novel", "plan", SAMPLE, "--budget", 10, status=2)
        studio = json.loads(self.cli("novel", "plan", SAMPLE, "--format", "studio"))
        self.assertFalse(studio["sent"])
        self.assertEqual(studio["user_prompt"], p)

    def test_review_status(self):
        path = self.root / "draft.txt"
        path.write_text("fail", encoding="utf-8")
        self.cli("novel", "inspect", SAMPLE, path, status=1)

    def test_no_overwrite(self):
        path = self.root / "scene.json"
        self.cli("novel", "init", path)
        self.cli("novel", "init", path, status=2)
        self.assertEqual(self.doc, binding.load(path))

    def test_duplicate_json_key(self):
        p = self.root / "dup.json"
        p.write_bytes(b'{"branch":"a","branch":"b"}')
        self.cli("novel", "plan", p, status=2)

    def test_test_request(self):
        result = json.loads(self.cli("novel", "plan", SAMPLE, "--format", "request", "--location", "港"))
        self.assertEqual((result["mode"], result["scope"]), ("test", "generic"))
        self.assertNotIn("銀砂", str(result))
        self.assertIn("翠", result["profiles"])
        self.cli("novel", "plan", SAMPLE, "--format", "request", status=2)

    def test_bound_request_needs_bootstrap(self):
        info = dict(confirmed=3, next=4, manifest_sha256="A", save_sha256="B")
        self.doc["binding"] = info
        t, r, _ = scene.prepare(self.doc, info)
        with self.assertRaises(ValueError):
            binding.request(self.doc, t, r, "港")
        session = dict(manifest="A", scope="replica", save_sha256="B", next_episode=4, binding="sample")
        self.assertEqual(binding.request(self.doc, t, r, "港", session)["resume_binding"], "sample")

    def test_speaker_cannot_borrow_pov(self):
        self.doc["facts"][2].update(known=["sui"], seal=["船長"])
        self.assertIn("speaker_knowledge:1", review.inspect(self.doc, DRAFT, ["toma"])["review"])

    def test_all_balances(self):
        self.assertEqual(len({scene.prepare(dict(self.doc, balance=b))[0]["must"][1]
                              for b in scene.BALANCE}), 3)
