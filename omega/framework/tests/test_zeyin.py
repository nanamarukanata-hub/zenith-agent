import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from omega_agent_tools import orchestrator as o, context, independent as a, sync, zeyin, research
from omega_agent_tools.memory import Memory

class ZEYINTest(unittest.TestCase):
    def test_slash_alias(self):
        self.assertEqual(zeyin.slash_command(["/ultrarebiw","x"])[0],"council")
        self.assertIn("--web-search",zeyin.slash_command(["/DeepResearch","x"]))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(o.main(["/novel","test"]),0)
        self.assertEqual(json.loads(out.getvalue())["stages"][0]["agent"],"opencode")
    def test_context_savings_and_japanese_relevance(self):
        with tempfile.TemporaryDirectory() as d:
            file=Path(d)/"input.md"
            file.write_text(("irrelevant paragraph filler\n"*24+"重要な音楽制作の設定値 48kHz\n")*200,encoding="utf-8")
            result=context.compress("音楽制作の設定値",[file],1024)
            self.assertLessEqual(result["selected_bytes"],1024)
            self.assertGreater(result["byte_reduction_pct"],95)
            self.assertIn("48kHz",result["text"])
    def test_context_consent(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"text.md";p.write_text("example")
            with patch.object(o,"dispatch") as q,contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(o.main(["run","--execute","--context-file",str(p),"test"]),2)
            self.assertFalse(q.called)
    def test_independent_edit_and_rollback(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"repo";root.mkdir();f=root/"app.txt";f.write_bytes(b"before\r\n")
            session=Path(d)/"journal"
            calls=[{"tool_calls":[{"id":"1","function":{"name":"read_file","arguments":json.dumps({"path":"app.txt"})}}]},
                   {"tool_calls":[{"id":"2","function":{"name":"write_file","arguments":json.dumps({"path":"app.txt","text":"after","expected_sha256":a.sha("before\r\n")})}}]},
                   {"content":"done"}]
            def complete(*args,**kwargs):return calls.pop(0)
            result=a.run(a.Workspace(root,True),"openrouter",None,"test",session=session,request=complete)
            self.assertEqual(result["status"],"ok");self.assertEqual(f.read_text(),"after")
            self.assertIn("after",a.session_diff(session)[0]["diff"])
            self.assertEqual(a.rollback(session,False)["files"],["app.txt"])
            a.rollback(session,True);self.assertEqual(f.read_bytes(),b"before\r\n")
    def test_workspace_guards(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/"x").write_text("ok")
            w=a.Workspace(root,True)
            for path in ("../outside",".env","/etc/passwd"):
                with self.assertRaises(a.AgentError):w.read(path)
            with self.assertRaises(a.AgentError):w.write("x","bad","wrong-sha")
            with self.assertRaises(a.AgentError):a.Workspace(root).write("new","bad")
            (root/"link").symlink_to(root/"x")
            with self.assertRaises(a.AgentError):w.read("link")
    def test_agent_no_edits_without_journal(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(a.AgentError):a.run(a.Workspace(d,True),"openrouter",None,"test",request=lambda *a,**k:self.fail("launched"))
    def test_sync_roundtrip_conflict(self):
        with tempfile.TemporaryDirectory() as d:
            location=Path(d);db=location/"db";folder=location/"vault"
            with Memory(db) as m:m.put("original","alpha")
            self.assertFalse(sync.synchronize(db,folder)["applied"]);self.assertFalse(folder.exists())
            sync.synchronize(db,folder,True)
            p=folder/"note-1.md";p.write_text("# changed\n\nbeta\n")
            result=sync.synchronize(db,folder,True);self.assertEqual(result["changes"][0]["action"],"import")
            with Memory(db) as m:
                self.assertEqual(m.get(1)["body"],"beta")
                with m.conn:m.conn.execute("UPDATE notes SET body='gamma' WHERE id=1")
            p.write_text("# changed\n\ndelta\n")
            result=sync.synchronize(db,folder,True);self.assertEqual(result["conflicts"],1)
            self.assertIn("delta",p.read_text())
    def test_research_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"source.md";path.write_text("Facts: source states 42")
            with patch.object(research.providers,"query",return_value={"output":"42 [S1]"}) as q:
                result=research.research("what facts",[path],False,"openrouter",None,False,True)
            self.assertEqual(q.call_count,2);self.assertIn("42",result["evidence"]["local"])
    def test_policy_promotion(self):
        from omega_agent_tools import policy
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);db=root/"db"
            with Memory(db) as m:
                for _ in range(3):
                    m.record("omega-advisory-v1","review","claude",.7,200,"suite")
                    m.record("omega-advisory-v1","review","codex",1,150,"suite")
            result=policy.promote(db,"review","claude",root/"policy.json",o.AGENTS)
            self.assertEqual(result["roles"]["review"],"codex")
            self.assertEqual(policy.load(root/"policy.json","review",o.AGENTS,"claude"),"codex")

    def test_pinned_source_archive(self):
        import tarfile
        from omega_agent_tools import source_import as si
        buf=io.BytesIO()
        with tarfile.open(fileobj=buf,mode="w:gz") as tar:
            payload=b"---\nname: sample\ndescription: Test\n---\n"
            info=tarfile.TarInfo("repo/skills/sample/SKILL.md");info.size=len(payload)
            tar.addfile(info,io.BytesIO(payload))
        class Response(io.BytesIO):
            def __enter__(self):return self
            def __exit__(self,*args):self.close()
        class Opener:
            def open(self,url,timeout):return Response(buf.getvalue())
        with tempfile.TemporaryDirectory() as d:
            dest=Path(d)/"skills"
            result=si.fetch("claude","a"*40,dest,opener=Opener())
            self.assertEqual(result["files"],1)
            self.assertTrue((dest/"skills/sample/SKILL.md").exists())

    def test_upstream_optimization(self):
        from omega_agent_tools import upstream_skills as u
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"source";folder=root/"skills/frontend-design";folder.mkdir(parents=True)
            original=b"---\nname: frontend-design\ndescription: Test\n---\n# Original\n"+b"Details\n"*400
            (folder/"SKILL.md").write_bytes(original)
            (folder/"reference.md").write_text("reference")
            (root/"LICENSE").write_text("license fixture")
            entry={"repo":"test/source","ref":"a"*40,"path":"skills/frontend-design/SKILL.md","sha":u.blob_sha(original)}
            out=Path(d)/"output"
            with patch.object(u,"CATALOG",[entry]):
                self.assertFalse(u.optimize(root,out,"test/source")["applied"]);self.assertFalse(out.exists())
                result=u.optimize(root,out,"test/source",apply=True)
                self.assertTrue(result["applied"])
                target=out/"frontend-design"
                self.assertEqual((target/"UPSTREAM-SKILL.md").read_bytes(),original)
                self.assertEqual((folder/"SKILL.md").read_bytes(),original)
                self.assertEqual((target/"reference.md").read_text(),"reference")
                self.assertEqual((target/"LICENSE").read_text(),"license fixture")
                self.assertIn("Task route",(target/"SKILL.md").read_text())
                with self.assertRaises(ValueError):u.optimize(root,out,"test/source",apply=True)
                (folder/"SKILL.md").write_text("tampered")
                with self.assertRaises(ValueError):u.optimize(root,Path(d)/"second","test/source",apply=True)
    def test_distributed_upstream_integrity(self):
        from omega_agent_tools import upstream_skills as u
        import hashlib
        root=Path(__file__).resolve().parents[1]/"omega_agent_tools"/"official"
        if not root.is_dir():self.skipTest("source checkout only")
        entries=list(root.glob("*/*/zeyin-provenance.json"))
        self.assertEqual(len(entries),13)
        for p in entries:
            x=json.loads(p.read_text());original=(p.parent/"UPSTREAM-SKILL.md").read_bytes()
            self.assertEqual(u.blob_sha(original),x["sha"])
            self.assertEqual(u.transform(x,original),(p.parent/"SKILL.md").read_bytes())
            self.assertEqual(hashlib.sha256(original).hexdigest(),x["original_sha256"])
            self.assertTrue(any(p.parent.glob("LICENSE*")))

    def test_agent_preview(self):
        with contextlib.redirect_stdout(io.StringIO()) as stream,patch.object(a,"run") as run:
            self.assertEqual(o.main(["/code","test"]),0)
        self.assertFalse(run.called);self.assertIn("tools",json.loads(stream.getvalue()))
if __name__=="__main__":unittest.main()
