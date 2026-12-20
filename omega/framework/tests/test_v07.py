import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from omega_agent_tools import catalog_runtime as c, active_skills as a, quality as q, compat, orchestrator as o, providers

class CatalogTests(unittest.TestCase):
    def test_inventory(self):
        d=c.inventory()
        self.assertEqual(d["count"],828)
        self.assertEqual(d["scopes"]["hermes-skills"],43)
        self.assertEqual(d["scopes"]["hermes-optional-skills"],142)
        self.assertEqual(d["scopes"]["codex-plugin-repository"],566)
        self.assertEqual(d["scopes"]["opencode-packages/core"],2)
        self.assertEqual(len({r["id"] for r in d["entries"]}),828)
        self.assertTrue(all("local-review-required" in r["status"] for r in d["entries"]))
    def test_exact_local_activation_and_consent(self):
        original="Preamble\n# A\nText\n```md\n# not heading\n```\n## B\nOther\n"
        row={"repo":"test/source","ref":"a"*40,"path":"skills/example/SKILL.md","sha":c.blob_sha(original.encode()),"scope":"fixture","id":"catalog:test/source:skills/example/SKILL.md"}
        with tempfile.TemporaryDirectory() as temp,patch.object(c,"lookup",return_value=row):
            root=Path(temp);file=root/row["path"];file.parent.mkdir(parents=True);file.write_bytes(original.encode())
            active=c.activate(row["id"],root)
            self.assertEqual("".join(x[2] for x in active.sections),original)
            self.assertEqual(len(active.index()),3)
            self.assertEqual(active.section("2")["heading"],"A")
            self.assertFalse(active.summary()["semantic_adaptation_reviewed"])
            with self.assertRaises(ValueError):a.attach("task",row["id"],local_dir=root,execute=True)
            self.assertIn("Preamble",a.attach("task",row["id"],local_dir=root,execute=True,share=True)[0])
            file.write_text("changed")
            with self.assertRaisesRegex(ValueError,"hash mismatch"):c.activate(row["id"],root)
    @unittest.skipIf(os.name=="nt","symlink test")
    def test_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/"real").write_text("example");(root/"SKILL.md").symlink_to(root/"real")
            with self.assertRaisesRegex(ValueError,"Symlink"):c.read_original({"path":"SKILL.md","sha":c.blob_sha(b"example")},root)
    def test_summary_cli(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:self.assertEqual(o.main(["/skill-inventory","--summary"]),0)
        self.assertEqual(json.loads(out.getvalue())["count"],828)

class QualityTests(unittest.TestCase):
    def test_reasoning(self):
        self.assertEqual(q.reasoning_score('{"moves":6,"path":[0,1,2,4,8,16,17]}'),1)
        self.assertEqual(q.reasoning_score('{"moves":6,"path":[0,1,2,4,8,15,17]}'),0)
        self.assertEqual(q.reasoning_score("not json"),0)
    def test_missing_key_no_call(self):
        with patch.dict(os.environ,{},clear=True):
            r=q.run(["openrouter=openrouter/free"],["reasoning"],execute=True,query=lambda *a,**k:self.fail("called"))
        self.assertEqual(r["results"][0]["status"],"missing-credential")
        self.assertEqual(r["successful_cases"],0)
    def test_billing_cross_provider(self):
        with self.assertRaises(providers.ProviderError):q.run(["openrouter=paid/model"],["reasoning"])
        with self.assertRaisesRegex(ValueError,"cross-provider"):
            q.run(["openrouter=openrouter/free","ollama=local"],["reasoning"],execute=True)
    def test_fixture_blind_and_usage(self):
        def fake(provider,model,task,**kw):
            return {"output":'{"moves":6,"path":[0,1,2,4,8,16,17]}' if task==q.CASES["reasoning"] else "synthetic draft",
                    "usage":{"prompt_tokens":20,"completion_tokens":10,"total_tokens":30},"returned_model":"test-model","elapsed_ms":3}
        with patch.dict(os.environ,{"OPENROUTER_API_KEY":"fixture"}):
            r=q.run(["openrouter=openrouter/free"],["fiction-ja","reasoning"],execute=True,query=fake)
        self.assertEqual(r["successful_cases"],2)
        self.assertTrue(all(x["usage_complete"] for x in r["results"]))
        self.assertTrue(all("provider" not in x for x in r["blind"]))
        ids={x["id"]:[4,3,2,4,3] for x in r["blind"] if x["case"]=="fiction-ja"}
        self.assertEqual(len(q.score(r,ids)["scores"]),2)
        with self.assertRaises(ValueError):q.score(r,{})
    def test_paired_savings(self):
        values=iter([100,60])
        def fake(*args,**kw):return {"output":"draft","usage":{"prompt_tokens":next(values)},"returned_model":"same","elapsed_ms":12}
        with patch.dict(os.environ,{"OPENROUTER_API_KEY":"fixture"}):
            r=q.savings("openrouter=test/model:free","creative-project","fiction-ja",execute=True,query=fake)
        self.assertEqual(r["prompt_token_reduction_percent"],40)
        with self.assertRaises(ValueError):q.savings("openrouter=openrouter/free","humanizer","fiction-ja")
    def test_native_fixture(self):
        def fake(stage,prompt,cwd,timeout,executable=None):
            self.assertTrue(stage.telemetry);self.assertTrue(cwd.is_dir())
            return o.Result(stage.agent,"review","ok",0,1,output='{"moves":6,"path":[0,1,2,4,8,16,17]}',usage={"input_tokens":20,"output_tokens":10})
        with patch.object(o,"executable_for",return_value="codex"):
            r=q.native_run(["codex"],["reasoning"],execute=True,allow_native=True,runner=fake)
        self.assertEqual(r["results"][0]["exact_score"],1)
        self.assertEqual(r["results"][0]["usage"]["input_tokens"],20)
    def test_codex_jsonl_usage(self):
        events=[{"type":"thread.started","thread_id":"fixture"},{"type":"item.completed","item":{"type":"agent_message","text":"answer"}},{"type":"turn.completed","usage":{"input_tokens":30,"cached_input_tokens":10,"output_tokens":8}}]
        fixture="import json; events="+repr(events)+"; [print(json.dumps(x)) for x in events]"
        with patch.object(o,"command",return_value=[sys.executable,"-c",fixture]):
            r=o.execute(o.Stage("review","codex",telemetry=True),"x",Path.cwd(),5,executable=sys.executable)
        self.assertEqual(r.status,"ok");self.assertEqual(r.output,"answer");self.assertEqual(r.usage["input_tokens"],30)

class CompatTests(unittest.TestCase):
    def test_recurrence_snapshot(self):
        with tempfile.TemporaryDirectory() as d:
            source=Path(d)/"queue.json";dest=Path(d)/"next.json"
            self.assertFalse(compat.schedule_create(source,"2026-12-19T10:00:00+09:00","draft",24)["applied"])
            self.assertFalse(source.exists())
            r=compat.schedule_create(source,"2026-12-19T10:00:00+09:00","draft",24,True)
            self.assertEqual(len(compat.schedule_due(source,"2026-12-19T12:00:00+09:00")["due"]),1)
            out=compat.schedule_complete(source,r["jobs"][0]["id"],dest,"2026-12-21T12:00:00+09:00",True)
            self.assertEqual(out["jobs"][0]["due"],"2026-12-22T01:00:00+00:00")
            self.assertTrue(source.exists() and dest.exists())
            with self.assertRaises(FileExistsError):compat.schedule_complete(source,r["jobs"][0]["id"],dest,"2026-12-21T12:00:00+09:00",True)
    def test_artifact_hash(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/"a.txt").write_text("x")
            r=compat.artifacts(root)
            self.assertEqual(r["files"][0]["bytes"],1)
            self.assertEqual(len(r["files"][0]["sha256"]),64)
    def test_compat_command(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:self.assertEqual(o.main(["/compat","--agent","codex"]),0)
        self.assertTrue(any(x["status"]=="native" for x in json.loads(out.getvalue())["features"]))
if __name__=="__main__":unittest.main()
