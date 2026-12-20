import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from omega_agent_tools import active_skills as active, independent, session_tools as st, research, goals, orchestrator, upstream_skills

class ExpansionTests(unittest.TestCase):
    def test_catalog_all_pinned_claude(self):
        rows=active.registry()
        self.assertEqual(len(rows),119)
        self.assertEqual(len([r for r in rows if r["repo"]=="anthropics/skills"]),19)
        self.assertEqual(len([r for r in rows if r["bundled"]]),13)
        for row in rows:
            self.assertIn(row["name"],upstream_skills.RECIPES)
            if row["bundled"]:
                item=active.activate(row["name"])
                self.assertGreater(len(item.index()),0)
                self.assertEqual(item.summary()["source_blob"],row["sha"])
    def test_activate_japanese_profile_and_design(self):
        task,stats,obj=active.attach("日本語の長編小説","auto","fiction-ja")
        self.assertEqual(stats["name"],"humanizer");self.assertIn("Japanese fiction",task)
        self.assertLess(stats["entrypoint_bytes"],stats["original_bytes"])
        self.assertEqual(active.activate("auto","design","webサイト").name,"gemini-frontend-design")
        self.assertEqual(active.activate("auto","design","3D scene").name,"dream-loop")
        self.assertIsNone(active.activate("none","fiction-en"))
        with self.assertRaises(ValueError):active.activate("docx")
    def test_explicit_local_share_and_tamper(self):
        import shutil
        with tempfile.TemporaryDirectory() as d:
            src=active.ROOT/"hermes"/"humanizer";folder=Path(d)/src.name;shutil.copytree(src,folder)
            with self.assertRaises(ValueError):active.attach("task","humanizer",local_dir=folder,execute=True)
            self.assertIn("humanizer",active.attach("task","humanizer",local_dir=folder,execute=True,share=True)[0])
            (folder/"SKILL.md").write_text("tampered",encoding="utf-8")
            with self.assertRaises(ValueError):active.activate("humanizer",local_dir=folder)
    def test_agent_section_tools(self):
        with tempfile.TemporaryDirectory() as d:
            item=active.activate("humanizer")
            work=independent.Workspace(d,active_skill=item)
            replies=[{"tool_calls":[{"id":"1","function":{"name":"list_skill_sections","arguments":"{}"}}]},
                     {"tool_calls":[{"id":"2","function":{"name":"read_skill_section","arguments":"{\"id\":\"1\"}"}}]},
                     {"content":"done"}]
            def fake(provider,model,history,tools,**kwargs):
                self.assertIn("read_skill_section",[t["function"]["name"] for t in tools])
                return replies.pop(0)
            result=independent.run(work,"openrouter",None,"task",request=fake)
            self.assertEqual(result["status"],"ok");self.assertEqual(len(result["events"]),2)
            self.assertEqual(result["official_skill"]["name"],"humanizer")
    def test_cli_skill_integration(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(orchestrator.main(["/novel","task"]),0)
        self.assertEqual(json.loads(output.getvalue())["official_skill"]["name"],"humanizer")
    def make_session(self,d):
        root=Path(d)/"work";root.mkdir();(root/"old.txt").write_text("before")
        work=independent.Workspace(root,True)
        work.write("old.txt","after",independent.sha("before"));work.write("new.txt","new")
        j=Path(d)/"journal";j.mkdir()
        (j/"session.json").write_text(json.dumps({"root":str(root),"history":[{"role":"user","content":"story"},{"role":"assistant","content":"done"}],"changes":work.changes,"report":{"status":"ok","events":[]}}))
        return root,j
    def test_undo_redo_roundtrip_and_fork(self):
        with tempfile.TemporaryDirectory() as d:
            root,j=self.make_session(d)
            self.assertFalse(st.undo(j)["applied"]);self.assertEqual((root/"old.txt").read_text(),"after")
            st.undo(j,True);self.assertEqual((root/"old.txt").read_text(),"before");self.assertFalse((root/"new.txt").exists())
            self.assertFalse(st.redo(j)["applied"]);st.redo(j,True)
            self.assertEqual((root/"old.txt").read_text(),"after");self.assertEqual((root/"new.txt").read_text(),"new")
            fork=Path(d)/"fork";st.fork(j,fork)
            self.assertEqual(json.loads((fork/"session.json").read_text())["changes"],[])
            self.assertEqual(st.context_report(j)["messages"],2)
    def test_undo_conflict_no_side_effects(self):
        with tempfile.TemporaryDirectory() as d:
            root,j=self.make_session(d);(root/"new.txt").write_text("concurrent")
            with self.assertRaises(ValueError):st.undo(j,True)
            self.assertFalse((j/"undo-snapshot.json").exists());self.assertEqual((root/"old.txt").read_text(),"after")
    def test_redo_conflict(self):
        with tempfile.TemporaryDirectory() as d:
            root,j=self.make_session(d);st.undo(j,True);(root/"old.txt").write_text("changed")
            with self.assertRaises(ValueError):st.redo(j,True)
            self.assertFalse((root/"new.txt").exists())
    def test_multitrack_research(self):
        fake=lambda q:[{"id":"W1","title":"primary","url":"https://primary.org","excerpt":"source evidence"},{"id":"W2","title":"other","url":"https://other.org","excerpt":"other evidence"}]
        answers=[{"output":"[\"primary\",\"counterevidence\",\"dates\"]"},{"output":"Fact [W1]; invented [W99]"},{"output":"W99 unsupported"}]
        with patch.object(research,"search",side_effect=fake) as search,patch.object(research,"extract",return_value={"https://primary.org":"retrieved text"}),patch.object(research.providers,"query",side_effect=answers):
            result=research.research("question",[],True,"openrouter",None,False,True,plan_tracks=3,extract_pages=True)
        self.assertEqual(search.call_count,3);self.assertEqual(result["source_count"],2)
        self.assertEqual(result["citation_audit"]["unknown_ids"],["W99"]);self.assertEqual(result["verification_status"],"completed")
        self.assertEqual(result["evidence"]["search_results"][0]["status"],"provider-extracted-chunks")
    def test_cross_provider_review_requires_consent(self):
        with patch.object(research,"search") as search:
            with self.assertRaises(ValueError):research.research("question",[],True,"openrouter",None,False,True,review_provider="groq")
            search.assert_not_called()
    def test_local_citation_recognized(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"source.md";p.write_text("The value is 42.")
            with patch.object(research.providers,"query",return_value={"output":"42 [S1]"}):
                result=research.research("value",[p],False,"openrouter",None,False)
            self.assertEqual(result["citation_audit"]["unknown_ids"],[])
    def test_observed_token_stop(self):
        with tempfile.TemporaryDirectory() as d:
            work=independent.Workspace(d)
            msg={"_zeyin_usage":{"prompt_tokens":300,"completion_tokens":20,"total_tokens":320},"tool_calls":[{"id":"1","function":{"name":"list_files","arguments":"{}"}}]}
            def fake(*args,**kwargs):return msg
            result=independent.run(work,"openrouter",None,"task",request=fake,token_stop=256)
            self.assertEqual(result["status"],"token-stop")
            self.assertEqual(result["events"],[])
            self.assertTrue(result["token_stop_exceeded"])
    def test_bounded_tool_context(self):
        messages=[{"role":"system","content":"system"},{"role":"user","content":"task"},{"role":"assistant","tool_calls":[{"id":"1","function":{"name":"read_file","arguments":"{}"}}]},{"role":"tool","tool_call_id":"1","content":"x"*60000}]
        result=independent._compact(messages,16000)
        self.assertLessEqual(independent._message_bytes(result),16000)
        self.assertEqual(result[-1]["tool_call_id"],"1")
    def test_side_question_does_not_modify_session(self):
        with tempfile.TemporaryDirectory() as d:
            _,j=self.make_session(d);before=(j/"session.json").read_bytes()
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(orchestrator.main(["/btw",str(j),"why?"]),0)
            self.assertFalse(json.loads(out.getvalue())["mutates_session"])
            self.assertEqual((j/"session.json").read_bytes(),before)
    def test_goal_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"goal.json";goals.create(path,"finish",["tests pass","review done"],"No failing tests")
            with self.assertRaises(ValueError):goals.finish(path,True)
            goals.check(path,1,"pass","local test output",True)
            goals.check(path,2,"pass","review approved",True)
            goals.finish(path,True);self.assertEqual(goals.read(path)["status"],"completed")
if __name__=="__main__":unittest.main()
