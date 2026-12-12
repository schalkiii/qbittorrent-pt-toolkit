#!/usr/bin/env python3
"""PT 站点「认领种子」自动巡检与批量认领工具。

支持两类站点：
  1) pool    —— 认领池页面（如 Audiences 的 claim.php?act=seeder&seeding），
                页面里有 claim('add','<tid>',...) 按钮，POST claim.php 即可。
  2) nexus   —— NexusPHP/Torrust 认领插件：页头显示「认领: [已用/上限]」，
                在种子详情页 details.php?id=<tid> 里通过 ajax.php addClaim 认领。

站点列表、Cookie、passkey 直接复用 reseedhound 的 deploy/sites.yaml；
做种列表与 .torrent 文件复用 qBittorrent（WebUI API + BT_backup）。

用法：
  # 只看：哪些站有认领功能、配额用了多少、有没有可认领的池子
  python scripts/pt_claim.py survey

  # 只巡检指定站点
  python scripts/pt_claim.py survey --only 青蛙,冬樱,藏宝阁

  # 真正认领（默认每个站最多补 20 个，避免一次点几千个）
  python scripts/pt_claim.py claim --apply --max-claims-per-site 20

  # 演练：把准备认领的清单打出来，但不发写请求
  python scripts/pt_claim.py claim --dry-run

  # 包含 sites.yaml 里 enabled: false 的站点
  python scripts/pt_claim.py survey --all

输出：
  控制台表格 + deploy/logs/claim_report_<时间>.json
"""

from __future__ import annotations

import argparse
import concurrent.futures as futures
import hashlib
import json
import os
import random
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
import yaml

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PKG = Path(__file__).resolve().parent
REPO = PKG.parent
DEFAULT_SITES = PKG / "sites_mp.yaml"
DEFAULT_CONFIG = PKG / "config.yaml"
DEFAULT_QB_URL = os.environ.get("QB_URL", "http://192.168.10.111:9091")
DEFAULT_QB_KEY = os.environ.get("QB_API_KEY", "")
DEFAULT_BT_BACKUP = Path(
    os.environ.get(
        "QB_BT_BACKUP",
        r"C:\CommonTools\qBittorrent_5.3.0_portable\Profile\qBittorrent\data\BT_backup",
    )
)
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36 Edg/140.0.0.0"
)
QUOTA_RE = re.compile(
    r"认领:\s*</font>\s*\[<a href=\"claim\.php\?uid=(\d+)\">(\d+)/(\d+)</a>\]"
)
# 有的模板写成「認領」「认领 163/2000」「[0/200]」，或把配额放在按钮里
QUOTA_LINK_RE = re.compile(
    r"<a[^>]+href=[\"']claim\.php\?uid=(\d+)[\"'][^>]*>(.*?)</a>", re.S | re.I
)
# 有些站只在菜单/用户栏放「认领种子」链接，链接里没有 x/y 配额
CLAIM_UID_ANY_RE = re.compile(r"claim\.php\?uid=(\d+)", re.I)
POOL_ADD_RE = re.compile(r"claim\('add','(\d+)'")
CSRF_META_RE = re.compile(
    r'<meta\s+name="csrf-token"\s+content="([^"]+)"', re.I
)
AUD_CSRF_RE = re.compile(
    r'<meta\s+name="aud-csrf-claim"\s+content="([^"]+)"', re.I
)


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def log(msg: str) -> None:
    print(msg, flush=True)


def parse_cookie(raw: str | None) -> dict[str, str]:
    jar: dict[str, str] = {}
    for part in (raw or "").split(";"):
        if "=" in part:
            key, val = part.split("=", 1)
            key = key.strip()
            if key:
                jar[key] = val.strip()
    return jar


