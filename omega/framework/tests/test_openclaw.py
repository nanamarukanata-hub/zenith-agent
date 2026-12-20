import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from omega_agent_tools import orchestrator as o, active_skills, claw, gateway
from omega_agent_tools.openclaw_inventory import inventory
from omega_agent_tools.zeyin import slash_command

class OpenClawTest(unittest.TestCase):
    def test_isolated_native_policy(self):
        cmd=o.command(o.Stage("review","openclaw",model="openai/gpt-5.4"),"hello","openclaw")
        self.assertEqual(cmd[:3],["openclaw","agent","exec"])
        self.assertIn("--isolated",cmd);self.assertNotIn("--deliver",cmd)
        policy=json.loads(cmd[cmd.index("--config-override")+1])["tools"]
        self.assertEqual(policy["allow"],["read"]);self.assertIn("exec",policy["deny"])
        edit=o.command(o.Stage("implement","openclaw","edit"),"hello","openclaw")
        self.assertEqual(json.loads(edit[edit.index("--config-override")+1])["tools"]["allow"],["read","write","edit","apply_patch"])
    def test_openclaw_consent(self):
        with patch.object(o,"dispatch") as launch,contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(o.main(["/openclaw","x","--execute"]),2)
        launch.assert_not_called()
    def test_six_agent_swarm(self):
        self.assertEqual(len(o.AGENTS),6)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(o.main(["/swarm","x"]),0)
        data=json.loads(out.getvalue())
        self.assertEqual({x["agent"] for x in data["stages"]},set(o.AGENTS))
        self.assertTrue(data["openclaw_native_consent_required"])
    def test_claw_inventory(self):
        rows=inventory()["skills"]
        self.assertEqual(len(rows),52)
        self.assertEqual(sum(r["status"]=="bundled" for r in rows),5)
        self.assertEqual(sum(r["status"].startswith("pinned") for r in rows),47)
        self.assertEqual(sum(r["status"].startswith("directory-only") for r in rows),0)
        selected=active_skills.activate("creative-project")
        self.assertEqual(selected.summary()["repository"],"openclaw/openclaw")
    def test_duplicate_source_qualified(self):
        rows=[r for r in active_skills.registry() if r["name"]=="skill-creator"]
        self.assertEqual({r["qualified_name"] for r in rows},{"claude:skill-creator","openclaw:skill-creator"})
        with self.assertRaisesRegex(ValueError,"ambiguous"):
            active_skills.activate("skill-creator")
        with self.assertRaisesRegex(ValueError,"local-only"):
            active_skills.activate("openclaw:skill-creator")
    def test_claw_admin_preview_and_consent(self):
        result=claw.inspect("automations")
        self.assertFalse(result["executed"])
        self.assertEqual(result["command"],["openclaw","automations","list","--json"])
        with patch.object(o,"executable_for") as exe:
            with self.assertRaises(ValueError):claw.inspect("gateway",execute=True)
            exe.assert_not_called()
        with self.assertRaises(ValueError):claw.plan("skill-info","--force")
    def test_native_raw_consents(self):
        with patch("subprocess.call") as call,contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(o.main(["native","--execute","openclaw","--","--version"]),2)
        call.assert_not_called()
    def test_real_subprocess_fixture_usage(self):
        if os.name!="posix":self.skipTest("POSIX fixture")
        with tempfile.TemporaryDirectory() as d:
            exe=Path(d)/"openclaw"
            exe.write_text("#!"+sys.executable+"\nimport json,sys\nprint(json.dumps({'ok':True,'status':'ok','final':'answer','sessionId':'fixture','usage':{'input':40,'output':10,'total':50},'costUsd':0.002}))\n")
            exe.chmod(0o700)
            result=o.execute(o.Stage("review","openclaw"),"x",Path(d),5,executable=str(exe))
            self.assertEqual(result.status,"ok");self.assertEqual(result.output,"answer")
            self.assertEqual(result.usage["total"],50);self.assertEqual(result.cost_usd,0.002)
    def test_invalid_native_json(self):
        with patch.object(o,"command",return_value=[sys.executable,"-c","print('fake')"]):
            result=o.execute(o.Stage("review","openclaw"),"x",Path.cwd(),5,executable=sys.executable)
        self.assertEqual(result.status,"invalid-output")
    def test_mcp_config(self):
        config=gateway.host_config("openclaw")
        self.assertIn("omega-pentarch",config["fragment"]["mcp"]["servers"])
    def test_admin_subprocess_fixture(self):
        if os.name!="posix":self.skipTest("POSIX fixture")
        with tempfile.TemporaryDirectory() as d:
            exe=Path(d)/"openclaw";exe.write_text("#!"+sys.executable+"\nimport json,sys\nassert sys.argv[1:]==['gateway','status','--json']\nprint(json.dumps({'running':True}))\n");exe.chmod(0o700)
            with patch.object(o,"executable_for",return_value=str(exe)):
                result=claw.inspect("gateway",execute=True,consent=True,cwd=Path(d))
            self.assertEqual(result["status"],"ok");self.assertTrue(result["data"]["running"])
if __name__=="__main__":unittest.main()
