import json
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from ai_usage_tray import __main__ as entry, config, redact, state, utils, windows, wsl
from ai_usage_tray.providers import antigravity as ag


class AppTests(unittest.TestCase):
    def setUp(self):
        with state.antigravity_lock:
            state._antigravity_cache["ts"] = 0.0
            state._antigravity_cache["data"] = None
            state._antigravity_cache["source"] = None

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

    def test_pools_cli_fallback_excludes_nanobanana(self):
        data = [
            {"label": "Gemini 3 Flash", "modelId": "gemini-3-flash", "remainingPercentage": 0.5},
            {"label": "Nano Banana 3", "modelId": "gemini-nano-banana-3", "remainingPercentage": 0.5},
            # 表示名が無くハイフン区切りの modelId のみの場合でも除外され Gemini 枠を押し下げないこと
            {"modelId": "gemini-nano-banana-3", "remainingPercentage": 0.1},
            {"name": "nano-banana-pro", "remainingPercentage": 0.1},
            {"label": "Gemini 3.5 Flash Lite", "modelId": "gemini-2.5-flash",
             "remainingPercentage": 0.1, "isAutocompleteOnly": True},
            {"label": "Claude Opus 5.5", "modelId": "claude-opus-5-5", "remainingPercentage": 0.7},
            {"label": "GPT-OSS", "modelId": "gpt-oss", "remainingPercentage": 0.5},
        ]
        with patch.object(ag, "_read_antigravity_auth", return_value=(None, None, None)), \
             patch.object(ag, "resolve_cmd", return_value="antigravity-usage.cmd") as resolve, \
             patch.object(ag, "run_cmd", return_value=(0, json.dumps(data), "")) as run:
            result = ag.provider_antigravity({"antigravity_source": "agy"})
            resolve.assert_called_once_with("antigravity-usage", "")
            run.assert_called_once_with(["antigravity-usage.cmd", "--json"], timeout=60)
            self.assertTrue(result["ok"])
            self.assertEqual(
                [(w["label"], w["remaining_pct"]) for w in result["windows"]],
                [("Gemini (共通枠)", 50.0), ("Claude / GPT-OSS (共通枠)", 50.0)],
            )

    def test_quota_summary_weekly_and_5h(self):
        summary = {
            "groups": [
                {
                    "displayName": "Gemini Models",
                    "buckets": [
                        {"bucketId": "gemini-weekly", "window": "weekly",
                         "remainingFraction": 0.9, "resetTime": "2027-01-06T12:00:00Z"},
                        {"bucketId": "gemini-nano-banana-weekly", "window": "weekly",
                         "remainingFraction": 0.05, "resetTime": "2027-01-06T12:00:00Z"},
                        {"bucketId": "gemini-5h", "window": "5h",
                         "resetTime": "2027-01-01T05:00:00Z"},  # proto3 0.0 省略(=枯渇)
                    ],
                },
                {
                    "displayName": "Nano Banana",
                    "buckets": [
                        {"bucketId": "nanobanana-5h", "window": "5h", "remainingFraction": 0.9},
                    ],
                },
                {
                    "displayName": "Claude and GPT models",
                    "buckets": [
                        {"bucketId": "3p-weekly", "window": "weekly",
                         "remainingFraction": 1.0, "resetTime": "1970-01-01T00:00:00Z"},
                        {"bucketId": "3p-5h", "window": "5h", "remainingFraction": 0.75},
                    ],
                },
            ]
        }
        future_ms = (time.time() + 3600) * 1000
        with patch.object(ag, "_read_antigravity_auth", return_value=("tok", future_ms, "proj-1")), \
             patch.object(ag, "_request_quota_summary", return_value=(summary, 200, None)) as req, \
             patch.object(ag, "run_cmd") as run:
            result = ag.provider_antigravity({})
            req.assert_called_once_with("tok", "proj-1")
            run.assert_not_called()
            self.assertTrue(result["ok"])
            self.assertEqual(
                [(w["label"], w["remaining_pct"]) for w in result["windows"]],
                [
                    ("Gemini (5時間)", 0.0),
                    ("Gemini (週間)", 90.0),
                    ("Claude / GPT-OSS (5時間)", 75.0),
                    ("Claude / GPT-OSS (週間)", 100.0),
                ],
            )
            # 1970-01-01(epoch 0) は未使用枠のため reset_at=None に正規化されること
            self.assertIsNone(result["windows"][3]["reset_at"])
            self.assertIsNotNone(result["windows"][0]["reset_at"])

    def test_expired_token_triggers_cli_refresh_once_and_falls_back_on_summary_error(self):
        expired_ms = (time.time() - 60) * 1000
        fresh_ms = (time.time() + 3600) * 1000
        cli_json = json.dumps([
            {"label": "Gemini 3 Flash", "modelId": "gemini-3-flash", "remainingPercentage": 0.8},
            {"label": "Nano Banana 3", "modelId": "gemini-nano-banana-3", "remainingPercentage": 0.8},
        ])
        with patch.object(ag, "_read_antigravity_auth",
                          side_effect=[("old", expired_ms, "p1"), ("new", fresh_ms, "p1")]), \
             patch.object(ag, "resolve_cmd", return_value="antigravity-usage.cmd"), \
             patch.object(ag, "run_cmd", return_value=(0, cli_json, "")) as run, \
             patch.object(ag, "_request_quota_summary", return_value=(None, 403, "HTTP 403")):
            result = ag.provider_antigravity({})
            run.assert_called_once_with(["antigravity-usage.cmd", "--json"], timeout=60)
            self.assertTrue(result["ok"])
            self.assertEqual([(w["label"], w["remaining_pct"]) for w in result["windows"]],
                             [("Gemini (共通枠)", 80.0)])

    def test_read_antigravity_auth_from_dir(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as d:
            base = Path(d)
            (base / "config.json").write_text(
                json.dumps({"activeAccount": "user+1@example.com"}), encoding="utf-8"
            )
            acct = base / "accounts" / "user_1@example.com"
            acct.mkdir(parents=True)
            (acct / "tokens.json").write_text(
                json.dumps({"accessToken": "abc", "expiresAt": 12345, "projectId": "pid"}),
                encoding="utf-8",
            )
            self.assertEqual(ag._read_antigravity_auth_from_dir(str(base)), ("abc", 12345, "pid"))

    def test_redact_project_and_csrf(self):
        masked = redact.redact_secrets({"projectId": "secret-proj", "csrfToken": "tok", "ok": 1})
        self.assertEqual(masked, {"projectId": "***", "csrfToken": "***", "ok": 1})
        self.assertIn('"project_id": "***"', redact.redact_text('{"project_id": "secret-proj"}'))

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

    def test_build_does_not_generate_sha256sums(self):
        import contextlib
        import io
        from scripts import build as build_script

        with tempfile.TemporaryDirectory(dir=Path.cwd()) as d:
            dist_dir = Path(d) / "dist"
            dist_dir.mkdir()
            (dist_dir / "SHA256SUMS.txt").write_text("stale", encoding="ascii")

            def fake_run(cmd, **kwargs):
                if "-m" in cmd and "PyInstaller" in cmd:
                    distpath = Path(cmd[cmd.index("--distpath") + 1])
                    out_folder = distpath / "AIUsageTray"
                    out_folder.mkdir(parents=True, exist_ok=True)
                    (out_folder / "AIUsageTray.exe").write_bytes(b"exe")
                else:
                    out_arg = next(a[2:] for a in cmd if a.startswith("/O"))
                    (Path(out_arg) / "AIUsageTray-Setup.exe").write_bytes(b"setup")

            with patch.object(build_script, "DIST", dist_dir), \
                 patch.object(build_script.sys, "version_info", (3, 12, 10)), \
                 patch.object(build_script.sys, "maxsize", 2**63 - 1), \
                 patch.object(build_script.sys, "prefix", "venv"), \
                 patch.object(build_script.sys, "base_prefix", "base"), \
                 patch.object(build_script.shutil, "which", return_value="ISCC.exe"), \
                 patch.object(build_script.subprocess, "run", side_effect=fake_run), \
                 contextlib.redirect_stdout(io.StringIO()):
                build_script.build(portable_only=False)

            produced = sorted(p.name for p in dist_dir.iterdir())
            self.assertNotIn("SHA256SUMS.txt", produced)
            self.assertIn("AIUsageTray-Setup.exe", produced)
            self.assertTrue(any(name.endswith("-windows-x64.zip") for name in produced))

    def test_fmt_reset_days_and_hours(self):
        base = datetime(2026, 12, 30, 15, 0, 0, tzinfo=timezone.utc)
        with patch.object(utils, "now_utc", return_value=base):
            self.assertEqual(utils.fmt_reset(None), "リセット時刻 不明")
            past = base - timedelta(minutes=1)
            self.assertEqual(
                utils.fmt_reset(past),
                f"まもなくリセット ({past.astimezone().strftime('%H:%M')})",
            )
            under_hour = base + timedelta(minutes=48)
            self.assertEqual(
                utils.fmt_reset(under_hour),
                f"あと48分 ({under_hour.astimezone().strftime('%H:%M')})",
            )
            under_day = base + timedelta(hours=23, minutes=59)
            self.assertEqual(
                utils.fmt_reset(under_day),
                f"あと23時間59分 ({under_day.astimezone().strftime('%H:%M')})",
            )
            exact_day = base + timedelta(hours=24, minutes=30)
            self.assertEqual(
                utils.fmt_reset(exact_day),
                f"あと1日と0時間 ({exact_day.astimezone().strftime('%H:%M')})",
            )
            multi_days = base + timedelta(hours=160, minutes=45)
            self.assertEqual(
                utils.fmt_reset(multi_days),
                f"あと6日と16時間 ({multi_days.astimezone().strftime('%H:%M')})",
            )