def bdecode(data: bytes) -> Any:
    """最小 bencode 解码器，只用于读 .torrent 的 info.pieces。"""

    def dec(i: int):
        ch = data[i : i + 1]
        if ch == b"i":
            j = data.index(b"e", i)
            return int(data[i + 1 : j]), j + 1
        if ch == b"l":
            i += 1
            items = []
            while data[i : i + 1] != b"e":
                val, i = dec(i)
                items.append(val)
            return items, i + 1
        if ch == b"d":
            i += 1
            obj: dict[bytes, Any] = {}
            while data[i : i + 1] != b"e":
                key, i = dec(i)
                val, i = dec(i)
                obj[key] = val
            return obj, i + 1
        j = data.index(b":", i)
        n = int(data[i:j])
        return data[j + 1 : j + 1 + n], j + 1 + n

    return dec(0)[0]


def pieces_hash_of(torrent_file: Path) -> str | None:
    try:
        info = bdecode(torrent_file.read_bytes()).get(b"info") or {}
        pieces = info.get(b"pieces") or b""
        if not pieces:
            return None
        return hashlib.sha1(pieces).hexdigest()
    except Exception:
        return None


def parse_json_loose(text: str) -> dict[str, Any]:
    """有些站会在 JSON 前打印 BACKUP_OK 之类的前缀，截到第一个 { 再解析。"""
    text = (text or "").strip()
    start = text.find("{")
    if start < 0:
        return {}
    try:
        return json.loads(text[start:])
    except Exception:
        return {}


def site_hosts(url: str) -> set[str]:
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return set()
    bare = host[4:] if host.startswith("www.") else host
    return {host, bare}


# --------------------------------------------------------------------------- #
# qBittorrent 数据源
# --------------------------------------------------------------------------- #
class QB:
    def __init__(self, base: str, api_key: str, bt_backup: Path, cache: Path):
        self.base = base.rstrip("/")
        self.headers = {"Authorization": f"Bearer {api_key}"}
        self.bt_backup = bt_backup
        self.cache = cache

    def _get(self, path: str, **params) -> Any:
        resp = requests.get(
            self.base + path, headers=self.headers, params=params, timeout=120
        )
        resp.raise_for_status()
        return resp.json()

    def seeding(self, refresh: bool = False) -> list[dict[str, Any]]:
        """39k 级别的列表很慢，落盘缓存 10 分钟。"""
        if self.cache.exists() and not refresh:
            age = time.time() - self.cache.stat().st_mtime
            if age < 600:
                return json.loads(self.cache.read_text(encoding="utf-8"))

        rows: list[dict[str, Any]] = []
        offset = 0
        while True:
            batch = self._get(
                "/api/v2/torrents/info",
                filter="seeding",
                limit=2000,
                offset=offset,
                fields="hash,name,tracker,size,seeding_time",
            )
            if not batch:
                break
            for t in batch:
                rows.append(
                    {
                        "hash": t["hash"],
                        "name": t["name"],
                        "tracker": t.get("tracker") or "",
                        "size": t.get("size", 0),
                        "seeding_time": t.get("seeding_time", 0),
                    }
                )
            offset += len(batch)
            if len(batch) < 2000:
                break
        self.cache.parent.mkdir(parents=True, exist_ok=True)
        self.cache.write_text(
            json.dumps(rows, ensure_ascii=False), encoding="utf-8"
        )
        return rows


# --------------------------------------------------------------------------- #
# 站点
# --------------------------------------------------------------------------- #
@dataclass
class Site:
    name: str
    url: str
    passkey: str = ""
    cookie: str = ""
    api_url: str = ""
    enabled: bool = True
    kind: str = ""          # pool / nexus / ""
    logged_in: bool = False
    uid: str = ""
    quota_used: int | None = None
    quota_max: int | None = None
    pool_tids: list[str] = field(default_factory=list)
    note: str = ""
    session: requests.Session | None = None

    @property
    def base(self) -> str:
        return self.url.rstrip("/")

    def session_or_new(self) -> requests.Session:
        if self.session is None:
            sess = requests.Session()
            sess.headers.update(
                {
                    "User-Agent": UA,
                    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                }
            )
            sess.cookies.update(parse_cookie(self.cookie))
            self.session = sess
        return self.session

    def get(self, path: str, timeout: int = 20, **kw) -> requests.Response:
        return self.session_or_new().get(
            self.base + path, timeout=timeout, allow_redirects=True, **kw
        )

    def post(self, path: str, data=None, timeout: int = 25, headers=None):
        return self.session_or_new().post(
            self.base + path, data=data, timeout=timeout, headers=headers or {}
        )


