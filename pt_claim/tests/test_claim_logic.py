#!/usr/bin/env python3
"""PT 认领模块的纯逻辑单元测试（不访问网络）。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PKG))

import claim_viewclaims
import pt_claim
import summarize_login
import wb_login_check


class ParseResultTests(unittest.TestCase):
    def test_school_success(self):
        self.assertEqual(
            claim_viewclaims.parse_result("<html>添加成功，正在跳转</html>"),
            "claimed",
        )

    def test_already(self):
        self.assertEqual(
            claim_viewclaims.parse_result("<html>您已经认领该种子</html>"),
            "already",
        )

    def test_quota_full(self):
        self.assertEqual(
            claim_viewclaims.parse_result(
                "<html>Error 您无法认领更多种子 "
                "[page created in 0.01 sec with 7 db queries]</html>"
            ),
            "quota",
        )

    def test_cat_confirm_is_not_counted_as_success(self):
        status = claim_viewclaims.parse_result(
            '<script>content: "确定要认领这个种子吗？"</script>'
        )
        self.assertTrue(status.startswith("failed:"))

    def test_json_success(self):
        self.assertEqual(
            claim_viewclaims.parse_result('{"code": 0, "message": "添加成功"}'),
            "claimed",
        )


class LoginClassifyTests(unittest.TestCase):
    def test_logout_link(self):
        self.assertEqual(wb_login_check.classify({"logout": True}), ("ok", True))

    def test_login_form(self):
        self.assertEqual(
            wb_login_check.classify({"loginForm": True}), ("login_required", False)
        )

    def test_cloudflare(self):
        self.assertEqual(
            wb_login_check.classify({"cf": True}), ("cloudflare", False)
        )

    def test_user_badge(self):
        self.assertEqual(
            wb_login_check.classify({"userBadge": "Schalkiii"}),
            ("ok", True),
        )

    def test_login_link_without_user(self):
        self.assertEqual(
            wb_login_check.classify({"loginLink": True}),
            ("login_required", False),
        )

    def test_chinese_welcome(self):
        self.assertEqual(
            wb_login_check.classify({"body": "欢迎回来, Schalkiii [退出]"}),
            ("ok", True),
        )


class SummaryTests(unittest.TestCase):
    def test_login_summary_groups_bad_sites(self):
        text = summarize_login.summarize(
            [
                {"site": "A", "status": "ok", "logged_in": True},
                {"site": "B", "status": "login_required", "logged_in": False},
                {"site": "C", "status": "timeout", "logged_in": False},
            ]
        )
        self.assertIn("共检查 3 站", text)
        self.assertIn("登录有效 1 站", text)
        self.assertIn("**B**：`login_required`", text)
        self.assertIn("**C**：`timeout`", text)


class MiscTests(unittest.TestCase):
    def test_parse_cookie(self):
        self.assertEqual(
            pt_claim.parse_cookie("a=1; b=2=3; bad"),
            {"a": "1", "b": "2=3"},
        )

    def test_parse_json_loose_prefix(self):
        self.assertEqual(
            pt_claim.parse_json_loose('BACKUP_OK {"ret": 0, "msg": "ok"}'),
            {"ret": 0, "msg": "ok"},
        )


if __name__ == "__main__":
    unittest.main()
