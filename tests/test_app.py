import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from ai_usage_tray import __main__ as entry, config, windows, wsl
from ai_usage_tray.providers import antigravity as ag


class AppTests(unittest.TestCase):
    def test_legacy_settings(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as d:
            home = Path(d)
            old = home / "config.json"
            new = home / "shared" / "config.json"
            old.write_text(json.dumps({"refresh_seconds": 345, "antigravity_source": "agy",
                                       "paths": {"agy": "unused"}}), encoding="utf-8")
            with patch.multiple(config, FROZEN=True, SCRIPT_DIR=d,
                                CONFIG_DIR=new.parent, CONFIG_PATH=new):
                config.prepare_config()
                cfg = config.load_config()
                self.assertNotIn("agy", cfg["paths"])
                self.assertNotIn("antigravity_source", cfg)
                self.assertEqual(cfg["refresh_seconds"], 345)
                config.save_config({"refresh_seconds": 678})
                config.prepare_config()
                self.assertEqual(config.load_config()["refresh_seconds"], 678)
                self.assertTrue(old.exists())

    def test_pools(self):
        data = [{"name": model, "remainingFraction": value}
                for model, value in [("Gemini", .5), ("Claude", .7), ("GPT", .5)]]
        with patch.object(ag, "resolve_cmd", return_value="antigravity-usage.cmd") as resolve, \
             patch.object(ag, "run_cmd", return_value=(0, json.dumps(data), "")) as run:
            result = ag.provider_antigravity({"antigravity_source": "agy"})
            resolve.assert_called_once_with("antigravity-usage", "")
            run.assert_called_once_with(["antigravity-usage.cmd", "--json"], timeout=60)
            self.assertEqual([w["remaining_pct"] for w in result["windows"]], [50, 50])

    def test_missing(self):
        with patch.object(ag, "resolve_cmd", return_value=None) as resolve:
            self.assertIsNone(ag.build_antigravity_cmd({})[0])
            resolve.assert_called_once_with("antigravity-usage", "")

    def test_wsl(self):
        cfg = {"wsl": {"enabled": {"antigravity": True}}}
        with patch.object(ag, "_resolve_wsl_exe", return_value="wsl.exe"), \
             patch.object(ag, "_wsl_linux_command_path", return_value="/bin/antigravity-usage"), \
             patch.object(ag, "build_wsl_cmd", return_value=["wsl.exe"]) as build:
            ag.build_antigravity_cmd(cfg)
            build.assert_called_once_with(cfg, ["/bin/antigravity-usage", "--json"])

    def test_wsl_refuses_windows_shim(self):
        with patch.object(wsl, "run_wsl_sh", return_value=(0, "/mnt/c/npm/antigravity-usage", "")):
            self.assertIsNone(wsl._wsl_linux_command_path({}, "antigravity-usage"))

    def test_non_tray_commands_bypass_mutex(self):
        for flag in ("--once", "--settings", "--probe", "--probe-raw"):
            with self.subTest(flag=flag), patch("sys.argv", ["tray", flag]), \
                 patch.object(windows, "tray_instance") as mutex, patch.object(entry, "_run") as run:
                entry.main()
                mutex.assert_not_called()
                run.assert_called_once()

    def test_startup_round_trip(self):
        with patch.object(windows, "RUN", "Software\\AIUsageTray-test-" + str(uuid4())):
            try:
                self.assertFalse(windows.startup_enabled())
                windows.set_startup(True)
                self.assertTrue(windows.startup_enabled())
                windows.set_startup(False)
                self.assertFalse(windows.startup_enabled())
            finally:
                try:
                    windows.winreg.DeleteKey(windows.winreg.HKEY_CURRENT_USER, windows.RUN)
                except FileNotFoundError:
                    pass

    def test_single_instance(self):
        name = str(uuid4())
        with windows.tray_instance(name) as first, windows.tray_instance(name) as second:
            self.assertTrue(first)
            self.assertFalse(second)
        with windows.tray_instance(name) as after:
            self.assertTrue(after)

    def test_keep_other_startup(self):
        with patch.object(windows, "registered_command", return_value='"other.exe"'), \
             patch.object(windows.winreg, "DeleteValue") as delete:
            windows.set_startup(False)
            delete.assert_not_called()