def load_sites(path: Path, include_disabled: bool, only: set[str]) -> list[Site]:
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out: list[Site] = []
    for raw in doc.get("sites", []):
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        if only and name not in only:
            continue
        enabled = bool(raw.get("enabled", False))
        if not include_disabled and not enabled:
            continue
        out.append(
            Site(
                name=name,
                url=str(raw.get("url") or "").strip(),
                passkey=str(raw.get("passkey") or "").strip(),
                cookie=str(raw.get("cookie") or "").strip(),
                api_url=str(raw.get("api_url") or "").strip(),
                enabled=enabled,
            )
        )
    return out


def detect(site: Site, deep: bool = False) -> Site:
    """识别登录状态、认领功能类型与配额。"""
    if not site.url:
        site.note = "没有 url"
        return site

    # 1) 首页：登录状态 + 页头认领配额
    try:
        resp = site.get("/index.php", timeout=20)
        text = resp.text or ""
        uid = re.search(r"userdetails\.php\?id=(\d+)", text)
        site.logged_in = bool(uid) or (
            "logout.php" in text and "login.php" not in text[:3000]
        )
        site.uid = uid.group(1) if uid else ""
        quota = QUOTA_RE.search(text)
        if quota:
            site.uid = quota.group(1)
            site.quota_used = int(quota.group(2))
            site.quota_max = int(quota.group(3))
            site.kind = "nexus"
            site.note = f"配额 {site.quota_used}/{site.quota_max}"
        else:
            for link in QUOTA_LINK_RE.finditer(text):
                body = re.sub(r"<[^>]+>", " ", link.group(2))
                q = re.search(r"(\d+)\s*/\s*(\d+)", body)
                if not q:
                    continue
                site.uid = link.group(1)
                site.quota_used = int(q.group(1))
                site.quota_max = int(q.group(2))
                site.kind = "nexus"
                site.note = f"配额 {site.quota_used}/{site.quota_max}"
                break
        if not site.kind:
            # 只看到 claim.php?uid=xxx，页面没标配额（如 RailgunPT）
            m = CLAIM_UID_ANY_RE.search(text)
            if m:
                site.uid = site.uid or m.group(1)
                site.kind = "claimpage"
                site.note = "有用户认领页（未显示配额）"
        if not site.kind and site.uid:
            # 有的站把「认领种子」放在用户菜单里，首页看不到；直接试用户认领页
            try:
                cp = site.get(f"/claim.php?uid={site.uid}", timeout=20)
                ct = cp.text or ""
                if cp.status_code == 200 and (
                    "用户认领种子详情" in ct or "认领种子" in ct
                ):
                    site.kind = "claimpage"
                    site.note = "有用户认领页（未显示配额）"
            except Exception:
                pass
    except Exception as exc:
        site.note = f"首页失败: {type(exc).__name__}"
        # 首页超时不等于 Cookie 失效，继续试认领专用页

    if not site.logged_in and not site.note.startswith("首页失败"):
        site.note = "Cookie 失效/未登录"
        return site

    # 2) 认领池（Audiences 这类）
    if not site.kind:
        for path in ("/claim.php?act=seeder&seeding", "/claim.php?act=seeder"):
            try:
                resp = site.get(path, timeout=20)
                text = resp.text or ""
                tids = POOL_ADD_RE.findall(text)
                if tids or ("认领" in text and "claim('add'" in text):
                    site.kind = "pool"
                    site.pool_tids = tids
                    site.note = f"认领池 {len(tids)} 个可认领"
                    break
            except Exception:
                continue

    # 2b) viewclaims.php 型（猫站、学校）：没有 addClaim，入口在种子详情页
    if not site.kind:
        try:
            resp = site.get("/viewclaims.php", timeout=20)
            text = resp.text or ""
            if resp.status_code == 200 and (
                "add_torrent_id" in text
                or "取消认领" in text
                or "种子认领" in text
            ):
                site.kind = "viewclaims"
                site.note = "种子认领页 viewclaims.php"
                if "退出" in text or "userdetails.php?id=" in text:
                    site.logged_in = True
        except Exception:
            pass

    if not site.kind:
        site.note = "没有认领入口" if site.logged_in else "Cookie 失效/未登录"

    # 3) 深查：nexus 站点看详情页有没有认领按钮
    if deep and site.kind == "nexus":
        site.note += _probe_details_button(site)
    return site


