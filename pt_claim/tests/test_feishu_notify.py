import base64
import hashlib
import hmac
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import feishu_notify as fn
import site_free_check as sfc


def _result(name, status, **kw):
    r = sfc.SiteResult(name=name, url=f"https://{name}.example.com/", status=status)
    for k, v in kw.items():
        setattr(r, k, v)
    return r


class FeishuNotifyTests(unittest.TestCase):
    def test_gen_sign_matches_hmac_sha256(self):
        ts, secret = "1700000000", "test-secret"
        expected = base64.b64encode(
            hmac.new(f"{ts}\n{secret}".encode("utf-8"), digestmod=hashlib.sha256).digest()
        ).decode("utf-8")
        self.assertEqual(fn.gen_sign(ts, secret), expected)

    def test_resolve_webhook_priority(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = tmp_path / "config.yaml"
            cfg.write_text("feishu:\n  webhook: https://cfg.example/hook\n  secret: cfgsec\n", encoding="utf-8")
            env = {"SITE_FREE_FEISHU_WEBHOOK": "https://env.example/hook", "FEISHU_WEBHOOK": "",
                   "SITE_FREE_FEISHU_SECRET": "", "FEISHU_SECRET": ""}
            with mock.patch.dict("os.environ", env, clear=False):
                self.assertEqual(fn.resolve_webhook("https://cli.example/hook", cfg), "https://cli.example/hook")
                self.assertEqual(fn.resolve_webhook("", cfg), "https://env.example/hook")
                with mock.patch.dict("os.environ", {"SITE_FREE_FEISHU_WEBHOOK": ""}):
                    self.assertEqual(fn.resolve_webhook("", cfg), "https://cfg.example/hook")
                    self.assertEqual(fn.resolve_secret("", cfg), "cfgsec")

    def test_resolve_webhook_fallback_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = tmp_path / "missing_config.yaml"
            data_file = tmp_path / "feishu_webhook.txt"
            fb_file = tmp_path / "tangpt_feishu_webhook.txt"
            data_file.write_text("# comment\nhttps://own.example/hook\n", encoding="utf-8")
            fb_file.write_text("https://fb.example/hook\n", encoding="utf-8")
            env = {"SITE_FREE_FEISHU_WEBHOOK": "", "FEISHU_WEBHOOK": ""}
            with mock.patch.object(fn, "WEBHOOK_FILE", data_file), \
                    mock.patch.object(fn, "FALLBACK_WEBHOOK_FILE", fb_file), \
                    mock.patch.dict("os.environ", env):
                self.assertEqual(fn.resolve_webhook("", cfg), "https://own.example/hook")
                data_file.write_text("", encoding="utf-8")
                self.assertEqual(fn.resolve_webhook("", cfg), "https://fb.example/hook")

    def test_card_active_sorting_and_template(self):
        now = datetime(2026, 12, 29, 12, 0, 0)
        results = [
            _result("晚结束", "active", active_until="2026-12-31 00:00"),
            _result("早结束", "active", active_until="2026-12-29 15:00"),
            _result("无日期", "active", active_until="未标明结束时间"),
            _result("预告站", "upcoming", upcoming_start="2026-12-30 00:00", upcoming_end="2027-01-01 00:00"),
        ]
        card = fn.build_site_free_card(results, "2026-12-29 12:00:00", "sites_edge.yaml", now=now)
        self.assertEqual(card["schema"], "2.0")
        self.assertIn("body", card)
        self.assertNotIn("elements", card.get("root_not_used", {}))
        els = card["body"]["elements"]
        self.assertFalse(any(e["tag"] == "note" for e in els))  # 2.0 不支持 note
        self.assertEqual(card["header"]["template"], "green")
        self.assertIn("生效中 3 站", card["header"]["title"]["content"])
        self.assertTrue(card["config"]["wide_screen_mode"])
        tables = [e["content"] for e in els if e["tag"] == "markdown" and "\n| " in e["content"]]
        self.assertLessEqual(len(tables), 5)
        active_md = next(t for t in tables if "免费截止" in t)
        self.assertLess(active_md.index("早结束"), active_md.index("晚结束"))
        self.assertLess(active_md.index("晚结束"), active_md.index("无日期"))
        self.assertIn("3时0分", active_md)
        self.assertIn("https://早结束.example.com/", active_md)
        # 表格元素内必须全部是表格行（不混入标题/引用，避免整块不渲染）
        for t in tables:
            self.assertTrue(all(line.startswith("|") for line in t.splitlines()), t)

    def test_card_truncation_and_progress_bar(self):
        now = datetime(2026, 12, 29, 12, 0, 0)
        results = [
            _result(f"站{i:02d}|测", "active", active_until="2027-01-01 00:00") for i in range(20)
        ] + [
            _result("池站", "pool", pool_progress=80.3),
            _result("异常站", "error", error="HTTP 521"),
        ]
        card = fn.build_site_free_card(results, "2026-12-29 12:00:00", "test", partial_note="仅指定站点", now=now)
        self.assertIn("仅指定站点", card["header"]["title"]["content"])
        text_all = json.dumps(card, ensure_ascii=False)
        self.assertIn("其余 5 个站免站点详见本地报告", text_all)
        self.assertIn("`████████░░` 80.30%", text_all)
        self.assertIn("HTTP 521", text_all)
        self.assertNotIn("站00|测", text_all)  # 竖线已转义，避免破坏 Markdown 表格

    def test_progress_bar_precision_width_and_cell(self):
        self.assertEqual(fn._progress_bar(100.0), "█" * 10)
        self.assertEqual(fn._progress_bar(0.0), "░" * 10)
        self.assertEqual(fn._progress_bar(-5.0), "░" * 10)
        self.assertEqual(fn._progress_bar(150.0), "█" * 10)
        # 97.93% -> 78/80 格 -> 9 整格 + 6/8（▊）
        self.assertEqual(fn._progress_bar(97.93), "█████████▊")
        self.assertEqual(fn._progress_bar(81.30), "████████▏░")
        self.assertEqual(fn._progress_bar(7.43), "▊░░░░░░░░░")
        self.assertEqual(fn._progress_bar(0.20), "▏░░░░░░░░░")  # 非零小进度保留极细刻度
        for pct in (0, 0.01, 12.3, 33.33, 50, 66.7, 99.99, 100):
            bar = fn._progress_bar(pct)
            self.assertEqual(len(bar), 10, bar)
        cell = fn._progress_cell(97.93)
        self.assertEqual(cell, "`█████████▊` 97.93%")
        # 进度表应为两列（站点 | 进度），不再单列 10 个 emoji
        results = [_result("池站", "pool", pool_progress=61.8)]
        card = fn.build_site_free_card(results, "2026-12-30 01:00:00", "t", now=datetime(2026, 12, 30, 1, 0, 0))
        tables = [e["content"] for e in card["body"]["elements"] if e["tag"] == "markdown" and "| 站点 |" in e["content"]]
        pool_md = next(t for t in tables if "61.80%" in t)
        self.assertTrue(pool_md.splitlines()[0] == "| 站点 | 进度 |")
        self.assertNotIn("🟩", pool_md)
        self.assertNotIn("⬜", pool_md)

    def test_card_blue_when_no_active_or_upcoming(self):
        results = [_result("普通站", "none")]
        card = fn.build_site_free_card(
            results, "2026-12-29 12:00:00", "t", now=datetime(2026, 12, 29, 12, 0, 0)
        )
        self.assertEqual(card["header"]["template"], "blue")

    def test_push_prefers_card_then_falls_back_to_text(self):
        card = {"header": {}, "elements": []}
        with mock.patch.object(fn, "_send_once", return_value=True) as m:
            self.assertTrue(fn.push("https://hook.example/abc", "fallback", card, secret="sec"))
            self.assertEqual(m.call_count, 1)
            payload = m.call_args[0][1]
            self.assertEqual(payload["msg_type"], "interactive")
            self.assertIn("sign", payload)
            self.assertIn("timestamp", payload)

        with mock.patch.object(fn, "_send_once", side_effect=[False, True]) as m:
            self.assertTrue(fn.push("https://hook.example/abc", "fallback", card))
            self.assertEqual(m.call_count, 2)
            self.assertEqual(m.call_args[0][1]["msg_type"], "text")
            self.assertEqual(m.call_args[0][1]["content"]["text"], "fallback")

    def test_push_never_raises_and_masks_webhook(self):
        hook = "https://open.feishu.cn/open-apis/bot/v2/hook/12345678-secret-token"
        self.assertFalse(fn.push("", "x"))
        self.assertFalse(fn.push("http://insecure.example", "x"))
        fake_proc = mock.Mock(returncode=1, stdout="", stderr=f"curl failed for {hook}")
        with mock.patch("subprocess.run", side_effect=lambda *a, **kw: fake_proc), \
                mock.patch.object(fn.requests, "post", side_effect=Exception(f"conn err {hook}")), \
                mock.patch("sys.stderr") as merr:
            self.assertFalse(fn.push(hook, "x"))
            err_text = "".join(str(c.args[0]) for c in merr.write.call_args_list if c.args)
            self.assertNotIn("12345678-secret-token", err_text)
            self.assertIn("***", err_text)


if __name__ == "__main__":
    unittest.main()
