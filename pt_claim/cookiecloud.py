#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CookieCloud 客户端：拉取并解密站点 Cookie，写回唐PT 的 sites_edge.yaml。

算法与 reseedhound-rs 的 cookiecloud.rs 对齐：
- 口令 = md5("{uuid}-{password}") 十六进制前 16 个字符（ASCII 16 字节）
- legacy（CryptoJS 口令模式）：`Salted__` + 8 字节 salt + AES-256-CBC，
  key/iv 用 EVP_BytesToKey(MD5) 派生
- aes-128-cbc-fixed（CookieCloud >= 0.3.0）：AES-128-CBC，key = 16 位口令，IV 全 0
- 不依赖第三方加密库，AES 解密用纯 Python 实现，供 WorkBuddy Python 3.14 直接运行
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlparse

import requests

DEFAULT_CC_URL = "http://127.0.0.1:8082/cookie"
SITE_URL = "https://www.tangpt.top/index.php"

_SBOX = bytes.fromhex(
    "637c777bf26b6fc53001672bfed7ab76"
    "ca82c97dfa5947f0add4a2af9ca472c0"
    "b7fd9326363ff7cc34a5e5f171d83115"
    "04c723c31896059a071280e2eb27b275"
    "09832c1a1b6e5aa0523bd6b329e32f84"
    "53d100ed20fcb15b6acbbe394a4c58cf"
    "d0efaafb434d338545f9027f503c9fa8"
    "51a3408f929d38f5bcb6da2110fff3d2"
    "cd0c13ec5f974417c4a77e3d645d1973"
    "60814fdc222a908846eeb814de5e0bdb"
    "e0323a0a4906245cc2d3ac629195e479"
    "e7c8376d8dd54ea96c56f4ea657aae08"
    "ba78252e1ca6b4c6e8dd741f4bbd8b8a"
    "703eb5664803f60e613557b986c11d9e"
    "e1f8981169d98e949b1e87e9ce5528df"
    "8ca1890dbfe6426841992d0fb054bb16"
)
_INV_SBOX = bytes(_SBOX.index(i) for i in range(256))
_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36, 0x6C, 0xD8, 0xAB, 0x4D)


def _xtime(a: int) -> int:
    return ((a << 1) ^ 0x1B) & 0xFF if a & 0x80 else (a << 1) & 0xFF


def _gmul(a: int, b: int) -> int:
    result = 0
    for _ in range(8):
        if b & 1:
            result ^= a
        a = _xtime(a)
        b >>= 1
    return result


