#!/usr/bin/env python3
"""检测全部 PT 站的站免情况。

PT 站的「站免」在不同站点有三种常见形态，本脚本统一检测：
1. 限时全站免下载考核：全站 FREE / 全站免费 / 2X Free / 站免至某日，带起止时间
2. 捐赠 / 众筹进度：站免捐赠进度、站免众筹进度（百分比）
3. 站免池：sitefreepool.php 入口，可进一步读取池内余额与进度

只读取站点首页，不做任何写操作（不捐赠、不领奖、不改种子）。
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

import requests
import yaml

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

DEFAULT_SITES = [
    Path(__file__).resolve().parent / "data" / "sites_edge.yaml",  # CookieCloud 每日同步，Cookie 更新鲜
    Path(__file__).resolve().parent / "sites_mp.yaml",
]
DEFAULT_JSON = Path(__file__).resolve().parent / "logs" / "site_free_check.json"
DEFAULT_MD = Path(__file__).resolve().parent / "reports" / "SITE_FREE_CHECK.md"

# 站免 / 全站免费 / 2X Free 等关键词，用于把日期区间与站免语义绑定
FREE_KEYWORD = re.compile(
    r"站免|全站.{0,10}(?:FREE|免费|放血|限免)|2X\s*Free|(?:FREE|免费).{0,6}(?:时间|至|生效|开放)",
    re.IGNORECASE,
)
FREE_BANNER = re.compile(r"全站免费|全站\s*Free|全站\s*FREE|Global\s*freeleech|站免", re.IGNORECASE)
# 首页明确写「生效中」但没有日期区间的横幅（如太乙：全站 Free 生效中）
ACTIVE_NO_END = re.compile(
    r"(?:全站|站免|所有种子).{0,12}(?:FREE|免费|限免).{0,8}生效中|全站免费模式启动",
    re.IGNORECASE,
)
# 部分站点用 JS 倒计时（如 OldToons：promoTime: new Date('2027-01-01T00:00:00+00:00')）
PROMO_TIME = re.compile(r"promoTime\s*:\s*new\s+Date\(\s*['\"]([^'\"]+)['\"]", re.IGNORECASE)
# 登录态判定：已登录标志优先于登录表单，避免「注销」「欢迎回来」被误判为登录页
LOGGED_IN_HINT = re.compile(r"退出|注销|登出|logout|sign\s*out|欢迎回来|控制面板|个人中心", re.IGNORECASE)
LOGIN_FORM_HINT = re.compile(
    r"用户名|密码|Username|Password|login\.php|两步验证|动态验证|验证图片", re.IGNORECASE
)

# 日期时间 token：支持 2026-10-02、2026.10.02、2026年10月2日，可选带时分秒
DATE_TIME = (
    r"(\d{4})[.\-/年](\d{1,2})[.\-/月](\d{1,2})日?"
    r"(?:\s*(\d{1,2})[:：时](\d{1,2})(?:分)?(?:[:：](\d{1,2}))?)?"
)
RANGE_SEP = r"\s*(?:~~|～|~|至|到|[-—])\s*"
DATE_RANGE = re.compile(DATE_TIME + RANGE_SEP + DATE_TIME)

# 「站免至4月16日0时」这类只有结束时间的写法
SINGLE_END = re.compile(r"站免至\s*(\d{1,2})月(\d{1,2})日(?:\s*(\d{1,2})时)?")
# 「站免至4月16日0时」也允许「站免到...」
SINGLE_END_ALT = re.compile(r"站免到\s*(\d{1,2})月(\d{1,2})日(?:\s*(\d{1,2})时)?")

# 捐赠 / 众筹进度百分比
PROGRESS_PATTERNS = [
    re.compile(r"站免捐赠.{0,40}?捐赠进度\s*[：:]\s*([\d.]+)\s*%", re.IGNORECASE | re.DOTALL),
    re.compile(r"站免众筹进度\s*[：:]?\s*([\d.]+)\s*%", re.IGNORECASE),
    re.compile(r"捐赠进度\s*[：:]\s*([\d.]+)\s*%", re.IGNORECASE),
]
POOL_HINT = re.compile(
    r"站免池|sitefreepool\.php|freeleech_pool\.php|magic_pool\.php|global site free pool", re.IGNORECASE
)
POOL_PROGRESS = re.compile(
    r"(?:站免池进度|站免池|全站站免池|魔力池累计进度|全站促销魔力池)[^%<]{0,90}?([\d.]+)\s*%",
    re.IGNORECASE,
)
POOL_DATA_PROGRESS = re.compile(r'data-progress\s*=\s*["\']([\d.]+)["\']', re.IGNORECASE)
POOL_URL_HINT = re.compile(r"(?:freepool|freeleech_pool|magic_pool|sitefree)", re.IGNORECASE)
GOAL_HINT = re.compile(r"全站累计.{0,20}即可开启站免", re.IGNORECASE)


class _TextExtractor(HTMLParser):
    """把 HTML 转为纯文本，跳过 script/style，块级标签后补空格避免词粘连。"""

    SKIP = {"script", "style", "noscript"}
    BLOCK = {"div", "p", "br", "tr", "li", "td", "th", "h1", "h2", "h3", "h4", "table"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.chunks: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip_depth += 1
        elif tag in self.BLOCK:
            self.chunks.append(" ")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip_depth:
            self._skip_depth -= 1
        elif tag in self.BLOCK:
            self.chunks.append(" ")

    def handle_data(self, data):
        if not self._skip_depth:
            self.chunks.append(data)

    def text(self) -> str:
        return re.sub(r"\s+", " ", html.unescape("".join(self.chunks))).strip()


def html_to_text(raw: str) -> str:
    parser = _TextExtractor()
    parser.feed(raw)
    parser.close()
    return parser.text()


def parse_cookie(raw: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in (raw or "").split(";"):
        if "=" in part:
            key, value = part.strip().split("=", 1)
            if key:
                out[key] = value
    return out


def decode_response(resp: requests.Response) -> str:
    """NexusPHP 站点编码混杂 UTF-8 / GBK，按声明编码优先、再回退探测。"""
    raw = resp.content
    enc = resp.encoding
    if not enc or enc.lower() == "iso-8859-1":
        enc = resp.apparent_encoding or "utf-8"
    try:
        return raw.decode(enc, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def _make_dt(y, mo, d, h=0, mi=0, s=0, *, year_hint=None) -> datetime | None:
    try:
        return datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0), int(s or 0))
    except ValueError:
        return None


def _groups(match: re.Match, offset: int) -> tuple[int, ...]:
    return tuple(int(match.group(offset + i) or 0) for i in range(6))


def extract_windows(text: str, now: datetime, days_ahead: int = 60) -> dict:
    """
    从纯文本中找出与站免语义关联的起止时间区间，返回最近的生效中与即将生效项。

    关联策略：日期区间前后 90 字符窗口内出现站免关键词才采信；同时反向从关键词
    附近找区间，避免「日期在前、FREE 在后」的公告漏检（如学校：2026.10.02~~10.07 全站种子FREE）。
    """
    found: list[tuple[datetime, datetime, str]] = []
    seen: set[tuple[datetime, datetime]] = set()

    def accept(start: datetime, end: datetime, snippet: str):
        if end < start or (end - start) > timedelta(days=400):
            return
        key = (start, end)
        if key not in seen:
            seen.add(key)
            found.append((start, end, snippet))

    for m in DATE_RANGE.finditer(text):
        a = _groups(m, 1)
        b = _groups(m, 7)
        start = _make_dt(a[0], a[1], a[2], a[3], a[4], a[5])
        end = _make_dt(b[0], b[1], b[2], b[3], b[4], b[5])
        if not start or not end:
            continue
        ctx = text[max(0, m.start() - 90) : min(len(text), m.end() + 90)]
        if FREE_KEYWORD.search(ctx):
            accept(start, end, re.sub(r"\s+", " ", ctx)[:160])

    # 只有结束时间的写法，如「站免至4月16日0时」
    for pat in (SINGLE_END, SINGLE_END_ALT):
        for m in pat.finditer(text):
            mo, d, h = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
            end = _make_dt(now.year, mo, d, h)
            if end and end < now - timedelta(days=180):
                end = _make_dt(now.year + 1, mo, d, h)
            if end:
                start = end - timedelta(days=30)  # 无明确起点时按 30 天窗口估计
                accept(start, end, text[max(0, m.start() - 50) : m.end() + 50][:160])

    active = [w for w in found if w[0] <= now <= w[1]]
    upcoming = [w for w in found if w[0] > now and w[0] <= now + timedelta(days=days_ahead)]
    expired = [w for w in found if w[1] < now]

    def fmt(win):
        s, e, snippet = win
        return {
            "start": s.strftime("%Y-%m-%d %H:%M"),
            "end": e.strftime("%Y-%m-%d %H:%M"),
            "evidence": snippet,
        }

    return {
        "active": fmt(max(active, key=lambda w: w[1])) if active else None,
        "upcoming": fmt(min(upcoming, key=lambda w: w[0])) if upcoming else None,
        "latest_expired": fmt(max(expired, key=lambda w: w[1])) if expired else None,
    }


def extract_progress(text: str) -> float | None:
    """提取站免捐赠 / 众筹进度百分比；仅采信上下文含「站免」的数字。"""
    values: list[float] = []
    for pat in PROGRESS_PATTERNS:
        for m in pat.finditer(text):
            ctx = text[max(0, m.start() - 30) : min(len(text), m.end() + 30)]
            if "站免" in ctx:
                try:
                    val = float(m.group(1))
                    if 0 <= val <= 100:
                        values.append(val)
                except ValueError:
                    continue
    return max(values) if values else None


def extract_promo_time(raw_html: str, now: datetime) -> datetime | None:
    """提取 JS 倒计时终点（如 OldToons 的 promoTime），转为本地朴素时间。"""
    if not FREE_BANNER.search(raw_html):
        return None
    for m in PROMO_TIME.finditer(raw_html):
        raw = m.group(1).strip()
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            continue
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).astimezone().replace(tzinfo=None)
        if dt > now:
            return dt
    return None


def extract_pool_href(raw_html: str, base_url: str) -> str | None:
    """从首页找站免池入口链接，兼容不同站点的自定义路径。"""
    for m in POOL_HINT.finditer(raw_html):
        window = raw_html[max(0, m.start() - 180) : min(len(raw_html), m.end() + 180)]
        for hm in re.finditer(r"""href\s*=\s*["']([^"']+)["']""", window, re.IGNORECASE):
            href = hm.group(1).strip()
            if href.startswith(("javascript:", "#")):
                continue
            if POOL_URL_HINT.search(href) or "站免池" in window[max(0, hm.start() - 30) : hm.end() + 120]:
                return urljoin(base_url.rstrip("/") + "/", href)
    return None


def extract_pool_progress(raw_html: str, text: str | None = None) -> float | None:
    """从首页或站免池页面提取站免池进度百分比。"""
    text = text if text is not None else html_to_text(raw_html)
    values: list[float] = []
    for candidate in raw_html, text:
        for pat in (POOL_DATA_PROGRESS, POOL_PROGRESS):
            for m in pat.finditer(candidate):
                if pat is POOL_DATA_PROGRESS and not POOL_HINT.search(
                    candidate[max(0, m.start() - 300) : m.end() + 300]
                ):
                    continue
                try:
                    val = float(m.group(1))
                    if 0 <= val <= 100:
                        values.append(val)
                except ValueError:
                    continue
    return max(values) if values else None


def analyze_html(
    raw_html: str, now: datetime | None = None, days_ahead: int = 60, base_url: str = ""
) -> dict:
    """解析首页 HTML，返回站免结构化结果。"""
    now = now or datetime.now()
    text = html_to_text(raw_html)
    windows = extract_windows(text, now, days_ahead)
    pool_href = extract_pool_href(raw_html, base_url) if base_url else None

    # JS 倒计时型站免：仅在未解析到明确日期区间时兜底
    promo_end = extract_promo_time(raw_html, now)
    if promo_end and not windows["active"] and not windows["upcoming"]:
        windows["active"] = {
            "start": "",
            "end": promo_end.strftime("%Y-%m-%d %H:%M"),
            "evidence": "首页 JS 倒计时 promoTime",
        }

    # 「全站 Free 生效中」但无日期：只有完全没有时间线索时才采信，避免把历史公告误判为生效中
    active_no_end = bool(
        not windows["active"] and not windows["upcoming"] and not windows["latest_expired"]
        and ACTIVE_NO_END.search(text)
    )

    return {
        "windows": windows,
        "active_no_end": active_no_end,
        "progress": extract_progress(text),
        "has_pool": bool(POOL_HINT.search(raw_html) or POOL_HINT.search(text) or pool_href),
        "pool_progress": extract_pool_progress(raw_html, text),
        "pool_href": pool_href,
    }


@dataclass
class SiteResult:
    name: str
    url: str
    status: str = "none"  # active / upcoming / progress / pool / none / login_required / error
    error: str = ""
    active_until: str = ""
    upcoming_start: str = ""
    upcoming_end: str = ""
    progress: float | None = None
    has_pool: bool = False
    pool_progress: float | None = None
    evidence: str = ""
    note: str = ""
    fields: dict = field(default_factory=dict)


def load_sites(path: Path, only: set[str], start: int, limit: int) -> list[dict]:
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    sites = [s for s in doc.get("sites", []) if s.get("name")]
    if only:
        sites = [s for s in sites if s["name"] in only]
    if start > 0:
        sites = sites[start - 1 :]
    if limit > 0:
        sites = sites[:limit]
    return sites


def check_site(raw: dict, timeout: int, days_ahead: int, retries: int = 2) -> SiteResult:
    name = str(raw.get("name") or "").strip()
    url = str(raw.get("url") or "").strip().rstrip("/")
    result = SiteResult(name=name, url=url)
    if not url:
        result.status = "error"
        result.error = "缺少 URL"
        return result
    # 站点偶发 502/503/504 或连接抖动时自动重试，避免把临时故障误判成站免消失
    resp = None
    last_err = ""
    for attempt in range(max(0, retries) + 1):
        try:
            resp = requests.get(
                url,
                headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"},
                cookies=parse_cookie(raw.get("cookie")),
                timeout=timeout,
                allow_redirects=True,
            )
            if resp.status_code in (502, 503, 504) and attempt < retries:
                last_err = f"HTTP {resp.status_code}（重试后仍失败）"
                time.sleep(2 * (attempt + 1))
                continue
            break
        except requests.RequestException as exc:
            last_err = f"{type(exc).__name__}: {str(exc)[:120]}"
            if attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            result.status = "error"
            result.error = last_err
            return result

    if resp is None or resp.status_code != 200:
        result.status = "error"
        result.error = f"HTTP {resp.status_code}" if resp is not None else (last_err or "无响应")
        return result

    raw_html = decode_response(resp)
    text = html_to_text(raw_html)
    if LOGIN_FORM_HINT.search(text[:600]) and not LOGGED_IN_HINT.search(text):
        result.status = "login_required"
        result.note = "Cookie 可能失效"
        return result

    info = analyze_html(raw_html, days_ahead=days_ahead, base_url=resp.url)
    win = info["windows"]
    result.progress = info["progress"]
    result.has_pool = info["has_pool"]
    result.pool_progress = info["pool_progress"]
    result.fields = win

    # 首页未给出站免池进度且有明确入口时，补抓一次池页面
    if info["has_pool"] and result.pool_progress is None and info["pool_href"]:
        try:
            pool_resp = requests.get(
                info["pool_href"],
                headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"},
                cookies=parse_cookie(raw.get("cookie")),
                timeout=timeout,
            )
            if pool_resp.status_code == 200:
                result.pool_progress = extract_pool_progress(decode_response(pool_resp))
        except requests.RequestException:
            pass  # 池页面抓取失败不影响首页站免结论

    if win["active"]:
        result.status = "active"
        result.active_until = win["active"]["end"] or "未标明结束时间"
        result.evidence = win["active"]["evidence"]
        result.note = "全站免下载考核生效中"
    elif info["active_no_end"]:
        result.status = "active"
        result.active_until = "未标明结束时间"
        result.note = "全站免生效中（首页未标明结束时间）"
    elif win["upcoming"]:
        result.status = "upcoming"
        result.upcoming_start = win["upcoming"]["start"]
        result.upcoming_end = win["upcoming"]["end"]
        result.evidence = win["upcoming"]["evidence"]
        result.note = f"未来 {days_ahead} 天内将开启站免"
    elif info["progress"] is not None:
        result.status = "progress"
        result.note = "站免捐赠/众筹进度"
    elif info["has_pool"]:
        result.status = "pool"
        result.note = "存在站免池入口"
        if result.pool_progress is not None:
            result.note += f"（当前进度 {result.pool_progress:.2f}%）"
    else:
        result.status = "none"
        if win["latest_expired"]:
            result.note = "最近站免已结束：" + win["latest_expired"]["end"]
        elif GOAL_HINT.search(text):
            result.note = "站免需达成全站投喂目标"
    return result


def render_markdown(results: list[SiteResult], generated: str, source: Path) -> str:
    groups = {
        "active": "当前站免生效中",
        "upcoming": "即将开启站免",
        "progress": "站免捐赠/众筹进度",
        "pool": "存在站免池入口",
        "none": "未发现站免信息",
        "login_required": "登录态失效",
        "error": "访问异常",
    }
    lines = [
        "# PT 站免情况检测报告",
        "",
        f"- 生成时间：{generated}",
        f"- 站点来源：`{source}`（共 {len(results)} 站）",
        "",
        "## 汇总",
        "",
        "| 状态 | 数量 |",
        "| --- | ---: |",
    ]
    for key, title in groups.items():
        n = sum(1 for r in results if r.status == key)
        lines.append(f"| {title} | {n} |")

    for key, title in groups.items():
        sub = [r for r in results if r.status == key]
        if not sub:
            continue
        lines += ["", f"## {title}（{len(sub)}）", "", "| 站点 | 时间 / 进度 | 说明 |", "| --- | --- | --- |"]
        for r in sub:
            if key == "active":
                detail = "生效中（未标明结束时间）" if r.active_until == "未标明结束时间" else f"至 {r.active_until}"
            elif key == "upcoming":
                detail = f"{r.upcoming_start} ~ {r.upcoming_end}"
            elif r.progress is not None:
                detail = f"进度 {r.progress:.2f}%"
            elif r.pool_progress is not None:
                detail = f"站免池进度 {r.pool_progress:.2f}%"
            elif key == "error":
                detail = r.error
            else:
                detail = "—"
            note = r.note or ""
            if r.evidence and key in ("active", "upcoming"):
                note += "（" + r.evidence[:70].replace("|", "/") + "）"
            lines.append(f"| {r.name} | {detail.replace('|', '/')} | {note.replace('|', '/')} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    p = argparse.ArgumentParser(description="检测全部 PT 站的站免情况（只读首页）")
    p.add_argument("--sites", type=Path, default=None, help="站点 YAML 路径；默认优先 sites_edge.yaml")
    p.add_argument("--only", default="", help="仅检测指定站点，逗号分隔")
    p.add_argument("--start", type=int, default=0, help="从第 N 个站点开始（1-based）")
    p.add_argument("--limit", type=int, default=0, help="最多检测 N 个站点")
    p.add_argument("--workers", type=int, default=8, help="并发数，默认 8")
    p.add_argument("--timeout", type=int, default=15, help="单站超时秒数，默认 15")
    p.add_argument("--retries", type=int, default=2, help="遇到 502/503/504 或网络异常时的重试次数，默认 2（设 0 关闭）")
    p.add_argument("--days-ahead", type=int, default=60, help="即将生效判定窗口天数，默认 60")
    p.add_argument("--json", type=Path, default=DEFAULT_JSON, help="输出 JSON 路径")
    p.add_argument("--md", type=Path, default=DEFAULT_MD, help="输出 Markdown 报告路径")
    p.add_argument("--no-push", action="store_true", help="不推送飞书卡片（默认解析到 Webhook 时自动推送）")
    p.add_argument("--feishu-webhook", default="", help="飞书机器人 Webhook；默认读环境变量/config.yaml/data 配置")
    p.add_argument("--feishu-secret", default="", help="飞书机器人签名校验 Secret（可选）")
    args = p.parse_args()

    source = args.sites or next((s for s in DEFAULT_SITES if s.exists()), None)
    if not source or not source.exists():
        print("未找到站点配置文件，请用 --sites 指定")
        return 1

    sites = load_sites(source, {x.strip() for x in args.only.split(",") if x.strip()}, args.start, args.limit)
    print(f"站点来源: {source}，共 {len(sites)} 站，并发 {args.workers}")
    results: list[SiteResult] = []
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(check_site, s, args.timeout, args.days_ahead, args.retries): s["name"] for s in sites}
        for future in as_completed(futures):
            try:
                results.append(future.result())
            except Exception as exc:  # 兜底：单站异常不影响整体
                results.append(SiteResult(name=futures[future], url="", status="error", error=str(exc)[:120]))
    results.sort(key=lambda r: r.name)

    generated = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.md.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(
        json.dumps({"generated": generated, "source": str(source), "results": [asdict(r) for r in results]},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    args.md.write_text(render_markdown(results, generated, source), encoding="utf-8")

    for key, label in (("active", "生效中"), ("upcoming", "即将生效"), ("progress", "捐赠进度"),
                       ("pool", "站免池"), ("none", "无站免"), ("login_required", "登录失效"),
                       ("error", "访问异常")):
        print(f"  {label}: {sum(1 for r in results if r.status == key)}")
    print(f"JSON: {args.json}")
    print(f"报告: {args.md}")

    if not args.no_push:
        try:
            import feishu_notify

            webhook = feishu_notify.resolve_webhook(args.feishu_webhook)
            if webhook:
                scope_parts = []
                if args.only.strip():
                    scope_parts.append(f"仅指定站点 {args.only.strip()[:40]}")
                if args.start > 0 or args.limit > 0:
                    scope_parts.append(f"第 {args.start or 1} 站起")
                    if args.limit > 0:
                        scope_parts.append(f"最多 {args.limit} 站")
                partial_note = "，".join(scope_parts)
                card = feishu_notify.build_site_free_card(
                    results, generated, source.name, partial_note=partial_note
                )
                text = feishu_notify.build_site_free_text(results, generated, partial_note)
                if not feishu_notify.push(webhook, text, card, feishu_notify.resolve_secret(args.feishu_secret)):
                    print("[飞书] 推送未成功（不影响检测结果与退出码）", file=sys.stderr)
            else:
                print("[飞书] 未配置 Webhook，跳过推送（可用 --feishu-webhook 或 data/feishu_webhook.txt 配置）")
        except Exception as exc:  # 推送失败绝不影响脚本退出码
            print(f"[飞书] 推送模块异常已忽略：{type(exc).__name__}: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
