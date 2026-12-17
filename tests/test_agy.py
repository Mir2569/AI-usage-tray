import json
import unittest
from unittest.mock import patch

from ai_usage_tray.providers import antigravity as ag


def quota():
    rows = [
        "Gemini Models\tWeekly Limit Remaining\t1%\t2030-01-01T00:00:00Z",
        "Gemini Models\tFive Hour Limit Remaining\t0%\t",
        "Claude and GPT models\tWeekly Limit Remaining\t100%\t",
        "Claude and GPT models\tFive Hour Limit Remaining\t95.5%",
    ]
    return json.dumps({"status": "SUCCESS", "response": "\n".join(rows), "usage": {"total_tokens": 1}})


class AgTest(unittest.TestCase):
    def test_quota(self):
        windows = ag.parse_agy(quota())
        self.assertEqual([w["remaining_pct"] for w in windows], [0, 1, 95.5, 100])
        self.assertIsNone(windows[0]["reset_at"])
        self.assertIsNotNone(windows[1]["reset_at"])
        self.assertEqual(len(set(w["label"] for w in windows)), 4)

    def test_broken(self):
        for text in ("{}", "null", "bad", quota().replace("SUCCESS", "ERROR")):
            with self.assertRaises(ValueError):
                ag.parse_agy(text)

    @patch.object(ag, "_legacy", return_value={"ok": True})
    @patch.object(ag, "resolve_cmd", return_value="C:/Program Files/agy.exe")
    @patch.object(ag, "run_cmd", return_value=(0, quota(), ""))
    def test_source(self, run, resolve, legacy):
        self.assertEqual(ag.provider_antigravity({})["source"], "agy")
        run.assert_called_once_with(["C:/Program Files/agy.exe", "usage", "--json"], timeout=60)
        run.return_value = (1, "", "private")
        self.assertNotIn("private", ag.provider_antigravity({"antigravity_source": "agy"})["error"])
        legacy.assert_not_called()
        self.assertEqual(ag.provider_antigravity({})["source"], "antigravity-usage")
        run.reset_mock()
        for cfg in ({"paths": {"antigravity_usage": "custom"}},
                    {"wsl": {"enabled": {"antigravity": True}}},
                    {"antigravity_source": "antigravity-usage"}):
            self.assertEqual(ag.provider_antigravity(cfg)["source"], "antigravity-usage")
        run.assert_not_called()
