import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from omega_agent_tools import command_compat, goals, orchestrator as orch, quality, tui
from omega_agent_tools import windows

class TuiTests(unittest.TestCase):
    def setUp(self):
        self.rows=tui.entries()
        self.data={"version":"0.10.0","agents":{"codex":{"found":True},"claude":{"found":False}},
                   "apis":{"ollama":{"policy":"local"},"openrouter":{"policy":"free-model","credential_configured":False}}}

    def test_all_terminal_sizes(self):
        for w,h in ((1,1),(20,6),(24,9),(40,14),(80,24),(120,32),(200,80)):
            state=tui.State("review")
            text=tui.render(state,self.rows,self.data,w,h)
            self.assertLessEqual(len(text.splitlines()),h)
            self.assertTrue(all(tui.cells(x)<=w for x in text.splitlines()),text)
            self.assertNotIn("\x1b",text)

    def test_filter_keyboard_and_alias(self):
        state=tui.State()
        for c in "ultrarebiw":state.apply(c,self.rows)
        chosen=state.apply("enter",self.rows)
        self.assertEqual(chosen.name,"ultrarebiw")
        self.assertEqual(chosen.alias_of,"ultrareview")
        self.assertIsNone(state.apply("esc",self.rows))
        self.assertEqual(state.query,"")
        self.assertEqual(state.apply("esc",self.rows),"quit")

    def test_scroll_end_and_no_matches(self):
        state=tui.State()
        state.apply("end",self.rows)
        last=state.apply("enter",self.rows)
        self.assertEqual(last,self.rows[-1])
        self.assertIn("/"+last.name,tui.render(state,self.rows,self.data,80,20))
        state.query="no-match-3616"
        self.assertIsNone(state.apply("enter",self.rows))
        self.assertIn("No matching command",tui.render(state,self.rows,self.data,80,24))

    def test_snapshot_cli(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(orch.main(["tui","--snapshot","--query","ultrarebiw","--width","80"]),0)
            self.assertIn("/ultrarebiw",out.getvalue())
            self.assertNotIn("\x1b",out.getvalue())

    def test_no_automatic_execution(self):
        entry=next(x for x in self.rows if x.name=="code")
        with patch("builtins.input",side_effect=['"write a test"',""]),patch.object(orch,"main",return_value=0) as invoke,contextlib.redirect_stdout(io.StringIO()):
            tui._open(entry)
            invoke.assert_called_once_with(["/code","write a test"])
        with patch("builtins.input",return_value=":cancel"),patch.object(orch,"main") as invoke,contextlib.redirect_stdout(io.StringIO()):
            tui._open(entry);invoke.assert_not_called()

    @unittest.skipUnless(os.name=="posix","POSIX PTY lifecycle check")
    def test_pty_filter_escape_restore(self):
        import pty,select,time
        master,slave=pty.openpty()
        env=dict(os.environ,TERM="xterm-256color",PYTHONUTF8="1",COLUMNS="100",LINES="26")
        proc=subprocess.Popen([sys.executable,"-c","from omega_agent_tools.orchestrator import main; raise SystemExit(main())","tui","--plain"],
                              stdin=slave,stdout=slave,stderr=slave,env=env,close_fds=True)
        os.close(slave)
        data=b""
        def until(token,timeout=6):
            nonlocal data
            deadline=time.monotonic()+timeout
            while token not in data and time.monotonic()<deadline:
                if select.select([master],[],[],0.1)[0]:
                    try:part=os.read(master,8192)
                    except OSError:break
                    if not part:break
                    data+=part
            self.assertIn(token,data)
        try:
            until(b"Find: /_")
            os.write(master,b"ultrarebiw")
            until(b"Find: /ultrarebiw_")
            data=b""
            os.write(master,b"\x1b")
            until(b"Find: /_")
            os.write(master,b"\x1b")
            until(b"\x1b[?1049l")
            proc.wait(timeout=6)
            self.assertEqual(proc.returncode,0)
        finally:
            if proc.poll() is None:proc.kill();proc.wait()
            os.close(master)

class CompatibilityTests(unittest.TestCase):
    def test_every_local_route_is_registered(self):
        from omega_agent_tools.zenith import SLASH
        result=command_compat.inventory()
        self.assertGreaterEqual(result["count"],350)
        for row in result["entries"]:
            if row["status"]=="local-equivalent":
                self.assertIn(row["route"][1][1:],SLASH)
        self.assertEqual(command_compat.plan("antigravity","codesearch")["status"],"removed")
        self.assertEqual(command_compat.plan("openclaw","elevated")["status"],"native-restricted")
        self.assertEqual(command_compat.plan("codex","not-a-command")["status"],"unknown-version-dependent")

    def test_qualified_command_never_launches(self):
        with patch.object(orch,"execute") as execute,contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(orch.main(["/claude:ultrareview"]),0)
            self.assertFalse(json.loads(out.getvalue())["executed"])
            execute.assert_not_called()
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(orch.main(["/claude:ultrareview","--execute"]),2)

    def test_probe_missing_and_verified(self):
        with patch.object(orch,"executable_for",side_effect=orch.OmegaError("missing")):
            self.assertEqual(command_compat.probe("codex")["status"],"missing-executable")
        with patch.object(orch,"executable_for",return_value="codex"),patch.object(command_compat,"_run",side_effect=[(0,"codex 1.2.3"),(0,"--json --sandbox --ephemeral --skip-git-repo-check")]):
            result=command_compat.probe("codex",True)
            self.assertEqual(result["status"],"help-verified")
            self.assertEqual(result["version"],"1.2.3")
            self.assertTrue(all(result["advertised_flags"].values()))

    def test_goal_lifecycle(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"goal.json"
            goals.create(p,"Finish",["passed"],"Test complete")
            self.assertEqual(goals.transition(p,"pause")["goal"]["status"],"paused")
            self.assertEqual(goals.read(p)["status"],"active")
            goals.transition(p,"pause",True)
            with self.assertRaises(ValueError):goals.check(p,1,"pass","x",True)
            goals.transition(p,"resume",True)
            goals.check(p,1,"pass","evidence",True)
            goals.transition(p,"cancel",True)
            self.assertEqual(goals.read(p)["criteria"][0]["status"],"pass")
            self.assertEqual(goals.read(p)["status"],"cancelled")
            with self.assertRaises(ValueError):goals.transition(p,"resume",True)

class WindowsTests(unittest.TestCase):
    def test_known_npm_js_launcher_no_shell(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);shim=root/"codex.cmd";shim.write_text("this is deliberately not executed")
            package=root/"node_modules"/"@openai"/"codex";package.mkdir(parents=True)
            script=package/"cli.js";script.write_text("// fixture")
            node=root/"node.exe";node.write_bytes(b"fixture")
            (package/"package.json").write_text(json.dumps({"name":"@openai/codex","bin":{"codex":"cli.js"}}))
            with patch.object(windows.shutil,"which",return_value=str(node)):
                result=orch.command(orch.Stage("review","codex"),'&; "literal"',str(shim))
            self.assertEqual(result[:2],[str(node),str(script.resolve())])
            self.assertNotIn(str(shim),result)
            self.assertIn('&; "literal"',result[-1])

    def test_manifest_escape_and_unknown_shim_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);shim=root/"codex.cmd"
            package=root/"node_modules"/"@openai"/"codex";package.mkdir(parents=True)
            (package/"package.json").write_text(json.dumps({"name":"@openai/codex","bin":{"codex":"../../x.exe"}}))
            with self.assertRaises(ValueError):windows.resolve_npm("codex",shim)
            with self.assertRaises(ValueError):windows.resolve_npm("hermes",shim)

    def test_windows_quote_limit(self):
        windows.check_command_size(["codex.exe","日本語"])
        with self.assertRaises(ValueError):windows.check_command_size(["codex.exe",'"'*20000])

class EvidenceTests(unittest.TestCase):
    def test_failure_category_without_raw_stderr(self):
        def runner(*args,**kwargs):
            return orch.Result("codex","review","failed",1,10,error="Read-only file system; private-path")
        with patch.object(orch,"executable_for",return_value="codex"):
            result=quality.native_run(["codex"],["reasoning"],execute=True,allow_native=True,runner=runner)
            row=result["results"][0]
            self.assertEqual(row["failure_kind"],"read-only-state")
            self.assertNotIn("private-path",json.dumps(result))
            self.assertEqual(result["successful_cases"],0)

    def test_usage_coverage_is_honest(self):
        self.assertTrue(quality._usage_complete("codex",{"input_tokens":19,"output_tokens":3}))
        self.assertFalse(quality._usage_complete("codex",{"input_tokens":True,"output_tokens":3}))
        self.assertFalse(quality._usage_complete("hermes",{"input_tokens":19,"output_tokens":3}))

    def test_incomplete_benchmark_has_nonzero_exit(self):
        with patch.object(quality,"native_run",return_value={"executed":True,"max_requests":1,"successful_cases":0}),contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(quality.main(["native","--agent","codex","--execute","--allow-native"]),1)
