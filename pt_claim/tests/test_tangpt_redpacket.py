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

    def test_load_cookie_from_sites_yaml(self):
        yaml_text = (
            "- name: 别的站\n"
            "  url: https://example.com\n"
            "  cookie: 'a=1'\n"
            "- name: 躺平\n"
            "  enabled: true\n"
            "  url: https://www.tangpt.top\n"
            "  passkey: ''\n"
            "  cookie: c_secure_pass=abc123\n"
            "- name: 龙之家\n"
            "  url: https://www.dragonhd.xyz\n"
            "  cookie: 'b=2'\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sites_edge.yaml"
            path.write_text(yaml_text, encoding="utf-8")
            self.assertEqual(tp.load_cookie_from_sites_yaml(path), "c_secure_pass=abc123")
            missing = Path(tmp) / "missing.yaml"
            self.assertEqual(tp.load_cookie_from_sites_yaml(missing), "")

    def test_has_leading_zero_bits(self):
        self.assertTrue(tp.has_leading_zero_bits("ffff", 0))
        self.assertTrue(tp.has_leading_zero_bits("000f1234", 12))
        self.assertFalse(tp.has_leading_zero_bits("001f1234", 12))
        self.assertTrue(tp.has_leading_zero_bits("003f1234", 10))
        self.assertFalse(tp.has_leading_zero_bits("004f1234", 10))

    def test_solve_pow(self):
        import hashlib

        salt, challenge_id, bits = "salt123", "challenge456", 10
        nonce = tp.solve_pow(salt, challenge_id, bits)
        digest = hashlib.sha256(f"{salt}:{challenge_id}:{nonce}".encode("utf-8")).hexdigest()
        self.assertTrue(tp.has_leading_zero_bits(digest, bits))

    def test_parse_magic_value(self):
        self.assertEqual(tp.parse_magic_value(12345), 12345)
        self.assertEqual(tp.parse_magic_value("12,345"), 12345)
        self.assertEqual(tp.parse_magic_value("12,345.6"), 12345)
        self.assertEqual(tp.parse_magic_value(None), 0)

    def test_classify_site_message(self):
        self.assertEqual(tp.classify_site_message("今天已经领取300个，每天最多领300个"), "daily_limit")
        self.assertEqual(tp.classify_site_message("本人操作，非脚本自动点击"), "human")
        self.assertEqual(tp.classify_site_message("该红包已被抢完"), "skip")
        self.assertEqual(tp.classify_site_message("不能领取自己的红包"), "skip")
        self.assertEqual(tp.classify_site_message("服务器繁忙"), "error")

    def test_run_batch_http_empty(self):
        class FakeClient:
            def latest(self):
                return {"ok": True, "enabled": True, "items": [], "total_packet_count": 0}

        with patch.object(tp, "log"):
            result = tp.run_batch_http(FakeClient(), 5, 2, 3)
        self.assertEqual(result, (0, 0, "empty"))

    def test_run_batch_http_claims_one(self):
        class FakeClient:
            def __init__(self):
                self.latest_calls = 0

            def latest(self):
                self.latest_calls += 1
                if self.latest_calls == 1:
                    return {"ok": True, "enabled": True, "items": [{"id": 101}], "total_packet_count": 1}
                return {"ok": True, "enabled": True, "items": [], "total_packet_count": 0}

            def detail(self, packet_id):
                return {"packet": {"status": "open", "remain_count": 3}, "claimed_by_me": False}

            def claim(self, packet_id):
                return {"ok": True, "magic_amount": 1234}

        with patch.object(tp, "log"), patch.object(tp.time, "sleep"):
            result = tp.run_batch_http(FakeClient(), 5, 2, 3)
        self.assertEqual(result, (1, 1234, "empty"))

    def test_run_batch_http_daily_limit(self):
        class FakeClient:
            def latest(self):
                return {"ok": True, "enabled": True, "items": [{"id": 101}], "total_packet_count": 1}

            def detail(self, packet_id):
                return None

            def claim(self, packet_id):
                return {"ok": False, "message": "今天已经领取300个，每天最多领300个"}

        with patch.object(tp, "log"):
            result = tp.run_batch_http(FakeClient(), 5, 2, 3)
        self.assertEqual(result, (0, 0, "daily_limit"))

    def test_run_batch_http_skips_claimed_by_me(self):
        class FakeClient:
            def __init__(self):
                self.latest_calls = 0

            def latest(self):
                self.latest_calls += 1
                if self.latest_calls == 1:
                    return {"ok": True, "enabled": True, "items": [{"id": 101}], "total_packet_count": 1}
                return {"ok": True, "enabled": True, "items": [], "total_packet_count": 0}

            def detail(self, packet_id):
                return {"packet": {"status": "open", "remain_count": 3}, "claimed_by_me": True}

            def claim(self, packet_id):
                raise AssertionError("claimed_by_me 的红包不应调用领取接口")

        with patch.object(tp, "log"):
            result = tp.run_batch_http(FakeClient(), 5, 2, 3)
        self.assertEqual(result, (0, 0, "stale_banner"))

    def test_refresh_cookie_from_cookiecloud_success(self):
        head = __import__("base64").urlsafe_b64encode(b'{"expires":1798132577}').decode().rstrip("=")
        new_cookie = f"c_secure_pass={head}.sig"
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(tp, "sync_tangpt_cookie", return_value=(new_cookie, "www.tangpt.top", 1)), patch.object(
                tp, "log"
            ) as log_mock:
                result = tp.refresh_cookie_from_cookiecloud(Path(tmp) / "sites.yaml", Path(tmp) / "config.yaml")
        self.assertEqual(result, new_cookie)
        logged = " ".join(str(c.args[0]) for c in log_mock.call_args_list)
        self.assertIn("CookieCloud 同步成功", logged)
        self.assertNotIn(head, logged)

    def test_refresh_cookie_from_cookiecloud_failure_keeps_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(tp, "sync_tangpt_cookie", side_effect=RuntimeError("boom")), patch.object(
                tp, "log"
            ) as log_mock:
                result = tp.refresh_cookie_from_cookiecloud(Path(tmp) / "sites.yaml", Path(tmp) / "config.yaml")
        self.assertEqual(result, "")
        logged = " ".join(str(c.args[0]) for c in log_mock.call_args_list)
        self.assertIn("CookieCloud 同步失败", logged)

    def test_refresh_cookie_from_cookiecloud_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(tp, "sync_tangpt_cookie", return_value=None), patch.object(tp, "log") as log_mock:
                result = tp.refresh_cookie_from_cookiecloud(
                    Path(tmp) / "sites.yaml", Path(tmp) / "config.yaml", log_disabled=True
                )
        self.assertEqual(result, "")
        self.assertIn("CookieCloud 未配置或未启用", " ".join(str(c.args[0]) for c in log_mock.call_args_list))

    def test_tangpt_http_update_cookie(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = tp.TangptHTTP(
                cookie_file=Path(tmp) / "sites.yaml",
                state_path=Path(tmp) / "state.json",
                cookie_str="c_secure_pass=first",
            )
            client.update_cookie("c_secure_pass=second")
            self.assertEqual(client.cookie_str, "c_secure_pass=second")
            self.assertEqual(client.session.headers["Cookie"], "c_secure_pass=second")


if __name__ == "__main__":
    unittest.main()