def _probe_details_button(site: Site) -> str:
    """随便找一个种子详情页，确认 add-claim 按钮是否存在。"""
    try:
        listing = site.get("/torrents.php", timeout=20).text or ""
        ids = [
            x
            for x in re.findall(r"details\.php\?id=(\d+)", listing)
            if x != site.uid
        ]
        if not ids:
            return "；详情页无样本"
        detail = site.get(f"/details.php?id={ids[0]}", timeout=20).text or ""
        if 'id="add-claim"' in detail:
            return "；详情页有认领按钮"
        if 'id="del-claim"' in detail:
            return "；样本已认领"
        return "；详情页无认领按钮"
    except Exception as exc:
        return f"；详情页探测失败 {type(exc).__name__}"


# --------------------------------------------------------------------------- #
# 认领实现
# --------------------------------------------------------------------------- #
def map_tids(site: Site, tids_hashes: dict[str, str]) -> dict[str, str]:
    """pieces_hash -> 站点 torrent_id。"""
    if not site.api_url or not tids_hashes:
        return {}
    out: dict[str, str] = {}
    hashes = list(tids_hashes.keys())
    for i in range(0, len(hashes), 50):
        chunk = hashes[i : i + 50]
        try:
            resp = site.session_or_new().post(
                site.api_url,
                json={"passkey": site.passkey, "pieces_hash": chunk},
                timeout=30,
            )
            data = parse_json_loose(resp.text).get("data") or {}
            for ph, tid in data.items():
                if ph in tids_hashes and tid:
                    out[str(tid)] = tids_hashes[ph]
        except Exception:
            continue
    return out


def claim_pool(site: Site, apply: bool, limit: int, dry: bool) -> dict[str, Any]:
    result = {
        "site": site.name,
        "type": "pool",
        "quota_used": site.quota_used,
        "quota_max": site.quota_max,
        "claimed": 0,
        "already": 0,
        "failed": 0,
        "messages": [],
    }
    tids = site.pool_tids[:limit]
    if not tids:
        result["messages"].append("池子里没有可认领种子")
        return result
    if dry:
        result["messages"].append(f"待认领 {len(tids)} 个: {','.join(tids[:10])}")
        return result
    if not apply:
        result["messages"].append(f"发现 {len(tids)} 个可认领（未加 --apply）")
        return result

    page = site.get("/claim.php?act=seeder&seeding", timeout=25).text or ""
    csrf = ""
    match = AUD_CSRF_RE.search(page)
    if match:
        csrf = match.group(1)

    for tid in tids:
        try:
            # 多数 NexusPHP 认领池是 GET claim.php?act=add&tid=...
            resp = site.get(f"/claim.php?act=add&tid={tid}", timeout=25)
            text = resp.text or ""
            payload = parse_json_loose(text)
            ok = bool(payload.get("res")) or ("认领成功" in text)
            if not payload and not ok:
                # Audiences 这类要 POST + CSRF
                resp = site.post(
                    "/claim.php",
                    data={"act": "add", "tid": tid, "csrf_token": csrf},
                    timeout=25,
                )
                text = resp.text or ""
                payload = parse_json_loose(text)
                ok = bool(payload.get("res")) or ("认领成功" in text)
            if ok:
                result["claimed"] += 1
                result["messages"].append(f"{tid}: 成功")
            elif "已经" in text or "已认领" in text:
                result["already"] += 1
            else:
                result["failed"] += 1
                result["messages"].append(f"{tid}: {text[:80]}")
        except Exception as exc:
            result["failed"] += 1
            result["messages"].append(f"{tid}: {type(exc).__name__}")
        time.sleep(random.uniform(0.3, 0.8))
    return result


