import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cookiecloud as cc

LEGACY_ENCRYPTED = (
    "U2FsdGVkX18AAQIDBAUGB0sl1GVjoHem33im68mW9X9rFzOhuqyWonlH5GdfltKCPBOh/"
    "60aPXp6I0cGuupqTrciPD0CTvqbJcPgba4efRdajVP+AO2Wep+jSrW8Wgr4rUJaHWfDzg2wqSCnGzy9+i+hhASlghYpVgeChfFQhrjGHVXSC+RmB1UywRhVWR+X"
)
FIXED_ENCRYPTED = (
    "h1T3ZMjcFKj0lVwJifewk+00fXNif9fAMyHqJQryAcrLZAz0qWDA3oFKPWa46skA2FT+B9mAnR3scuqMoDe0rpPwEGLvzdW9OMx8SrtUK8"
    "zrSqLpuxG/33aqfFo18P5WvCeN9HzJ6A/46vLbSzI0aMeOdmo2UC4zuIow1Cfc1FY="
)


class CookieCloudTests(unittest.TestCase):
    def test_passphrase_matches_cookiecloud_spec(self):
        self.assertEqual(cc.passphrase_of("test-uuid", "test-pass"), "e0c4589a68c8b0ec")

    def test_decrypt_legacy_auto_detect(self):
        data = cc.decrypt_cookiecloud(LEGACY_ENCRYPTED, "test-uuid", "test-pass", "")
        self.assertEqual(data["www.tangpt.top"][0]["name"], "c_secure_pass")
        self.assertEqual(data["www.tangpt.top"][0]["value"], "abc123")
        self.assertEqual(data[".hdarea.club"][0]["value"], "42")

    def test_decrypt_fixed_iv(self):
        data = cc.decrypt_cookiecloud(FIXED_ENCRYPTED, "test-uuid", "test-pass", "aes-128-cbc-fixed")
        self.assertEqual(cc.cookies_to_string(data["www.tangpt.top"]), "c_secure_pass=abc123")
        data2 = cc.decrypt_cookiecloud(FIXED_ENCRYPTED, "test-uuid", "test-pass", "")
        self.assertEqual(cc.cookies_to_string(data2["www.tangpt.top"]), "c_secure_pass=abc123")

    def test_decrypt_rejects_wrong_passphrase(self):
        with self.assertRaises(ValueError):
            cc.decrypt_cookiecloud(LEGACY_ENCRYPTED, "test-uuid", "wrong", "legacy")
        with self.assertRaises(ValueError):
            cc.decrypt_cookiecloud(FIXED_ENCRYPTED, "test-uuid", "wrong", "aes-128-cbc-fixed")

    def test_load_cookiecloud_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            path.write_text(
                "cookiecloud:\n  enable: true\n  url: http://127.0.0.1:8082/cookie\n"
                "  uuid: u-1\n  password: p-1\n\njackett:\n  enabled: false\n",
                encoding="utf-8",
            )
            cfg = cc.load_cookiecloud_config(path)
            self.assertEqual(cfg, {"url": "http://127.0.0.1:8082/cookie", "uuid": "u-1", "password": "p-1"})
            path.write_text("cookiecloud:\n  enabled: false\n  uuid: u\n  password: p\n", encoding="utf-8")
            self.assertIsNone(cc.load_cookiecloud_config(path))
            path.write_text("cookiecloud:\n  enabled: true\n  enable: false\n  uuid: u\n  password: p\n", encoding="utf-8")
            self.assertIsNone(cc.load_cookiecloud_config(path))
            path.write_text("downloader:\n  url: http://x\n", encoding="utf-8")
            self.assertIsNone(cc.load_cookiecloud_config(path))

    def test_match_domain(self):
        domains = {"hdarea.club": [], "www.tangpt.top": [], "example.org": []}
        self.assertEqual(cc.match_domain("https://www.tangpt.top/index.php", domains), "www.tangpt.top")
        self.assertEqual(cc.match_domain("https://pt.hdarea.club/torrents", domains), "hdarea.club")
        self.assertEqual(cc.match_domain("https://a.b.example.org/", domains), "example.org")
        self.assertIsNone(cc.match_domain("https://other.net/", domains))
        self.assertIsNone(cc.match_domain("", domains))

    def test_update_sites_yaml_cookie_only_touches_tangpt(self):
        content = (
            "- name: 别的站\n  url: https://example.com\n  cookie: a=1\n"
            "- name: 躺平\n  enabled: true\n  url: https://www.tangpt.top\n  passkey: ''\n  cookie: c_secure_pass=old\n"
            "- name: 龙之家\n  url: https://www.dragonhd.xyz\n  cookie: b=2\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sites_edge.yaml"
            path.write_text(content, encoding="utf-8")
            cc.update_sites_yaml_cookie(path, "c_secure_pass=new; extra=1")
            text = path.read_text(encoding="utf-8")
        self.assertIn("cookie: c_secure_pass=new; extra=1\n", text)
        self.assertIn("- name: 别的站\n  url: https://example.com\n  cookie: a=1\n", text)
        self.assertIn("- name: 龙之家\n  url: https://www.dragonhd.xyz\n  cookie: b=2\n", text)
        self.assertNotIn("c_secure_pass=old", text)

    def test_update_sites_yaml_cookie_inserts_missing_field(self):
        content = "- name: 躺平\n  url: https://www.tangpt.top\n  passkey: ''\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sites_edge.yaml"
            path.write_text(content, encoding="utf-8")
            cc.update_sites_yaml_cookie(path, "c_secure_pass=new")
            text = path.read_text(encoding="utf-8")
        self.assertIn("  url: https://www.tangpt.top\n  cookie: c_secure_pass=new\n", text)

    def test_cookie_expires_at(self):
        head = base64.urlsafe_b64encode(json.dumps({"user_id": "1", "expires": 1798132577}).encode()).decode().rstrip("=")
        self.assertEqual(cc.cookie_expires_at(f"c_secure_pass={head}.signature"), 1798132577)
        self.assertEqual(cc.cookie_expires_at("foo=bar"), 0)
        self.assertEqual(cc.cookie_expires_at("c_secure_pass=not-base64"), 0)

    def test_sync_tangpt_cookie_writes_file(self):
        content = "- name: 躺平\n  url: https://www.tangpt.top\n  cookie: c_secure_pass=old\n"
        fake_cookies = {"www.tangpt.top": [{"name": "c_secure_pass", "value": "new"}]}
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.yaml"
            cfg_path.write_text("cookiecloud:\n  enable: true\n  url: http://cc\n  uuid: u\n  password: p\n", encoding="utf-8")
            sites_path = Path(tmp) / "sites_edge.yaml"
            sites_path.write_text(content, encoding="utf-8")
            with patch.object(cc, "fetch_cookie_data", return_value=fake_cookies):
                result = cc.sync_tangpt_cookie(sites_path, cfg_path)
            self.assertEqual(result, ("c_secure_pass=new", "www.tangpt.top", 1))
            self.assertIn("cookie: c_secure_pass=new", sites_path.read_text(encoding="utf-8"))

    def test_sync_tangpt_cookie_returns_none_when_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.yaml"
            cfg_path.write_text("cookiecloud:\n  enable: false\n  uuid: u\n  password: p\n", encoding="utf-8")
            sites_path = Path(tmp) / "sites_edge.yaml"
            sites_path.write_text("", encoding="utf-8")
            self.assertIsNone(cc.sync_tangpt_cookie(sites_path, cfg_path))


if __name__ == "__main__":
    unittest.main()
