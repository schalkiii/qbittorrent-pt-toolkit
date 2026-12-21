import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import monthly_report as mr


class MonthlyReportTests(unittest.TestCase):
    def test_parse_magic_and_counts(self):
        body = (
            "上个月(2026-11)认领结算如下： 认领种子数：8 达标数：0 "
            "获得魔力：12,591.07 未达标保留数：8"
        )
        fields = mr.parse_fields(body)
        self.assertEqual(fields["claimed"], 8)
        self.assertEqual(fields["met"], 0)
        self.assertEqual(fields["retained"], 8)
        self.assertEqual(fields["reward_name"], "魔力")
        self.assertAlmostEqual(fields["reward_value"], 12591.07)

    def test_parse_reverse_reward(self):
        body = "获得 153886.62 魔力 未达标保留数：66"
        fields = mr.parse_fields(body)
        self.assertEqual(fields["reward_name"], "魔力")
        self.assertAlmostEqual(fields["reward_value"], 153886.62)

    def test_parse_popcorn_without_colon(self):
        body = "您上月认领的种子已结算，总计获得爆米花 2000"
        fields = mr.parse_fields(body)
        self.assertEqual(fields["reward_name"], "爆米花")
        self.assertEqual(fields["popcorn"], 2000)

    def test_reject_non_reward_text(self):
        name, value = mr.extract_reward("获得本站最佳效果，请使用 1024*768")
        self.assertIsNone(name)
        self.assertIsNone(value)

    def test_monthly_filter_excludes_announcements(self):
        record = {
            "site": "PTLGS",
            "url": "https://ptlgs.org",
            "id": "1",
            "report_month": "2025-01",
            "list_title": "关于认领和限速的最新公告",
            "body": "关于认领和限速的最新公告",
        }
        self.assertFalse(mr.is_monthly_record(record))

    def test_summary_uses_numeric_rows_only(self):
        records = [
            {
                "site": "A",
                "url": "https://a.example",
                "id": "1",
                "report_month": "2026-11",
                "list_title": "2026-11 认领结算",
                "body": "认领种子数：2 达标数：1 获得魔力：100.00",
            },
            {
                "site": "B",
                "url": "https://b.example",
                "id": "2",
                "report_month": "2026-11",
                "list_title": "种子认领结算通知",
                "body": "您上月认领的种子已结算，总计获得爆米花 2000",
            },
        ]
        summary = mr.build_summary([mr.normalize_record(row) for row in records])
        self.assertEqual(summary["sites"], 2)
        self.assertEqual(summary["latest"][0]["report_month"], "2026-11")
        month = summary["months"][0]
        self.assertEqual(month["sites"], 2)
        self.assertEqual(month["numeric_sites"], 1)
        self.assertEqual(month["claimed"], 2)
        self.assertEqual(month["met"], 1)
        self.assertEqual(month["reward_sites"], 2)

    def test_reward_report_contains_magic(self):
        records = [
            {
                "site": "A",
                "url": "https://a.example",
                "id": "1",
                "report_month": "2026-11",
                "list_title": "2026-11 认领结算",
                "body": "认领种子数：2 达标数：1 获得魔力：100.00",
            }
        ]
        summary = mr.build_summary([mr.normalize_record(row) for row in records])
        report = mr.render_rewards(summary)
        self.assertIn("魔力奖励", report)
        self.assertIn("100.00", report)

    def test_real_snapshot_matches_audited_numbers(self):
        path = Path(__file__).resolve().parents[1] / "logs/messages_details_all_20261213.json"
        if not path.exists():
            self.skipTest("缺少 2026-12-13 的消息详情快照")
        summary = mr.build_summary(mr.load_records(path))
        self.assertEqual(summary["sites"], 41)
        self.assertEqual(summary["message_count"], 168)
        self.assertEqual(summary["latest_month"], "2026-11")
        latest = {row["site"]: row for row in summary["latest"]}
        self.assertEqual(latest["财神"]["fields"]["claimed"], 8)
        self.assertEqual(latest["太乙"]["fields"]["claimed"], 5)
        self.assertEqual(latest["天枢"]["fields"]["claimed"], 85)
        self.assertEqual(latest["DStudio"]["fields"]["claimed"], 2)
        self.assertEqual(latest["DStudio"]["fields"]["reward_name"], "魔力")
        self.assertAlmostEqual(latest["DStudio"]["fields"]["reward_value"], 6047.21)


if __name__ == "__main__":
    unittest.main()