def fetch_my_seeding_tids(site: Site, max_pages: int = 40) -> list[str]:
    """NexusPHP 自带「我的做种」列表，直接给出站点内的 torrent_id。

    比 pieces-hash 绕一圈可靠：同一个种子在站点上的 id 直接可见。
    """
    if not site.uid:
        return []
    path = f"/getusertorrentlistajax.php?userid={site.uid}&type=seeding"
    try:
        first = site.get(path, timeout=30).text or ""
    except Exception:
        return []

    match = re.search(r"id=['\"]total_count['\"]>(\d+)", first)
    if not match:
        # 部分站点模板写成「<b>536</b> 条记录」
        match = re.search(r"<b>(\d+)</b>\s*条记录", first)
    total = int(match.group(1)) if match else 0
    pages = max(1, (total + 99) // 100) if total else 1
    pages = min(pages, max_pages)

    seen: list[str] = []
    for page in range(pages):
        text = first if page == 0 else (
            site.get(f"{path}&page={page}", timeout=30).text or ""
        )
        for tid in re.findall(r"details\.php\?id=(\d+)", text):
            if tid != site.uid and tid not in seen:
                seen.append(tid)
    return seen


def claim_nexus(
    site: Site,
    qb: QB,
    apply: bool,
    dry: bool,
    limit: int,
    max_candidates: int,
) -> dict[str, Any]:
    result = {
        "site": site.name,
        "type": "nexus",
        "quota_used": site.quota_used,
        "quota_max": site.quota_max,
        "claimed": 0,
        "already": 0,
        "skipped": 0,
        "failed": 0,
        "messages": [],
    }
    if site.quota_used is not None and site.quota_max is not None:
        if site.quota_used >= site.quota_max:
            result["messages"].append("配额已满")
            return result

    my_tids = fetch_my_seeding_tids(site)
    if my_tids:
        result["source"] = "site"
        result["my_seeding"] = len(my_tids)
        tid_map = {tid: "" for tid in my_tids[:max_candidates]}
    else:
        rows = qb.seeding()
        if site.passkey:
            candidates = [r for r in rows if site.passkey in (r["tracker"] or "")]
        else:
            hosts = site_hosts(site.url)
            candidates = [
                r
                for r in rows
                if any(h in (r["tracker"] or "").lower() for h in hosts)
            ]
        candidates.sort(key=lambda r: (r["size"], r["seeding_time"]), reverse=True)
        candidates = candidates[:max_candidates]
        result["source"] = "qb"
        result["candidates"] = len(candidates)
        if not candidates:
            result["messages"].append("qB 里没有匹配该站 passkey 的做种")
            return result

        # 批量算 pieces_hash，再换站点 torrent_id
        ph_map: dict[str, str] = {}
        for row in candidates:
            ph = pieces_hash_of(qb.bt_backup / f"{row['hash']}.torrent")
            if ph:
                ph_map[ph] = row["name"]
        tid_map = map_tids(site, ph_map)
        result["mapped"] = len(tid_map)
        if not tid_map:
            result["messages"].append("pieces-hash 接口没换到 torrent_id")
            return result

    remaining_slots = None
    if site.quota_used is not None and site.quota_max is not None:
        remaining_slots = site.quota_max - site.quota_used
        limit = min(limit, remaining_slots)

    # 部分站点（如你堡）认领要 CSRF；令牌通常在页头 meta 里
    csrf = ""
    try:
        index_html = site.get("/index.php", timeout=20).text or ""
        match = CSRF_META_RE.search(index_html)
        if match:
            csrf = match.group(1)
    except Exception:
        pass

    planned = 0
    consecutive_fail = 0
    consecutive_full = 0
    for tid, name in tid_map.items():
        if planned >= limit:
            break

        if dry or not apply:
            result["messages"].append(f"待认领 {tid} {name[:40]}")
            planned += 1
            continue

        payload = {"action": "addClaim", "params[torrent_id]": str(tid)}
        headers = {"X-Requested-With": "XMLHttpRequest"}
        if csrf:
            payload["csrf_token"] = csrf
            headers["X-CSRF-TOKEN"] = csrf
        try:
            resp = site.post("/ajax.php", data=payload, headers=headers, timeout=25)
            data = parse_json_loose(resp.text)
            ret = data.get("ret")
            msg = str(data.get("msg") or resp.text or "")[:120]
            if ret == 0:
                result["claimed"] += 1
                planned += 1
                consecutive_fail = 0
                consecutive_full = 0
                result["messages"].append(f"{tid}: 成功")
            elif "已经认领" in msg or "已认领" in msg:
                result["already"] += 1
                consecutive_fail = 0
                consecutive_full = 0
                result["messages"].append(f"{tid}: 已认领")
            elif "上限" in msg:
                # 「认领达到种子数上限」是这颗种子的名额满了，不是个人配额满
                result["skipped"] += 1
                consecutive_full += 1
                consecutive_fail = 0
                result["messages"].append(f"{tid}: 名额已满")
                if consecutive_full >= 10:
                    result["messages"].append("连续 10 颗种子名额已满，停止该站")
                    break
            else:
                result["failed"] += 1
                consecutive_fail += 1
                consecutive_full = 0
                result["messages"].append(f"{tid}: {msg}")
                if consecutive_fail >= 3:
                    result["messages"].append("连续失败 3 次，跳过该站")
                    break
        except Exception as exc:
            result["failed"] += 1
            consecutive_fail += 1
            consecutive_full = 0
            result["messages"].append(f"{tid}: {type(exc).__name__}")
            if consecutive_fail >= 3:
                result["messages"].append("连续失败 3 次，跳过该站")
                break
        time.sleep(random.uniform(0.3, 0.8))
    return result


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def run_survey(sites: list[Site], deep: bool, workers: int) -> list[Site]:
    with futures.ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda s: detect(s, deep=deep), sites))