def _expand_key(key: bytes) -> list[bytes]:
    nk = len(key) // 4
    if nk not in (4, 6, 8):
        raise ValueError("AES 密钥长度必须是 16/24/32 字节")
    rounds = {4: 10, 6: 12, 8: 14}[nk]
    words = [list(key[4 * i : 4 * i + 4]) for i in range(nk)]
    for i in range(nk, 4 * (rounds + 1)):
        temp = words[i - 1][:]
        if i % nk == 0:
            temp = temp[1:] + temp[:1]
            temp = [_SBOX[b] for b in temp]
            temp[0] ^= _RCON[i // nk - 1]
        elif nk > 6 and i % nk == 4:
            temp = [_SBOX[b] for b in temp]
        words.append([words[i - nk][j] ^ temp[j] for j in range(4)])
    flat = bytes(b for word in words for b in word)
    return [flat[16 * r : 16 * r + 16] for r in range(rounds + 1)]


_M9 = tuple(_gmul(i, 9) for i in range(256))
_M11 = tuple(_gmul(i, 11) for i in range(256))
_M13 = tuple(_gmul(i, 13) for i in range(256))
_M14 = tuple(_gmul(i, 14) for i in range(256))
_INV_SHIFT_ORDER = tuple(r + 4 * ((c - r) % 4) for c in range(4) for r in range(4))


def _inv_mix_columns(state: list[int]) -> list[int]:
    out = [0] * 16
    for c in range(4):
        base = 4 * c
        a0, a1, a2, a3 = state[base : base + 4]
        out[base] = _M14[a0] ^ _M11[a1] ^ _M13[a2] ^ _M9[a3]
        out[base + 1] = _M9[a0] ^ _M14[a1] ^ _M11[a2] ^ _M13[a3]
        out[base + 2] = _M13[a0] ^ _M9[a1] ^ _M14[a2] ^ _M11[a3]
        out[base + 3] = _M11[a0] ^ _M13[a1] ^ _M9[a2] ^ _M14[a3]
    return out


def _decrypt_block(block: bytes, round_keys: list[bytes]) -> bytes:
    inv_sbox = _INV_SBOX
    order = _INV_SHIFT_ORDER
    last_key = round_keys[-1]
    state = [block[i] ^ last_key[i] for i in range(16)]
    for rnd in range(len(round_keys) - 2, 0, -1):
        state = [inv_sbox[state[i]] for i in order]
        rk = round_keys[rnd]
        state = [state[i] ^ rk[i] for i in range(16)]
        state = _inv_mix_columns(state)
    state = [inv_sbox[state[i]] for i in order]
    first_key = round_keys[0]
    return bytes(state[i] ^ first_key[i] for i in range(16))


def aes_cbc_decrypt(key: bytes, iv: bytes, ciphertext: bytes) -> bytes:
    if len(iv) != 16 or len(ciphertext) == 0 or len(ciphertext) % 16 != 0:
        raise ValueError("AES-CBC 密文或 IV 长度不合法")
    round_keys = _expand_key(key)
    out = bytearray()
    prev = iv
    for offset in range(0, len(ciphertext), 16):
        block = ciphertext[offset : offset + 16]
        plain_block = _decrypt_block(block, round_keys)
        out.extend(a ^ b for a, b in zip(plain_block, prev))
        prev = block
    pad = out[-1]
    if pad < 1 or pad > 16 or out[-pad:] != bytes([pad]) * pad:
        raise ValueError("PKCS7 填充非法（口令错误或密文损坏）")
    return bytes(out[:-pad])


def passphrase_of(uuid: str, password: str) -> str:
    return hashlib.md5(f"{uuid}-{password}".encode("utf-8")).hexdigest()[:16]


def _derive_key_iv(passphrase: str, salt: bytes) -> tuple[bytes, bytes]:
    material = b""
    prev = b""
    while len(material) < 48:
        prev = hashlib.md5(prev + passphrase.encode("ascii") + salt).digest()
        material += prev
    return material[:32], material[32:48]


def decrypt_cookiecloud(encrypted_b64: str, uuid: str, password: str, crypto_type: str = "") -> dict:
    """解密 CookieCloud 返回的 encrypted 字段，返回 cookie_data（域名 -> Cookie 列表）。"""
    try:
        raw = base64.b64decode(encrypted_b64)
    except Exception as exc:
        raise ValueError("CookieCloud 密文不是合法 Base64") from exc
    passphrase = passphrase_of(uuid, password)
    if crypto_type == "aes-128-cbc-fixed":
        plain = aes_cbc_decrypt(passphrase.encode("ascii"), b"\x00" * 16, raw)
    elif crypto_type == "legacy":
        if len(raw) < 32 or raw[:8] != b"Salted__":
            raise ValueError("legacy 密文缺少 Salted__ 头或长度不足")
        key, iv = _derive_key_iv(passphrase, raw[8:16])
        plain = aes_cbc_decrypt(key, iv, raw[16:])
    elif raw[:8] == b"Salted__":
        key, iv = _derive_key_iv(passphrase, raw[8:16])
        plain = aes_cbc_decrypt(key, iv, raw[16:])
    else:
        plain = aes_cbc_decrypt(passphrase.encode("ascii"), b"\x00" * 16, raw)
    try:
        payload = json.loads(plain.decode("utf-8"))
    except Exception as exc:
        raise ValueError("CookieCloud 解密结果不是合法 JSON") from exc
    cookie_data = payload.get("cookie_data") if isinstance(payload, dict) else None
    if not isinstance(cookie_data, dict):
        raise ValueError("CookieCloud 解密结果缺少 cookie_data")
    return cookie_data


def load_cookiecloud_config(path: Path) -> dict | None:
    """从 config.yaml 读取 cookiecloud 段；未配置、禁用或缺 uuid/password 时返回 None。"""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.search(r"(?ms)^cookiecloud:\s*\n((?:[ \t]+.*(?:\n|$))*)", text)
    if not match:
        return None
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        m = re.match(r"\s*([A-Za-z_]+):\s*(.*?)\s*$", line)
        if m:
            fields[m.group(1)] = m.group(2).strip().strip("'\"")
    enabled_raw = fields.get("enable", fields.get("enabled"))
    if enabled_raw is not None and str(enabled_raw).lower() not in ("true", "1", "yes", "on"):
        return None
    uuid_val = fields.get("uuid", "")
    password = fields.get("password", "")
    if not uuid_val or not password:
        return None
    return {
        "url": fields.get("url") or DEFAULT_CC_URL,
        "uuid": uuid_val,
        "password": password,
    }


def fetch_cookie_data(config: dict) -> dict[str, list[dict]]:
    base_url = str(config["url"]).rstrip("/")
    url = f"{base_url}/get/{config['uuid']}"
    try:
        resp = requests.get(url, params={"password": config["password"]}, timeout=20)
    except requests.RequestException as exc:
        raise RuntimeError(f"CookieCloud 请求失败：{type(exc).__name__}: {exc}") from exc
    if resp.status_code != 200:
        raise RuntimeError(f"CookieCloud 请求失败：HTTP {resp.status_code}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise RuntimeError("CookieCloud 返回的不是 JSON") from exc
    encrypted = data.get("encrypted") if isinstance(data, dict) else None
    if not encrypted:
        raise RuntimeError("CookieCloud 返回数据中没有 encrypted 字段")
    raw_map = decrypt_cookiecloud(encrypted, config["uuid"], config["password"], str(data.get("crypto_type") or ""))
    normalized: dict[str, list[dict]] = {}
    for domain, cookies in raw_map.items():
        clean = str(domain).strip().lstrip(".").lower()
        if clean and isinstance(cookies, list):
            normalized[clean] = cookies
    return normalized


def cookies_to_string(cookies: list[dict]) -> str:
    parts = []
    for item in cookies:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        value = str(item.get("value") or "")
        if name and value:
            parts.append(f"{name}={value}")
    return "; ".join(parts)


def match_domain(site_url: str, cookie_domains: dict[str, list[dict]]) -> str | None:
    """逐级后缀 → 精确 host → host 以 Cookie 域结尾，与 reseedhound 的匹配顺序一致。"""
    host = (urlparse(site_url).hostname or "").lower()
    if not host:
        return None
    parts = host.split(".")
    for i in range(1, len(parts)):
        candidate = ".".join(parts[i:])
        if candidate in cookie_domains:
            return candidate
    if host in cookie_domains:
        return host
    for domain in cookie_domains:
        if host.endswith(f".{domain}"):
            return domain
    return None


def update_sites_yaml_cookie(path: Path, cookie_str: str) -> None:
    """把唐PT（url: https://www.tangpt.top）条目的 cookie 字段改成 cookie_str，其余内容不动。"""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    idx = text.find("url: https://www.tangpt.top")
    if idx < 0:
        raise RuntimeError(f"{path} 中找不到唐PT 条目")
    start = text.rfind("- name:", 0, idx)
    if start < 0:
        raise RuntimeError(f"{path} 中唐PT 条目格式异常")
    end = text.find("\n- name:", idx)
    if end < 0:
        end = len(text)
    block = text[start:end]
    pattern = re.compile(r"(?m)^([ \t]*cookie:[ \t]*).*$")
    if pattern.search(block):
        new_block = pattern.sub(lambda m: m.group(1) + cookie_str, block, count=1)
    else:
        url_match = re.search(r"(?m)^([ \t]*)url:[ \t]*https://www\.tangpt\.top[ \t]*$", block)
        if not url_match:
            raise RuntimeError(f"{path} 中唐PT 条目缺少 url 行")
        indent = url_match.group(1)
        insert_at = url_match.end()
        new_block = block[:insert_at] + f"\n{indent}cookie: {cookie_str}" + block[insert_at:]
    path.write_text(text[:start] + new_block + text[end:], encoding="utf-8")


def sync_tangpt_cookie(cookie_file: Path, config_path: Path, site_url: str = SITE_URL) -> tuple[str, str, int] | None:
    """从 CookieCloud 拉取并写回唐PT Cookie。

    返回 (cookie_str, domain, cookie_count)；未配置/禁用 CookieCloud 时返回 None；
    拉取、解密、匹配或写回失败时抛异常。日志由调用方负责，禁止打印 cookie_str。
    """
    config = load_cookiecloud_config(config_path)
    if not config:
        return None
    cookie_domains = fetch_cookie_data(config)
    domain = match_domain(site_url, cookie_domains)
    if not domain:
        raise RuntimeError(f"CookieCloud 中没有匹配 {site_url} 的 Cookie")
    cookies = cookie_domains[domain]
    cookie_str = cookies_to_string(cookies)
    if not cookie_str:
        raise RuntimeError(f"CookieCloud 中 {domain} 的 Cookie 为空")
    update_sites_yaml_cookie(cookie_file, cookie_str)
    return cookie_str, domain, sum(1 for c in cookies if isinstance(c, dict) and c.get("name") and c.get("value"))


def cookie_expires_at(cookie_str: str) -> int:
    """解析唐PT c_secure_pass 自带的 expires（unix 秒）；解析失败返回 0。"""
    match = re.search(r"(?:^|;\s*)c_secure_pass=([^;]+)", str(cookie_str or ""))
    if not match:
        return 0
    token = match.group(1)
    head = token.split(".", 1)[0]
    head += "=" * (-len(head) % 4)
    try:
        raw = base64.urlsafe_b64decode(head).decode("utf-8")
        meta, _ = json.JSONDecoder().raw_decode(raw)
        return int(meta.get("expires") or 0)
    except Exception:
        return 0
