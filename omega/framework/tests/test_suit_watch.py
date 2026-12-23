"""zeyin watch：何も変えずに点検し、結果と古さが status に出る。点検が落ちても、落ちたこと自体が見える。"""
import sys
import unittest

if not sys.platform.startswith("linux"):  # 0.20 のエンジンは /proc と cgroup v2 で子を確かめる。Linux 以外では動かさない
    raise unittest.SkipTest("ZEYIN 0.20 engine runs on Linux only")

import contextlib
import io
import json
from datetime import datetime, timedelta, timezone
from unittest import mock

from suit_support import SuitCase
from omega_agent_tools.engine import paths
from omega_agent_tools.supply import services, watch
from omega_agent_tools.ui import cli


class 見張り(SuitCase):
    def setUp(self):
        super().setUp()
        # Pin the machine state independently of the runner's installed tools.
        tools = mock.patch("omega_agent_tools.supply.env.verify",
                           return_value={"bad": [], "optional_missing": [], "tools": []})
        self.tools = tools.start()
        self.addCleanup(tools.stop)

    def test_missing_tool(self):
        self.tools.return_value = {"bad": ["required-tool"]}
        with mock.patch.object(services, "state", return_value={"state": "dead", "pid": 9, "waiting": 0}):
            watch.run()
            self.assertEqual(watch.last()["bad"], ["scheduler", "environment"])

    def test_常駐が死んでいれば失敗_結果と履歴を残す(self):
        with mock.patch.object(services, "state", return_value={"state": "dead", "pid": 9, "waiting": 0}):
            got = watch.run()
        row = {r["check"]: r for r in got["checks"]}["scheduler"]
        self.assertEqual((got["ok"], row["level"], row["next"]), (False, "fail", "zeyin env service --execute"))
        saved = json.loads((paths.home() / "state" / "watch.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["fails"], got["fails"])
        self.assertEqual(json.loads((paths.home() / "state" / "watch.jsonl").read_text(encoding="utf-8").splitlines()[-1])["bad"], ["scheduler"])

    def test_起動時の単位が消えれば失敗(self):
        import os
        os.environ["ZEYIN_SYSTEMD_DIR"] = str(self.tmp / "systemd")
        (self.tmp / "systemd").mkdir()
        self.assertEqual({r["check"]: r for r in watch.run(record=False)["checks"]}["boot"]["level"], "skip", "書いていなければ見ない")
        units = services.units("/opt/z/bin/zeyin")
        for name, body in units.items():
            (self.tmp / "systemd" / name).write_text(body, encoding="utf-8")
        services._save(units)
        with mock.patch.object(services, "forgets_on_reboot", return_value=None):
            self.assertEqual({r["check"]: r for r in watch.run(record=False)["checks"]}["boot"]["level"], "ok")
        (self.tmp / "systemd" / services.TIMER).unlink()
        row = {r["check"]: r for r in watch.run(record=False)["checks"]}["boot"]
        self.assertEqual((row["level"], row["next"]), ("fail", "zeyin env service --execute"))
        self.assertIn(services.TIMER, row["detail"])

    def test_起動時の単位を書いた機械で常駐が居なければ失敗(self):
        absent = {"state": "absent", "pid": None, "waiting": 0}
        with mock.patch.object(services, "state", return_value=absent):
            self.assertEqual({r["check"]: r for r in watch.run(record=False)["checks"]}["scheduler"]["level"], "warn", "入れていない機械では注意だけ")
            services._save(services.units("/opt/z/bin/zeyin"))
            row = {r["check"]: r for r in watch.run(record=False)["checks"]}["scheduler"]
        self.assertEqual((row["level"], row["next"]), ("fail", "zeyin env service --execute"))
        self.assertIn("居ない", row["detail"])

    def test_点検が落ちても_落ちたことが失敗として残る(self):
        with mock.patch.object(services, "state", side_effect=OSError("壊れた")):
            got = watch.run(record=False)
        row = {r["check"]: r for r in got["checks"]}["scheduler"]
        self.assertEqual(row["level"], "fail")
        self.assertIn("点検が落ちた", row["detail"])
        self.assertEqual(len(got["checks"]), 8, "一つが落ちても残りは続ける")

    def test_古さが分かり_古すぎれば止まっていると分かる(self):
        with mock.patch.object(services, "state", return_value={"state": "running", "pid": 9, "waiting": 0}):
            watch.run()
        at = datetime.fromisoformat(json.loads((paths.home() / "state" / "watch.json").read_text(encoding="utf-8"))["at"])
        self.assertFalse(watch.last(at + timedelta(minutes=30))["stale"])
        self.assertTrue(watch.last(at + timedelta(hours=4))["stale"])

    def test_命令と_status_に出る(self):
        with mock.patch.object(services, "state", return_value={"state": "dead", "pid": 9, "waiting": 0}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["watch", "--json"]), 1)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["watch", "--last", "--json"]), 1)
        self.assertEqual(json.loads(out.getvalue())["result"]["bad"], ["scheduler"])
        out = cli.cmd_status(None)
        self.assertEqual(out.result["watch"]["bad"], ["scheduler"])
        self.assertIn("失敗 scheduler", out.text)


if __name__ == "__main__":
    unittest.main()