def run_claims(
    sites: list[Site],
    qb: QB,
    apply: bool,
    dry: bool,
    limit: int,
    max_candidates: int,
    workers: int,
) -> list[dict[str, Any]]:
    jobs = [s for s in sites if s.kind in ("pool", "nexus")]
    results: list[dict[str, Any]] = []

    def work(site: Site) -> dict[str, Any]:
        try:
            before = site.quota_used
            if site.kind == "pool":
                res = claim_pool(site, apply=apply, limit=limit, dry=dry)
            else:
                res = claim_nexus(
                    site,
                    qb,
                    apply=apply,
                    dry=dry,
                    limit=limit,
                    max_candidates=max_candidates,
                )
            # 站点侧复核：认领后重新读个人配额，避免只信脚本自己的 +N
            if apply and site.kind == "nexus" and res.get("claimed", 0) > 0:
                try:
                    probe = detect(site)
                    res["quota_before"] = before
                    res["quota_after"] = probe.quota_used
                    if before is not None and probe.quota_used is not None:
                        res["verified_delta"] = probe.quota_used - before
                except Exception as exc:
                    res["verify_error"] = type(exc).__name__
            return res
        except Exception as exc:
            return {
                "site": site.name,
                "type": site.kind,
                "claimed": 0,
                "messages": [f"异常 {type(exc).__name__}: {exc}"],
            }

    with futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for res in pool.map(work, jobs):
            results.append(res)
            log(
                f"  {res['site']}: +{res.get('claimed', 0)} "
                f"(already {res.get('already', 0)}, failed {res.get('failed', 0)})"
                + (
                    f" 站点复核 +{res['verified_delta']}"
                    if res.get("verified_delta") is not None
                    else ""
                )
            )
    return results


