import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import tangpt_redpacket as tp


class TangptRedpacketTests(unittest.TestCase):
    def test_parse_amount(self):
        self.assertEqual(tp.parse_amount("12,345"), 12345)
        self.assertEqual(tp.parse_amount(""), 0)
        self.assertEqual(tp.parse_amount("恭喜发财"), 0)

    def test_parse_deadline_duration_minutes(self):
        before = datetime.now()
        deadline = tp.parse_deadline(SimpleNamespace(duration_minutes=30, until="09:00"))
        after = datetime.now()
        self.assertGreaterEqual(deadline, before + timedelta(minutes=30))
        self.assertLessEqual(deadline, after + timedelta(minutes=30))

    def test_load_daily_progress_reads_today_only(self):
        today = datetime.now().strftime("%Y-%m-%d")
        yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
        content = "\n".join(
            [
                f"[{today} 00:01:00] 第 1 个 | 红包 1 | +1,234 魔力 | 累计 +1,234",
                f"[{yesterday} 23:59:00] 第 9 个 | 红包 9 | +9,999 魔力 | 累计 +9,999",
                f"[{today} 00:02:00] 巡检：暂无可领取红包",
                f"[{today} 00:03:00] 第 2 个 | 红包 2 | +100 魔力 | 累计 +1,334",
            ]
        )
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "tangpt_redpacket.log"
            log_path.write_text(content, encoding="utf-8")
            with patch.object(tp, "LOG_PATH", log_path):
                count, bonus = tp.load_daily_progress()
        self.assertEqual(count, 2)
        self.assertEqual(bonus, 1334)

    def test_confirm_empty_veto_pending(self):
        self.assertFalse(tp.confirm_empty({"empty": True, "pending": True}))

    def test_confirm_empty_veto_second_sample_button(self):
        with patch.object(tp.time, "sleep"), patch.object(
            tp, "state", return_value={"empty": True, "hasBannerBtn": True}
        ):
            self.assertFalse(tp.confirm_empty({"empty": True}))

    def test_confirm_empty_with_probe_items(self):
        with patch.object(tp.time, "sleep"), patch.object(
            tp, "state", return_value={"empty": True, "remaining": 0}
        ), patch.object(tp, "ev", return_value={"probe": "ok", "status": 200, "items": 3}), patch.object(
            tp, "log"
        ):
            self.assertFalse(tp.confirm_empty({"empty": True, "remaining": 0}))

    def test_confirm_empty_accepts_probe_empty(self):
        with patch.object(tp.time, "sleep"), patch.object(
            tp, "state", return_value={"empty": True, "remaining": 0}
        ), patch.object(tp, "ev", return_value={"probe": "ok", "status": 200, "items": 0}):
            self.assertTrue(tp.confirm_empty({"empty": True, "remaining": 0}))

    def test_confirm_empty_falls_back_when_probe_timeout(self):
        with patch.object(tp.time, "sleep"), patch.object(
            tp, "state", return_value={"empty": True, "remaining": 0}
        ), patch.object(tp, "ev", return_value={"probe": "timeout"}):
            self.assertTrue(tp.confirm_empty({"empty": True, "remaining": 0}))

    def test_probe_no_packets(self):
        cases = [
            ({"probe": "ok", "status": 200, "items": 0}, True),
            ({"probe": "ok", "status": 200, "items": 2}, False),
            ({"probe": "ok", "status": 302, "items": 0}, False),
            ({"probe": "timeout"}, False),
            (None, False),
        ]
        for probe, expected in cases:
            with patch.object(tp, "ev", return_value=probe):
                self.assertEqual(tp.probe_no_packets(), expected)


if __name__ == "__main__":
    unittest.main()
