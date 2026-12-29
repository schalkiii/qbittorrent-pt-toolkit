import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import site_free_check as sfc


class SiteFreeCheckTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 27, 12, 0, 0)

    def test_active_window_date_before_keyword(self):
        raw = "<div>2026.12.20~~2026.12.31（12天）全站种子FREE。</div>"
        info = sfc.analyze_html(raw, now=self.now)
        self.assertEqual(info["windows"]["active"]["end"], "2026-12-31 00:00")
        self.assertIsNone(info["windows"]["upcoming"])

    def test_upcoming_2x_free(self):
        raw = "<font>即將生效的全站 [2X Free] 時間：2026-12-30 00:00:00 ~ 2027-01-03 23:59:59</font>"
        info = sfc.analyze_html(raw, now=self.now)
        self.assertIsNone(info["windows"]["active"])
        self.assertEqual(info["windows"]["upcoming"]["start"], "2026-12-30 00:00")
        self.assertEqual(info["windows"]["upcoming"]["end"], "2027-01-03 23:59")

    def test_expired_window_not_active(self):
        raw = "<div>2026.10.02~~2026.10.07（6天）全站种子FREE</div>"
        info = sfc.analyze_html(raw, now=self.now)
        self.assertIsNone(info["windows"]["active"])
        self.assertIsNone(info["windows"]["upcoming"])
        self.assertEqual(info["windows"]["latest_expired"]["end"], "2026-10-07 00:00")

    def test_donation_progress(self):
        raw = "<font>站免捐赠:</font> [<a href='donation.php'>捐赠进度：77.17%</a>]"
        info = sfc.analyze_html(raw, now=self.now)
        self.assertAlmostEqual(info["progress"], 77.17)

    def test_crowdfunding_progress(self):
        raw = "<title>CBG :: PM - Powered by NexusPHP 站免众筹进度 26%</title>"
        info = sfc.analyze_html(raw, now=self.now)
        self.assertAlmostEqual(info["progress"], 26.0)

    def test_ignore_unrelated_progress(self):
        raw = "<div>认证进度：95%</div>"
        info = sfc.analyze_html(raw, now=self.now)
        self.assertIsNone(info["progress"])

    def test_pool_detection(self):
        raw = "<a href='/sitefreepool.php'>站免池</a>"
        info = sfc.analyze_html(raw, now=self.now)
        self.assertTrue(info["has_pool"])

    def test_single_end_phrase(self):
        raw = "<span>站免至12月30日0时，请大家合理安排下载计划</span>"
        info = sfc.analyze_html(raw, now=self.now)
        self.assertEqual(info["windows"]["active"]["end"], "2026-12-30 00:00")

    def test_no_free_info(self):
        raw = "<html><body><h1>欢迎回来</h1><p>版本号 2.16.2</p></body></html>"
        info = sfc.analyze_html(raw, now=self.now)
        self.assertIsNone(info["windows"]["active"])
        self.assertIsNone(info["progress"])
        self.assertFalse(info["has_pool"])

    def test_active_banner_without_date(self):
        raw = "<div>FREE全站 Free 生效中下载不计入下载量 · H&R 照常计算</div>"
        info = sfc.analyze_html(raw, now=self.now)
        self.assertTrue(info["active_no_end"])
        self.assertIsNone(info["windows"]["active"])

    def test_expired_static_banner_not_active(self):
        raw = "<div>全站 [2X Free] 生效中！时间：2025-01-28 00:00:00 ~ 2025-02-05 00:00:00</div>"
        info = sfc.analyze_html(raw, now=self.now)
        self.assertFalse(info["active_no_end"])
        self.assertIsNone(info["windows"]["active"])
        self.assertEqual(info["windows"]["latest_expired"]["end"], "2025-02-05 00:00")

    def test_js_promo_time(self):
        raw = (
            "<strong>全站免费模式启动</strong>"
            "<script>function timer(){return{promoTime:new Date('2027-01-01T00:00:00+00:00').getTime()}}</script>"
        )
        info = sfc.analyze_html(raw, now=self.now)
        self.assertEqual(info["windows"]["active"]["end"], "2027-01-01 08:00")

    def test_pool_progress_in_html(self):
        raw = '<div class="sitewide-free-head-widget" title="全站站免池：已筹（91.14%）" data-progress="91.14">站免池</div>'
        info = sfc.analyze_html(raw, now=self.now)
        self.assertTrue(info["has_pool"])
        self.assertAlmostEqual(info["pool_progress"], 91.14)

    def test_pool_progress_magic_pool(self):
        raw = "<div>全站促销魔力池 魔力池累计进度 当前：0 / 3,000,000 魔力值（0%）</div>"
        self.assertAlmostEqual(sfc.extract_pool_progress(raw), 0.0)

    def test_pool_href_custom_path(self):
        raw = '<a class="qd-side-btn" href="/freeleech_pool.php" title="站免池">站免池</a>'
        info = sfc.analyze_html(raw, now=self.now, base_url="https://example.org/")
        self.assertTrue(info["has_pool"])
        self.assertEqual(info["pool_href"], "https://example.org/freeleech_pool.php")

    def _resp(self, status_code: int, body: str = "") -> sfc.requests.Response:
        r = sfc.requests.Response()
        r.status_code = status_code
        r._content = body.encode("utf-8")
        r.encoding = "utf-8"
        r.url = "https://my.example.com/"
        return r

    def test_check_site_retries_transient_503(self):
        from unittest import mock
        ok_html = '<div>退出</div><div>全站 [Free] 生效中！时间：2026-12-25 08:00:00 ~ 2027-02-28 23:59:59</div>'
        seq = [self._resp(503, "Service Unavailable"), self._resp(200, ok_html)]
        raw_site = {"name": "我的pt", "url": "https://my.example.com", "cookie": ""}
        with mock.patch.object(sfc.requests, "get", side_effect=seq) as mg, \
                mock.patch.object(sfc.time, "sleep", return_value=None):
            res = sfc.check_site(raw_site, timeout=10, days_ahead=60, retries=2)
        self.assertEqual(mg.call_count, 2)
        self.assertEqual(res.status, "active")
        self.assertEqual(res.active_until, "2027-02-28 23:59")

    def test_check_site_persistent_503_marks_error_after_retries(self):
        from unittest import mock
        raw_site = {"name": "测试站", "url": "https://my.example.com", "cookie": ""}
        with mock.patch.object(sfc.requests, "get", return_value=self._resp(503)) as mg, \
                mock.patch.object(sfc.time, "sleep", return_value=None):
            res = sfc.check_site(raw_site, timeout=10, days_ahead=60, retries=1)
        self.assertEqual(mg.call_count, 2)
        self.assertEqual(res.status, "error")
        self.assertEqual(res.error, "HTTP 503")


if __name__ == "__main__":
    unittest.main()