def print_survey(sites: list[Site]) -> None:
    log("")
    log(f"{'站点':<14}{'登录':<5}{'类型':<12}{'配额':<12}{'池子':<6}备注")
    log("-" * 92)
    for s in sorted(sites, key=lambda x: x.name):
        quota = (
            f"{s.quota_used}/{s.quota_max}"
            if s.quota_used is not None
            else "-"
        )
        log(
            f"{s.name:<14}{'Y' if s.logged_in else 'N':<5}"
            f"{(s.kind or '-'):<12}{quota:<12}"
            f"{len(s.pool_tids) if s.pool_tids else '-':<6}{s.note}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="PT 站点认领巡检/批量认领")
    parser.add_argument("command", choices=["survey", "claim"])
    parser.add_argument("--sites", type=Path, default=DEFAULT_SITES)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--only", default="", help="只处理这些站点，逗号分隔")
    parser.add_argument("--all", action="store_true", help="包含 enabled:false")
    parser.add_argument("--deep", action="store_true", help="survey 时抽查详情页按钮")
    parser.add_argument("--apply", action="store_true", help="真正发认领请求")
    parser.add_argument("--dry-run", action="store_true", help="只列计划，不写")
    parser.add_argument("--max-claims-per-site", type=int, default=20)
    parser.add_argument("--max-candidates", type=int, default=80)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--qb-url", default=None)
    parser.add_argument("--qb-key", default=None)
    parser.add_argument("--bt-backup", type=Path, default=None)
    parser.add_argument("--refresh-qb", action="store_true")
    args = parser.parse_args()

    # 本项目的本地配置（已 gitignore）：downloader.url / api_key / bt_backup
    cfg: dict[str, Any] = {}
    if args.config.exists():
        try:
            cfg = yaml.safe_load(args.config.read_text(encoding="utf-8")) or {}
        except Exception as exc:
            log(f"配置读取失败，忽略 {args.config}: {type(exc).__name__}")
    dl = cfg.get("downloader") or cfg.get("qbittorrent") or {}
    qb_url = args.qb_url or str(dl.get("url") or "") or DEFAULT_QB_URL
    if not args.qb_url and not dl.get("url") and dl.get("host"):
        qb_url = f"http://{dl.get('host')}:{dl.get('port', 9091)}"
    qb_key = args.qb_key or str(dl.get("api_key") or "") or DEFAULT_QB_KEY
    qb_backup = args.bt_backup or (
        Path(str(dl["bt_backup"])) if dl.get("bt_backup") else DEFAULT_BT_BACKUP
    )

    only = {x.strip() for x in args.only.split(",") if x.strip()}
    sites = load_sites(args.sites, include_disabled=args.all, only=only)
    if not sites:
        log("没有匹配的站点")
        return 1

    log(f"载入 {len(sites)} 个站点（{args.sites}）")
    sites = run_survey(sites, deep=args.deep, workers=max(1, min(8, args.workers * 2)))
    print_survey(sites)

    report: dict[str, Any] = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "command": args.command,
        "sites": [s.__dict__ | {"session": None} for s in sites],
        "results": [],
    }

    if args.command == "claim":
        if not qb_key:
            log("缺少 qB API key：在 pt_claim/config.yaml 填 downloader.api_key，或设 QB_API_KEY")
            return 2
        cache = PKG / "data" / "qb_seeding.json"
        qb = QB(qb_url, qb_key, qb_backup, cache)
        log("")
        log(
            f"开始认领：apply={args.apply} dry={args.dry_run} "
            f"每站上限={args.max_claims_per_site}"
        )
        results = run_claims(
            sites,
            qb,
            apply=args.apply and not args.dry_run,
            dry=args.dry_run or not args.apply,
            limit=args.max_claims_per_site,
            max_candidates=args.max_candidates,
            workers=max(1, args.workers),
        )
        report["results"] = results
        total = sum(r.get("claimed", 0) for r in results)
        log(f"合计新认领：{total}")

    out_dir = PKG / "logs"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"claim_report_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(
        json.dumps(report, ensure_ascii=False, indent=1, default=str),
        encoding="utf-8",
    )
    log(f"报告已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
