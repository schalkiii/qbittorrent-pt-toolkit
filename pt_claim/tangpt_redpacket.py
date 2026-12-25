#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
唐PT (www.tangpt.top) 红包辅助领取脚本 —— 默认基于 kimi webbridge 的真实浏览器 UI 点击，
另提供 --http 无头模式：从 CookieCloud 自动同步 Cookie（失败时回退 sites_edge.yaml 现有值），
调站点接口并用站点自带的 PoW 降级校验（challenge fallback=1）换校验令牌，不启动浏览器、不依赖 Kimi WebBridge。

设计边界（重要）：
  1. 默认（浏览器）模式不直接调用 /api/redpacket/claim，不构造 X-RedPacket-Token / X-RedPacket-Device，
     不处理 PoW、不模拟 Turnstile，所有校验由站点在真实浏览器内按自身逻辑完成。
     --http 模式会直调领取接口并走 PoW 降级校验（2026-12-21 用户选定），但不代勾人工确认，
     遇到 require_confirm 或要求 Turnstile 时停止本轮并退避。
  2. 站点在检测到「较快的领取行为」时会弹出「本人操作，非脚本自动点击」确认框。
     脚本绝不代为勾选或绕过；守护模式下会退避等待，连续多次仍需人工时自动停止。
  3. 直接导航首页 index.php（顶层文档）。index.php 因 challenges.cloudflare.com 外链脚本
     会使浏览器顶层 load 事件超时，ensure_page() 容忍该超时并直接基于顶层 DOM 触发按钮，
     不再借助 login.php + iframe 包裹。
  4. 「该红包已被抢完」提示层与横幅短暂刷新属于正常竞态，脚本会关闭提示、
     等待按钮恢复后继续；同一红包连续 2 次竞态即重建页面，避免死循环。
  5. 站点 antibot 校验会让领取响应变慢（高峰时段可达 38~48 秒/个）但红包仍会到账。
     轮询窗口 50 秒，结束后再分次补检最长 15 秒；成功判定要求相对点击前状态发生翻转，
     避免横幅刷新竞态下把上轮遗留的 opened/amount 重复计入。补检仍不确认的挂起笔会
     明确标注「可能已入账但未计入」，以站点每日上限提示为最终计数兜底。
  6. 页面加载等待窗口 40 秒：第 15 秒主动刷新页面；第 30 秒调用站点只读接口
     /api/redpacket/latest，若列表为空直接按「无可领取」返回，避免前端横幅挂起
     造成的长串「组件未就绪」。加载故障统一分类、递增退避，连续 2 次重建会话。
  7. 「无可领取」判定须经 confirm_empty 确认：横幅刷新中间态可能短暂呈现
     empty/remaining=0（实测与 pending:true 并存），直接采信会误判已领完并空等
     一个 idle 周期。确认分两层——A 层 pending/hasBannerBtn 一票否决 + 连续 2 次
     采样均空；C 层调用只读接口交叉验证（接口超时/异常时退回 A 层结论）。
  8. 日志按自然日归档；空巡检每 10 轮写一条心跳，避免日志膨胀。
  9. 守护/单次结束时推送飞书卡片（结束原因、时长、轮次、领取统计、每日 300 上限进度条）。
     Webhook 地址独立存放于 pt_claim/data/tangpt_feishu_webhook.txt，不硬编码进脚本、不写入日志；
     推送失败不影响退出码。
  10. 每轮巡检先经只读接口预筛（probe_no_packets）：站点前端自身以 15 秒间隔轮询该接口，
      接口明确无红包（probe=ok/status=200/items=0）时跳过整页重载，节省约 948KB 传输与渲染开销；
      接口超时/异常/非 200 一律回退到原 ensure_page 路径，不影响领取与登录失效检测。

仓库位置：pt_claim/tangpt_redpacket.py；日志在 pt_claim/logs/，Webhook 在 pt_claim/data/。
Windows 计划任务 TangPT_RedPacket_Daily 每天 00:00 调用 pt_claim/tangpt_redpacket_daily.ps1 启动守护。

用法：
  # 单次模式（浏览器）
  python tangpt_redpacket.py --max 20 --min-delay 6 --max-delay 10
  # 单次模式（无头 HTTP）
  python tangpt_redpacket.py --http --max 20 --min-delay 6 --max-delay 10
  # 守护模式（无人值守，持续巡检，新红包出现即领）
  python tangpt_redpacket.py --watch --until 23:59
  python tangpt_redpacket.py --watch --http --until 23:59
  python tangpt_redpacket.py --watch --duration-minutes 420 --idle-interval 180
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sys
import time
import urllib.request
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import requests

try:
    from cookiecloud import cookie_expires_at, sync_tangpt_cookie
except ImportError:  # pragma: no cover - 兼容包内导入
    from .cookiecloud import cookie_expires_at, sync_tangpt_cookie

DAEMON_URL = "http://127.0.0.1:10086/command"
SESSION_NAME = "tangpt-redpacket"
LANDING_PAGE = "https://www.tangpt.top/index.php"
SITE_ORIGIN = "https://www.tangpt.top"
# 仓库内固定位置：日志与 PID 写入 pt_claim/logs/，飞书 Webhook 放在 pt_claim/data/（均已在 .gitignore 排除）
BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "logs"
LOG_PATH = LOG_DIR / "tangpt_redpacket.log"
PID_PATH = LOG_DIR / "tangpt_redpacket.pid"
FEISHU_WEBHOOK_PATH = BASE_DIR / "data" / "tangpt_feishu_webhook.txt"
COOKIE_FILE = BASE_DIR / "data" / "sites_edge.yaml"
COOKIECLOUD_CONFIG_PATH = BASE_DIR / "config.yaml"
HTTP_STATE_PATH = BASE_DIR / "data" / "tangpt_http_state.json"
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
)

# 直接导航 index.php（顶层文档），不再用 iframe 包裹；navigate 的 load 超时由 ensure_page 容忍。

JS_RELOAD_PAGE = r"""(()=>{try{location.reload();return 'reloading';}catch(e){return 'reload-failed';}})()"""

JS_PROBE_LATEST = r"""(async()=>{const p=window.fetch('/api/redpacket/latest',{credentials:'include'}).then(async r=>{const j=await r.json();return {probe:'ok',status:r.status,ok:j.ok,enabled:j.enabled,items:(j.items||[]).length,total:j.total_packet_count};}).catch(e=>({probe:'error',msg:String(e)}));const t=new Promise(res=>setTimeout(()=>res({probe:'timeout'}),8000));return JSON.stringify(await Promise.race([p,t]));})()"""  # noqa: E501

JS_STATE = r"""(()=>{const d=document,w=window;const banner=d.getElementById('redpacket-banner');const anim=d.getElementById('redpacket-open-animation');const amountEl=d.getElementById('redpacket-open-amount');const layers=[...d.querySelectorAll('.layui-layer')].map(e=>(e.innerText||'').replace(/\s+/g,' ').trim());const layerText=layers.join(' | ');const human=!!d.getElementById('redpacket-antibot-confirm')||/本人操作|非脚本自动点击/.test(layerText);const ov=d.getElementById('redpacket-turnstile-overlay');const turnstile=!!(ov&&w.getComputedStyle(ov).visibility!=='hidden'&&parseFloat(w.getComputedStyle(ov).opacity)>0);const opened=!!(anim&&/(^|\s)opened(\s|$)/.test(anim.className));const amount=amountEl?amountEl.innerText.trim():'';const m=banner?banner.innerText.match(/还有\s*(\d+)\s*个待领取/):null;const remaining=m?parseInt(m[1],10):null;const hasBannerBtn=!!d.querySelector('.redpacket-banner-btn');const empty=!!(banner&&/暂无可领取红包|发一个红包/.test(banner.innerText));const err=/失败|已被领完|已领完|稍后再试|过快|频繁|错误|异常/.test(layerText)?layerText.slice(0,200):'';const notice=/已被抢完|抢完|刷新最新|已领过|不能领取自己的/.test(layerText)?layerText.slice(0,200):'';const pending=!!(anim&&/领取中|加载中/.test(anim.innerText||''));const loginForm=!!(d.querySelector('input[name="username"]')||d.querySelector('input[type="password"]'));const dailyLimit=/每天最多领\s*\d+|已经领取\s*\d+\s*个/.test(layerText);return JSON.stringify({human,turnstile,opened,amount,remaining,hasBannerBtn,empty,pending,loginForm,dailyLimit,animClass:anim?anim.className:'',layerText:layerText.slice(0,300),err,notice});})()"""  # noqa: E501

JS_CLICK_BANNER = r"""(()=>{const b=document.querySelector('.redpacket-banner-btn');if(!b)return 'no-btn';const id=b.getAttribute('data-redpacket-view')||'';b.click();return id||'clicked';})()"""  # noqa: E501

JS_CLICK_COVER = r"""(()=>{const c=document.getElementById('redpacket-open-cover');if(!c)return 'no-cover';c.click();return 'clicked';})()"""

JS_CLICK_DONE = r"""(()=>{const b=document.getElementById('redpacket-open-done');if(b)b.click();return 'ok';})()"""

JS_CLOSE_NOTICE = r"""(()=>{const b=document.querySelector('.layui-layer-btn0')||[...document.querySelectorAll('.layui-layer button, .layui-layer a')].find(e=>/确定|知道了|OK|关闭/i.test(e.innerText||''));if(b){b.click();return 'closed';}return 'none';})()"""  # noqa: E501

_LOG_CHECK = {"date": None}


def rotate_log_if_needed() -> None:
    """按自然日归档日志，避免单文件无限增长。"""
    try:
        if not LOG_PATH.exists():
            return
        mtime = datetime.fromtimestamp(LOG_PATH.stat().st_mtime)
        if mtime.date() == datetime.now().date():
            return
        archive = LOG_DIR / f"tangpt_redpacket.{mtime.date().isoformat()}.log"
        LOG_PATH.replace(archive)
    except OSError:
        pass


def log(message: str) -> None:
    today = datetime.now().date()
    if _LOG_CHECK["date"] != today:
        rotate_log_if_needed()
        _LOG_CHECK["date"] = today
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {message}"
    print(line, flush=True)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def wb(action: str, args: dict | None = None, timeout: int = 45) -> dict:
    payload = json.dumps(
        {"action": action, "args": args or {}, "session": SESSION_NAME},
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        DAEMON_URL, data=payload, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        result = json.loads(resp.read().decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError(f"{action} 失败: {result.get('error')}")
    return result.get("data") or {}


def ev(code: str):
    value = wb("evaluate", {"code": code}).get("value")
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def state() -> dict:
    value = ev(JS_STATE)
    return value if isinstance(value, dict) else {"phase": "bad_state", "raw": value}


def parse_amount(text: str) -> int:
    digits = "".join(ch for ch in text if ch.isdigit())
    return int(digits) if digits else 0


def load_daily_progress() -> tuple[int, int]:
    """从当日日志恢复已领取个数与魔力合计，使每日统计跨重启保持连续（全局口径）。"""
    prefix = f"[{datetime.now().strftime('%Y-%m-%d')}"
    pattern = re.compile(r"\| \+([\d,]+) 魔力 \|")
    count, bonus = 0, 0
    try:
        for line in LOG_PATH.read_text(encoding="utf-8").splitlines():
            if not line.startswith(prefix):
                continue
            m = pattern.search(line)
            if m:
                count += 1
                bonus += int(m.group(1).replace(",", ""))
    except OSError:
        pass
    return count, bonus


def human_block(st: dict) -> bool:
    if st.get("human"):
        log("检测到站点人工确认（「本人操作，非脚本自动点击」）。不会代为勾选。")
        return True
    return False


def dismiss_notice(st: dict) -> bool:
    """关闭「该红包已被抢完」等业务提示层；人工确认层绝不触碰。"""
    if st.get("notice") and not st.get("human"):
        log(f"业务提示：{st['notice']} —— 关闭提示并等待刷新。")
        ev(JS_CLOSE_NOTICE)
        time.sleep(1.0)
        return True
    return False


def close_browser_session() -> None:
    """关闭本任务的浏览器标签组，避免达到每日上限后残留标签页。仅用于无需人工介入的收尾。"""
    try:
        result = wb("close_session", {})
    except Exception as exc:
        log(f"关闭浏览器标签失败（不影响退出）：{exc}")
        return
    closed = result.get("closed")
    if closed == 0:
        log("无残留浏览器标签需要关闭")
    elif isinstance(closed, int):
        log(f"已关闭残留浏览器标签 {closed} 个")
    else:
        log("已请求关闭本任务浏览器标签组")


def notify_feishu(
    stop_reason: str,
    started: datetime,
    rounds: int,
    total_claimed: int,
    total_bonus: int,
    daily_claimed: int,
    daily_bonus: int,
) -> None:
    """守护/单次结束时推送飞书卡片（含每日 300 上限进度条）。

    Webhook 地址独立存放在 feishu_webhook.txt（不硬编码进脚本、不写入日志）；
    推送失败只记日志，不影响脚本退出码。
    """
    try:
        webhook = FEISHU_WEBHOOK_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        log("未找到飞书 Webhook 配置文件（feishu_webhook.txt），跳过推送。")
        return
    if not webhook.startswith("https://"):
        log("飞书 Webhook 配置无效（需以 https:// 开头），跳过推送。")
        return

    minutes = (datetime.now() - started).total_seconds() / 60
    reason_meta = {
        "daily_limit": ("green", "✅ 已达每日上限", "站点提示已达每日领取上限"),
        "deadline": ("blue", "⏰ 守护运行截止", "到达设定的截止时间"),
        "human": ("orange", "⚠️ 需人工介入", "连续多轮需要人工验证，守护停止"),
        "login_expired": ("red", "🔴 登录已失效", "站点登录会话失效，需重新登录"),
        "single": ("blue", "ℹ️ 单次领取完成", "单次模式执行完毕"),
    }
    template, title, reason_text = reason_meta.get(
        stop_reason, ("blue", "ℹ️ 守护已停止", stop_reason)
    )

    ratio = min(daily_claimed / 300, 1.0)
    filled = int(round(ratio * 16))
    bar = "█" * filled + "░" * (16 - filled)

    card = {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {"tag": "plain_text", "content": title},
                "template": template,
            },
            "elements": [
                {
                    "tag": "div",
                    "fields": [
                        {
                            "is_short": True,
                            "text": {"tag": "lark_md", "content": f"**结束原因**\n{reason_text}"},
                        },
                        {
                            "is_short": True,
                            "text": {"tag": "lark_md", "content": f"**运行时长**\n{minutes:.1f} 分钟"},
                        },
                        {
                            "is_short": True,
                            "text": {"tag": "lark_md", "content": f"**巡检轮次**\n{rounds} 轮"},
                        },
                        {
                            "is_short": True,
                            "text": {
                                "tag": "lark_md",
                                "content": f"**本守护领取**\n{total_claimed} 个 / +{total_bonus:,} 魔力",
                            },
                        },
                        {
                            "is_short": True,
                            "text": {
                                "tag": "lark_md",
                                "content": f"**今日全局**\n{daily_claimed} 个 / +{daily_bonus:,} 魔力",
                            },
                        },
                        {
                            "is_short": True,
                            "text": {"tag": "lark_md", "content": "**每日上限**\n300 个"},
                        },
                    ],
                },
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": f"**每日进度（{daily_claimed}/300，{ratio * 100:.0f}%）**\n`{bar}`",
                    },
                },
                {
                    "tag": "note",
                    "elements": [
                        {
                            "tag": "plain_text",
                            "content": f"唐PT 红包守护 · {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                        }
                    ],
                },
            ],
        },
    }

    try:
        payload = json.dumps(card, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            webhook, data=payload, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            result = json.loads(resp.read().decode("utf-8"))
        if result.get("code") == 0 or result.get("StatusCode") == 0:
            log("飞书推送成功")
        else:
            log(f"飞书推送返回异常：{json.dumps(result, ensure_ascii=False)[:200]}")
    except Exception as exc:
        # Webhook 地址不落日志
        msg = str(exc).replace(webhook, "***")
        log(f"飞书推送失败（不影响退出）：{type(exc).__name__}: {msg[:200]}")


def confirm_empty(st: dict) -> bool:
    """确认「无可领取」属实，规避横幅刷新中间态导致的误判。

    横幅刷新瞬间可能短暂呈现 empty/remaining=0 的过渡态（实测与 pending:true 并存），
    直接采信会误判为已领完并空等一个 idle 周期。确认分两层：
      A 层：pending（领取中/加载中）或 hasBannerBtn 一票否决 empty；连续 2 次采样（含入参）均为空才算数。
      C 层：调用只读接口 /api/redpacket/latest 交叉验证；接口超时/异常时退回 A 层结论。
    """
    if st.get("pending") or st.get("hasBannerBtn"):
        return False
    time.sleep(1.5)
    second = state()
    if second.get("pending") or second.get("hasBannerBtn"):
        return False
    if not (second.get("empty") or second.get("remaining") == 0):
        return False
    probe = ev(JS_PROBE_LATEST)
    if isinstance(probe, dict) and probe.get("probe") == "ok":
        if probe.get("items", 0) > 0:
            log(f"接口显示仍有 {probe.get('items')} 个可领取，横幅 empty 为过渡态，不判空。")
            return False
        return True
    return True


def probe_no_packets() -> bool:
    """空轮预筛：用站点只读接口判定「无红包」，避免每轮巡检都整页重载。

    该接口即站点前端自身 15 秒轮询的数据源，实时性由站点自身背书。
    仅当接口明确返回 probe=ok / status=200 / items=0 时才返回 True；
    接口超时、异常、非 200、登录失效一律返回 False，由调用方回退到原 ensure_page 路径。
    """
    try:
        probe = ev(JS_PROBE_LATEST)
    except Exception:
        return False
    return (
        isinstance(probe, dict)
        and probe.get("probe") == "ok"
        and probe.get("status") == 200
        and probe.get("items", 0) == 0
    )


class LoginExpiredError(RuntimeError):
    """站点 Cookie 失效。"""


class HumanVerifyRequired(RuntimeError):
    """站点要求本人确认或 Turnstile，无头模式不绕过。"""


def load_cookie_from_sites_yaml(path: Path) -> str:
    """从 sites_edge.yaml 中取唐PT（www.tangpt.top）条目的 Cookie。"""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return ""
    idx = text.find("url: https://www.tangpt.top")
    if idx < 0:
        return ""
    start = text.rfind("- name:", 0, idx)
    end = text.find("\n- name:", idx)
    block = text[start:end if end != -1 else len(text)]
    match = re.search(r"^\s*cookie:\s*(.+)$", block, re.M)
    if not match:
        return ""
    return match.group(1).strip().strip("'\"")


def format_cookie_expiry(cookie_str: str) -> str:
    expires = cookie_expires_at(cookie_str)
    if not expires:
        return "未知"
    return datetime.fromtimestamp(expires).strftime("%Y-%m-%d %H:%M:%S")


def refresh_cookie_from_cookiecloud(cookie_file: Path, config_path: Path, log_disabled: bool = False) -> str:
    """从 CookieCloud 拉取唐PT Cookie 并写回 cookie_file；成功返回新 Cookie，否则返回空字符串。"""
    try:
        result = sync_tangpt_cookie(Path(cookie_file), Path(config_path))
    except Exception as exc:
        log(f"CookieCloud 同步失败（继续使用现有 Cookie）：{type(exc).__name__}: {str(exc)[:160]}")
        return ""
    if result is None:
        if log_disabled:
            log("CookieCloud 未配置或未启用，继续使用 sites_edge.yaml 现有 Cookie。")
        return ""
    cookie_str, domain, count = result
    log(f"CookieCloud 同步成功：躺平 <- {domain}（{count} 条 Cookie，有效期至 {format_cookie_expiry(cookie_str)}）")
    return cookie_str


def has_leading_zero_bits(hex_digest: str, bits: int) -> bool:
    bits = max(int(bits or 0), 0)
    if bits == 0:
        return True
    full_nibbles, remaining = divmod(bits, 4)
    if hex_digest[:full_nibbles] != "0" * full_nibbles:
        return False
    if remaining == 0:
        return True
    return (int(hex_digest[full_nibbles], 16) >> (4 - remaining)) == 0


def solve_pow(salt: str, challenge_id: str, difficulty_bits: int, timeout_seconds: float = 25.0) -> int:
    """按站点前端 redpacket-pow-worker.js 的规则解 PoW：sha256(salt:challenge_id:nonce) 前导零位数达标。"""
    prefix = f"{salt}:{challenge_id}:"
    started = time.monotonic()
    nonce = 0
    while True:
        digest = hashlib.sha256(f"{prefix}{nonce}".encode("utf-8")).hexdigest()
        if has_leading_zero_bits(digest, difficulty_bits):
            return nonce
        nonce += 1
        if nonce % 50000 == 0 and time.monotonic() - started > timeout_seconds:
            raise TimeoutError("PoW 计算超时")


def parse_magic_value(value) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value or "").split(".")[0]
    digits = "".join(ch for ch in text if ch.isdigit())
    return int(digits) if digits else 0


def classify_site_message(message: str) -> str:
    """把站点返回的提示归类：daily_limit / human / skip / error。"""
    text = str(message or "")
    if re.search(r"每天最多领\s*\d+|已经领取\s*\d+\s*个|daily[_ -]?limit", text, re.I):
        return "daily_limit"
    if re.search(r"本人操作|非脚本自动点击|需要.*确认|人工验证", text):
        return "human"
    if re.search(r"已被抢完|抢完|刷新最新|已领过|不能领取自己的|已过期|已领完|不能重复|已经领取过", text):
        return "skip"
    return "error"


class TangptHTTP:
    """无头 HTTP 客户端：Cookie 来自 sites_edge.yaml（可由 CookieCloud 自动更新），PoW 降级校验换取领取令牌。"""

    def __init__(
        self,
        cookie_file: Path = COOKIE_FILE,
        state_path: Path = HTTP_STATE_PATH,
        cookie_str: str | None = None,
    ):
        ck_val = str(cookie_str or "").strip() or load_cookie_from_sites_yaml(Path(cookie_file))
        if not ck_val:
            raise RuntimeError(f"未在 {cookie_file} 中找到唐PT Cookie")
        self.cookie_file = Path(cookie_file)
        self.cookie_str = ck_val
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": DEFAULT_UA,
                "Cookie": ck_val,
                "Referer": LANDING_PAGE,
                "Origin": SITE_ORIGIN,
                "X-Requested-With": "XMLHttpRequest",
                "Accept": "application/json, text/javascript, */*; q=0.01",
            }
        )
        self.state_path = Path(state_path)
        self.state = self._load_state()
        if not self.state.get("device_id"):
            self.state["device_id"] = str(uuid.uuid4())
            self._save_state()

    def update_cookie(self, cookie_str: str) -> None:
        if not cookie_str:
            raise ValueError("Cookie 不能为空")
        self.cookie_str = cookie_str
        self.session.headers["Cookie"] = cookie_str

    def _load_state(self) -> dict:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
        return {}

    def _save_state(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def _request(
        self,
        method: str,
        path: str,
        data: dict | None = None,
        headers: dict | None = None,
        timeout: int = 30,
    ):
        url = SITE_ORIGIN + path
        try:
            resp = self.session.request(
                method, url, data=data, headers=headers or {}, timeout=timeout, allow_redirects=False
            )
        except requests.RequestException as exc:
            raise RuntimeError(f"网络请求失败（{type(exc).__name__}: {exc}）") from exc
        location = resp.headers.get("Location", "")
        if resp.status_code in (301, 302, 303, 307, 308) or "login.php" in location:
            raise LoginExpiredError("登录会话已失效：Cookie 无效或已过期，需要重新导出 sites_edge.yaml")
        try:
            payload = resp.json()
        except ValueError:
            payload = None
        if resp.status_code == 401 or (
            isinstance(payload, dict) and "Unauthenticated" in str(payload.get("msg", ""))
        ):
            raise LoginExpiredError("登录会话已失效：Cookie 无效或已过期，需要重新导出 sites_edge.yaml")
        return resp.status_code, payload, resp.text

    @staticmethod
    def _payload_error(payload, text: str) -> str:
        if isinstance(payload, dict):
            message = payload.get("message") or payload.get("msg")
            if message:
                return str(message)
        return text[:160]

    def latest(self) -> dict:
        status, payload, text = self._request("GET", "/api/redpacket/latest")
        if status != 200 or not isinstance(payload, dict):
            raise RuntimeError(f"latest 接口异常：HTTP {status} {text[:120]}")
        if payload.get("ret") not in (None, 0) or payload.get("ok") is False:
            raise RuntimeError(f"latest 接口返回失败：{self._payload_error(payload, text)}")
        return payload

    def detail(self, packet_id: int) -> dict | None:
        status, payload, _text = self._request("GET", f"/api/redpacket/detail/{packet_id}")
        if status == 200 and isinstance(payload, dict):
            return payload
        return None

    def clear_token(self) -> None:
        for key in ("token", "token_id", "token_expires_at", "token_max_uses", "token_used"):
            self.state.pop(key, None)
        self._save_state()

    def _token_valid(self) -> bool:
        if not self.state.get("token"):
            return False
        expires_at = int(self.state.get("token_expires_at") or 0)
        max_uses = int(self.state.get("token_max_uses") or 0)
        used = int(self.state.get("token_used") or 0)
        if expires_at and time.time() >= expires_at - 5:
            return False
        if max_uses and used >= max_uses:
            return False
        return True

    def ensure_token(self) -> str | None:
        if self._token_valid():
            return self.state["token"]
        self.clear_token()
        device = self.state["device_id"]
        status, payload, text = self._request(
            "POST",
            "/api/redpacket/antibot/challenge",
            data={"fallback": 1},
            headers={"X-RedPacket-Device": device},
        )
        if status != 200 or not isinstance(payload, dict):
            raise RuntimeError(f"antibot challenge 异常：HTTP {status} {text[:120]}")
        if payload.get("ret") not in (None, 0) or payload.get("ok") is False:
            raise RuntimeError(f"antibot challenge 返回失败：{self._payload_error(payload, text)}")
        mode = payload.get("mode")
        if mode == "disabled":
            return None
        if payload.get("require_confirm"):
            raise HumanVerifyRequired("站点要求本人确认（「本人操作，非脚本自动点击」），未自动勾选，停止本轮。")
        if mode != "pow":
            raise HumanVerifyRequired(f"站点要求 {mode} 校验，PoW 降级通道不可用，停止本轮。")
        nonce = solve_pow(payload["salt"], payload["challenge_id"], int(payload.get("difficulty_bits") or 12))
        vstatus, vpayload, vtext = self._request(
            "POST",
            "/api/redpacket/antibot/verify",
            data={"challenge_id": payload["challenge_id"], "mode": "pow", "nonce": nonce, "confirm": 0},
            headers={"X-RedPacket-Device": device},
        )
        if vstatus != 200 or not isinstance(vpayload, dict) or not vpayload.get("token"):
            reason = self._payload_error(vpayload, vtext) if isinstance(vpayload, dict) else vtext[:120]
            raise RuntimeError(f"antibot verify 未通过：HTTP {vstatus} {reason}")
        self.state.update(
            {
                "token": vpayload["token"],
                "token_id": vpayload.get("token_id", ""),
                "token_expires_at": int(vpayload.get("expires_at") or 0),
                "token_max_uses": int(vpayload.get("max_uses") or 0),
                "token_used": 0,
            }
        )
        self._save_state()
        return self.state["token"]

    def claim(self, packet_id: int) -> dict:
        last_message = ""
        for attempt in range(2):
            tok_val = self.ensure_token()
            headers = {"X-RedPacket-Device": self.state["device_id"]}
            if tok_val:
                headers["X-RedPacket-Token"] = tok_val
            status, payload, text = self._request(
                "POST", "/api/redpacket/claim", data={"packet_id": packet_id}, headers=headers, timeout=60
            )
            if status == 428:
                self.clear_token()
                last_message = self._payload_error(payload, text) if isinstance(payload, dict) else text[:120]
                if attempt == 0:
                    continue
                return {"ok": False, "message": last_message or "站点要求重新人机验证"}
            if (
                status == 200
                and isinstance(payload, dict)
                and payload.get("ret") in (None, 0)
                and payload.get("ok") is not False
                and ("magic_amount" in payload or payload.get("ok") is True)
            ):
                if tok_val and int(self.state.get("token_max_uses") or 0):
                    self.state["token_used"] = int(self.state.get("token_used") or 0) + 1
                    if self.state["token_used"] >= int(self.state.get("token_max_uses") or 0):
                        self.clear_token()
                    else:
                        self._save_state()
                return payload
            message = self._payload_error(payload, text) if isinstance(payload, dict) else f"HTTP {status} {text[:120]}"
            return {"ok": False, "message": message, "_status": status}
        return {"ok": False, "message": last_message or "领取失败"}


def ensure_page() -> dict:
    """重建标签页并直接加载 index.php 顶层文档；加载挂起时用站点只读接口判定是否真的无红包。"""
    try:
        wb("navigate", {"url": LANDING_PAGE, "group_title": "唐PT红包领取"})
    except RuntimeError as exc:
        msg = str(exc)
        if "load" in msg or "timeout" in msg.lower():
            log("首页 load 事件超时（challenges.cloudflare.com 外链所致，属预期），继续基于当前 DOM 操作。")
        else:
            raise
    last = state()
    for attempt in range(40):
        if last.get("loginForm"):
            raise RuntimeError("登录会话已失效：页面出现登录表单，需要本人重新登录后再运行")
        if last.get("hasBannerBtn") and last.get("remaining") is not None:
            return last
        if last.get("empty") and confirm_empty(last):
            return last
        if attempt == 15:
            ev(JS_RELOAD_PAGE)
            log("页面加载偏慢，已主动刷新首页")
        if attempt == 30:
            probe = ev(JS_PROBE_LATEST)
            if isinstance(probe, dict) and probe.get("probe") == "ok" and probe.get("items", 0) == 0:
                log("站点红包列表为空（前端横幅未刷新），按「无可领取」处理。")
                return {"empty": True, "remaining": 0, "hasBannerBtn": False}
        time.sleep(1)
        last = state()
    raise RuntimeError("首页红包组件未就绪：40 秒内横幅未渲染")


def run_batch(
    max_claims: int, min_delay: float, max_delay: float, verbose: bool = True
) -> tuple[int, int, str]:
    """执行一轮领取，返回 (成功个数, 魔力值合计, 结束原因)。"""
    # 空轮预筛：接口明确无红包时直接返回，省去约 948KB 的整页重载；接口异常则回退原路径。
    if probe_no_packets():
        if verbose:
            log("巡检：接口预筛无红包，跳过页面重载")
        return 0, 0, "empty"

    st = ensure_page()
    if (st.get("empty") or st.get("remaining") == 0) and confirm_empty(st):
        if verbose:
            log("巡检：暂无可领取红包")
        return 0, 0, "empty"

    if st.get("remaining") is not None:
        log(f"巡检：发现 {st.get('remaining')} 个可领取红包")
    else:
        log("巡检：横幅处于刷新过渡态，继续尝试领取")
    claimed, total, failures = 0, 0, 0
    last_skipped_id, skip_streak = None, 0

    for index in range(1, max_claims + 1):
        st = state()
        if human_block(st):
            return claimed, total, "human"
        if st.get("dailyLimit"):
            ev(JS_CLOSE_NOTICE)
            limit_text = (st.get("layerText") or st.get("notice") or "").strip()
            log(f"站点提示已达每日领取上限：{limit_text[:120]} —— 本轮停止。")
            return claimed, total, "daily_limit"
        if dismiss_notice(st):
            st = state()
            if human_block(st):
                return claimed, total, "human"

        if st.get("turnstile"):
            log("出现可见的 Turnstile 挑战层，等待站点自行完成校验（最多 15 秒）...")
            for _ in range(15):
                time.sleep(1)
                st = state()
                if not st.get("turnstile"):
                    break
            else:
                log("Turnstile 挑战未自动完成，需本人在浏览器中处理。")
                return claimed, total, "human"

        if st.get("empty") or st.get("remaining") == 0:
            if confirm_empty(st):
                log("本轮红包已领完。")
                return claimed, total, "empty"
            # 横幅刷新中间态：不判空，继续走下方按钮恢复/领取流程

        if not st.get("hasBannerBtn"):
            log("横幅刷新中，等待「开红包」按钮恢复...")
            recovered = False
            for _ in range(12):
                time.sleep(1)
                st = state()
                if human_block(st):
                    return claimed, total, "human"
                if st.get("notice"):
                    dismiss_notice(st)
                if st.get("empty") or st.get("remaining") == 0:
                    if confirm_empty(st):
                        log("本轮红包已领完。")
                        return claimed, total, "empty"
                    # 横幅刷新中间态：不判空，继续检查按钮是否恢复
                if st.get("hasBannerBtn"):
                    recovered = True
                    break
            if not recovered:
                log("横幅长时间无按钮，本轮结束。")
                return claimed, total, "stalled"

        # 点击前记录页面状态基线，用于区分「本次新开红包」与「上轮遗留的 opened/amount」
        pre = state()
        pre_opened = bool(pre.get("opened"))
        pre_amount = pre.get("amount") or ""

        packet_id = ev(JS_CLICK_BANNER)
        if packet_id == "no-btn":
            # 按钮在点击瞬间消失（横幅刷新竞态）：不再点击封面，避免把遗留动画误计为成功
            log("横幅按钮在点击瞬间消失（竞态），重建页面刷新后再试。")
            return claimed, total, "stale_banner"
        time.sleep(1.2)
        if human_block(state()):
            return claimed, total, "human"

        ev(JS_CLICK_COVER)
        ok, skipped, detail, stalled = False, False, "", False
        pending_ticks = 0
        for _ in range(50):
            time.sleep(1)
            st = state()
            if st.get("pending"):
                pending_ticks += 1
            if human_block(st):
                return claimed, total, "human"
            if st.get("notice"):
                detail = st["notice"]
                dismiss_notice(st)
                skipped = True
                break
            if st.get("err"):
                detail = st["err"]
                break
            # 必须是点击后新出现的开红包状态，不能是上轮遗留的动画
            if st.get("opened") and st.get("amount"):
                cur_amount = st.get("amount") or ""
                if (not pre_opened and st.get("opened")) or cur_amount != pre_amount:
                    ok = True
                    break
        # 站点 antibot 校验高峰可达 38~48 秒；轮询结束后分次补检（最长 15 秒），
        # 捕获延迟到账，避免把已到账误判为挂起而漏计。
        if not ok and not skipped:
            for _ in range(5):
                time.sleep(3)
                st = state()
                if human_block(st):
                    return claimed, total, "human"
                if st.get("opened") and st.get("amount"):
                    cur_amount = st.get("amount") or ""
                    if (not pre_opened and st.get("opened")) or cur_amount != pre_amount:
                        ok = True
                        break
                if st.get("notice"):
                    detail = st["notice"]
                    break
            if not ok and not detail and pending_ticks >= 6:
                detail = "站点校验挂起（页面持续显示「领取中/加载中」）"
                stalled = True

        if ok:
            value = parse_amount(st["amount"])
            claimed += 1
            total += value
            failures = 0
            last_skipped_id, skip_streak = None, 0
            log(f"第 {index} 个 | 红包 {packet_id} | +{value:,} 魔力 | 累计 +{total:,}")
        elif skipped:
            log(f"第 {index} 个 | 红包 {packet_id} | 跳过（竞态：{detail}）")
            failures = 0
            if packet_id == last_skipped_id:
                skip_streak += 1
            else:
                last_skipped_id, skip_streak = packet_id, 1
            if skip_streak >= 2:
                log("同一红包连续竞态跳过，横幅目标已过期，重建页面刷新。")
                return claimed, total, "stale_banner"
        else:
            failures += 1
            log(f"第 {index} 个 | 红包 {packet_id} | 未确认结果 | {detail or '超时或状态异常'}")
            if stalled:
                log("站点校验挂起（15 秒补检未确认到账，该笔可能已入账但未计入），本轮结束重建页面重试。")
                return claimed, total, "stalled"
            if failures >= 3:
                log("连续 3 次未确认结果，本轮结束以避免异常行为。")
                return claimed, total, "stalled"

        ev(JS_CLICK_DONE)
        time.sleep(random.uniform(min_delay, max_delay))

    return claimed, total, "limit"


def run_batch_http(
    client: TangptHTTP,
    max_claims: int,
    min_delay: float,
    max_delay: float,
    verbose: bool = True,
) -> tuple[int, int, str]:
    """无头模式执行一轮领取，返回 (成功个数, 魔力值合计, 结束原因)。"""
    latest = client.latest()
    if latest.get("enabled") is False:
        if verbose:
            log("巡检：站点红包功能已关闭")
        return 0, 0, "empty"
    items = latest.get("items") or []
    if not items:
        if verbose:
            log("巡检：接口无红包（无头模式）")
        return 0, 0, "empty"
    total_count = latest.get("total_packet_count") or len(items)
    if verbose:
        log(f"巡检：接口发现 {total_count} 个可领取红包（无头模式）")

    queue: list[int] = []
    for item in items:
        try:
            queue.append(int(item.get("id")))
        except (TypeError, ValueError):
            continue
    random.shuffle(queue)
    claimed = 0
    total = 0
    failures = 0
    skipped: set[int] = set()

    for packet_id in queue:
        if claimed >= max_claims:
            return claimed, total, "limit"
        if packet_id in skipped:
            continue

        # 领取前先看详情：已抢完/已停止/本人已领过的直接跳过，不消耗校验令牌
        try:
            detail = client.detail(packet_id)
        except LoginExpiredError:
            raise
        except Exception:
            detail = None
        if isinstance(detail, dict) and isinstance(detail.get("packet"), dict):
            packet = detail["packet"]
            if detail.get("claimed_by_me"):
                log(f"红包 {packet_id} 已经领取过，跳过。")
                skipped.add(packet_id)
                continue
            remain = int(packet.get("remain_count") or 0)
            if packet.get("status") != "open" or remain <= 0:
                log(f"红包 {packet_id} 已被抢完或已结束（状态={packet.get('status')}，剩余={remain}），跳过。")
                skipped.add(packet_id)
                continue

        try:
            result = client.claim(packet_id)
        except HumanVerifyRequired as exc:
            log(str(exc))
            return claimed, total, "human"
        except LoginExpiredError:
            raise
        except Exception as exc:
            message = str(exc)
            kind = classify_site_message(message)
            if kind == "daily_limit":
                log(f"站点提示已达每日领取上限：{message[:120]} —— 本轮停止。")
                return claimed, total, "daily_limit"
            if kind == "human":
                log(f"站点要求本人验证：{message[:120]} —— 本轮停止。")
                return claimed, total, "human"
            failures += 1
            log(f"红包 {packet_id} 领取异常 | {type(exc).__name__}: {message[:120]}")
            if failures >= 3:
                log("连续 3 次领取异常，本轮结束。")
                return claimed, total, "stalled"
            continue

        if result.get("ok") is not False:
            value = parse_magic_value(result.get("magic_amount"))
            claimed += 1
            total += value
            failures = 0
            log(f"第 {claimed} 个 | 红包 {packet_id} | +{value:,} 魔力 | 累计 +{total:,}")
        else:
            message = str(result.get("message") or "未知错误")
            kind = classify_site_message(message)
            if kind == "daily_limit":
                log(f"站点提示已达每日领取上限：{message[:120]} —— 本轮停止。")
                return claimed, total, "daily_limit"
            if kind == "human":
                log(f"站点要求本人验证：{message[:120]} —— 本轮停止。")
                return claimed, total, "human"
            if kind == "skip":
                log(f"红包 {packet_id} 跳过（{message[:100]}）")
                skipped.add(packet_id)
                failures = 0
                continue
            failures += 1
            log(f"红包 {packet_id} 未确认结果 | {message[:120]}")
            if failures >= 3:
                log("连续 3 次未确认结果，本轮结束。")
                return claimed, total, "stalled"
            continue

        time.sleep(random.uniform(min_delay, max_delay))

    if claimed >= max_claims:
        return claimed, total, "limit"
    try:
        again = client.latest()
    except Exception:
        again = {}
    if again.get("items"):
        return claimed, total, "limit"
    if claimed > 0:
        return claimed, total, "empty"
    return claimed, total, "stale_banner"


def parse_deadline(args) -> datetime:
    if args.duration_minutes:
        return datetime.now() + timedelta(minutes=args.duration_minutes)
    hour, minute = (int(x) for x in args.until.split(":"))
    deadline = datetime.now().replace(hour=hour, minute=minute, second=0, microsecond=0)
    if deadline <= datetime.now():
        deadline += timedelta(days=1)
    return deadline


def watch(args, deadline: datetime, http_client: TangptHTTP | None = None) -> int:
    mode = "无头HTTP" if http_client is not None else "浏览器"
    log(
        f"守护启动（模式={mode}）：截止 {deadline.strftime('%Y-%m-%d %H:%M:%S')}，"
        f"空闲巡检 {args.idle_interval}s，挂起退避 {args.stall_cooldown}s，"
        f"人工退避 {args.cooldown}s，单轮上限 {args.batch_max}，日上限预警 {args.daily_warn}（站点每日上限 300）"
    )
    started = datetime.now()
    total_claimed, total_bonus, rounds, consecutive_human = 0, 0, 0, 0
    consecutive_unready, empty_rounds, login_refresh_count = 0, 0, 0
    stop_reason = "deadline"
    if http_client is not None and cookie_expires_at(http_client.cookie_str):
        log(f"当前唐PT Cookie 有效期至 {format_cookie_expiry(http_client.cookie_str)}")
    daily_claimed, daily_bonus = load_daily_progress()
    warned = daily_claimed >= args.daily_warn
    log(
        f"当日全局领取 {daily_claimed} 个 / +{daily_bonus:,} 魔力（站点每日上限 300）"
        + ("，已接近上限，后续空闲巡检降频" if warned else "")
    )

    try:
        while datetime.now() < deadline:
            rounds += 1
            quiet_empty = empty_rounds % 10 != 0
            if http_client is not None and not getattr(args, "no_cookiecloud", False):
                expires = cookie_expires_at(http_client.cookie_str)
                if expires and expires <= time.time() + 600:
                    log(
                        f"唐PT Cookie 有效期至 {format_cookie_expiry(http_client.cookie_str)}，"
                        "即将过期，尝试从 CookieCloud 自动更新。"
                    )
                    fresh_ck = refresh_cookie_from_cookiecloud(
                        Path(args.cookie_file), Path(args.cookiecloud_config)
                    )
                    if fresh_ck:
                        http_client.update_cookie(fresh_ck)
            try:
                if http_client is not None:
                    claimed, bonus, reason = run_batch_http(
                        http_client,
                        args.batch_max,
                        args.min_delay,
                        args.max_delay,
                        verbose=not quiet_empty,
                    )
                else:
                    wb("list_tabs", {})
                    claimed, bonus, reason = run_batch(
                        args.batch_max, args.min_delay, args.max_delay, verbose=not quiet_empty
                    )
                total_claimed += claimed
                total_bonus += bonus
                daily_claimed += claimed
                daily_bonus += bonus
                consecutive_unready = 0
                login_refresh_count = 0

                if reason == "empty":
                    empty_rounds += 1
                else:
                    empty_rounds = 0

                if not warned and daily_claimed >= args.daily_warn:
                    warned = True
                    log(
                        f"当日累计 {daily_claimed} 个，接近站点 300 上限；"
                        "后续空闲巡检降频，站点明确拒绝时自动停止。"
                    )

                if reason != "empty" or empty_rounds % 10 == 0:
                    heartbeat = "（空闲心跳：守护正常）" if reason == "empty" else ""
                    log(
                        f"巡检轮次 {rounds}{heartbeat}：本轮 {claimed} 个 / +{bonus:,}；"
                        f"今日全局 {daily_claimed} 个 / +{daily_bonus:,}；状态={reason}"
                    )

                if reason == "daily_limit":
                    log("今日领取已达每日上限（站点提示），守护停止。明日 0 点重置后可重新启动。")
                    if http_client is None:
                        close_browser_session()
                    stop_reason = "daily_limit"
                    break

                if reason == "human":
                    consecutive_human += 1
                    if consecutive_human >= 3:
                        log("连续 3 轮需要本人验证，守护停止。请本人在浏览器中完成确认。")
                        stop_reason = "human"
                        break
                    wait = args.cooldown
                else:
                    consecutive_human = 0
                    base = args.idle_interval * 2 if warned else args.idle_interval
                    wait = {
                        "empty": base,
                        "stalled": args.stall_cooldown,
                        "limit": 20,
                        "stale_banner": 10,
                    }.get(reason, 60)
            except Exception as exc:
                msg = str(exc)
                if "登录会话已失效" in msg:
                    refreshed = ""
                    if (
                        http_client is not None
                        and not getattr(args, "no_cookiecloud", False)
                        and login_refresh_count < 3
                    ):
                        log("站点登录状态已失效，尝试从 CookieCloud 自动更新 Cookie。")
                        refreshed = refresh_cookie_from_cookiecloud(
                            Path(args.cookie_file), Path(args.cookiecloud_config)
                        )
                    if refreshed:
                        http_client.update_cookie(refreshed)
                        login_refresh_count += 1
                        wait = 10
                        log("Cookie 已从 CookieCloud 更新，10 秒后重试。")
                    else:
                        log("守护停止：站点登录状态已失效，请更新 Cookie 或重新登录后重启守护。")
                        stop_reason = "login_expired"
                        break
                else:
                    load_fault = any(
                        key in msg
                        for key in ("组件未就绪", "page load timeout", "TimeoutError", "HTTP Error 502", "网络请求失败", "接口异常")
                    )
                    if load_fault:
                        consecutive_unready += 1
                        wait = min(60 * (2 ** min(consecutive_unready - 1, 2)), 180)
                        log(f"页面加载故障（第 {consecutive_unready} 次，{wait}s 后重试）：{msg[:120]}")
                        if consecutive_unready == 2 and http_client is None:
                            log("连续 2 次加载故障，重建浏览器会话以清除卡死标签页。")
                            try:
                                wb("close_session", {})
                            except Exception:
                                pass
                        if consecutive_unready >= 8:
                            log("加载故障持续，可能为站点或代理侧抖动，继续低频重试。")
                    else:
                        consecutive_unready = 0
                        log(f"巡检异常：{type(exc).__name__}: {exc}（60 秒后重试）")
                        wait = 60

            remaining_seconds = (deadline - datetime.now()).total_seconds()
            if remaining_seconds <= 0:
                break
            time.sleep(min(wait, remaining_seconds))
    finally:
        try:
            PID_PATH.unlink(missing_ok=True)
        except OSError:
            pass

    minutes = (datetime.now() - started).total_seconds() / 60
    log(
        f"守护结束：运行 {minutes:.1f} 分钟，巡检 {rounds} 轮；"
        f"今日全局领取 {daily_claimed} 个红包 / +{daily_bonus:,} 魔力值"
        f"（本守护运行期 {total_claimed} 个 / +{total_bonus:,}）。"
    )
    notify_feishu(stop_reason, started, rounds, total_claimed, total_bonus, daily_claimed, daily_bonus)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="唐PT 红包辅助领取（真实浏览器 UI 点击 / 无头 HTTP）")
    parser.add_argument("--max", type=int, default=12, help="单次模式最多领取个数（默认 12）")
    parser.add_argument("--min-delay", type=float, default=6.0, help="每个红包最小间隔秒数")
    parser.add_argument("--max-delay", type=float, default=10.0, help="每个红包最大间隔秒数")
    parser.add_argument("--watch", action="store_true", help="守护模式：持续巡检直到截止时间")
    parser.add_argument("--until", default="09:00", help="守护截止时刻 HH:MM（默认次日/今日 09:00）")
    parser.add_argument("--duration-minutes", type=int, default=0, help="守护持续分钟数（优先于 --until）")
    parser.add_argument("--idle-interval", type=int, default=180, help="无可领取红包时的巡检间隔秒数")
    parser.add_argument("--cooldown", type=int, default=900, help="需人工验证时的退避秒数")
    parser.add_argument("--stall-cooldown", type=int, default=45, help="校验挂起后重建页面的退避秒数")
    parser.add_argument("--batch-max", type=int, default=20, help="守护模式单轮最多领取个数")
    parser.add_argument("--daily-warn", type=int, default=280, help="当日领取数预警阈值（站点上限 300）")
    parser.add_argument("--http", action="store_true", help="无头模式：用 Cookie 直调站点接口并走 PoW 降级校验，不启动浏览器")
    parser.add_argument(
        "--cookie-file",
        default=str(COOKIE_FILE),
        help="无头模式读取的 Cookie 文件（默认 pt_claim/data/sites_edge.yaml）",
    )
    parser.add_argument(
        "--cookiecloud-config",
        default=str(COOKIECLOUD_CONFIG_PATH),
        help="CookieCloud 配置路径（默认 pt_claim/config.yaml 的 cookiecloud 段）",
    )
    parser.add_argument(
        "--no-cookiecloud",
        action="store_true",
        help="无头模式禁用 CookieCloud 自动同步，只用 --cookie-file 现有 Cookie",
    )
    args = parser.parse_args()

    if args.min_delay < 2 or args.max_delay < args.min_delay:
        log("间隔参数不合理：--min-delay 至少 2 秒，且 --max-delay 不得小于 --min-delay。")
        return 1

    http_client = None
    if args.http:
        cookie_file = Path(args.cookie_file)
        if not args.no_cookiecloud:
            refresh_cookie_from_cookiecloud(cookie_file, Path(args.cookiecloud_config), log_disabled=True)
        try:
            http_client = TangptHTTP(cookie_file)
        except Exception as exc:
            log(f"无头模式初始化失败：{exc}")
            return 1

    if args.watch:
        deadline = parse_deadline(args)
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            PID_PATH.write_text(str(os.getpid()), encoding="utf-8")
        except OSError:
            pass
        return watch(args, deadline, http_client)

    mode = "无头HTTP" if http_client is not None else "浏览器"
    log(f"单次模式启动（{mode}）：最多领取 {args.max} 个，间隔 {args.min_delay}~{args.max_delay} 秒")
    started = datetime.now()
    if http_client is not None:
        try:
            try:
                claimed, total, reason = run_batch_http(http_client, args.max, args.min_delay, args.max_delay)
            except LoginExpiredError:
                if args.no_cookiecloud:
                    raise
                log("站点登录状态已失效，尝试从 CookieCloud 自动更新 Cookie。")
                fresh_ck = refresh_cookie_from_cookiecloud(
                    Path(args.cookie_file), Path(args.cookiecloud_config)
                )
                if not fresh_ck:
                    raise
                http_client.update_cookie(fresh_ck)
                claimed, total, reason = run_batch_http(http_client, args.max, args.min_delay, args.max_delay)
        except Exception as exc:
            log(f"结束：{type(exc).__name__}: {exc}")
            return 1
        daily_claimed, daily_bonus = load_daily_progress()
        log(f"结束：成功 {claimed} 个，合计 +{total:,} 魔力值（状态={reason}）。")
        notify_feishu("single", started, 1, claimed, total, daily_claimed, daily_bonus)
        return 0

    try:
        wb("list_tabs", {})
    except Exception as exc:
        log(f"kimi webbridge 不可用：{exc}")
        log("请先确认 daemon 运行且浏览器扩展已连接：~/.kimi-webbridge/bin/kimi-webbridge status")
        return 1

    claimed, total, reason = run_batch(args.max, args.min_delay, args.max_delay)
    daily_claimed, daily_bonus = load_daily_progress()
    if reason == "daily_limit":
        close_browser_session()
        log(f"结束：成功 {claimed} 个，合计 +{total:,} 魔力值（状态={reason}），已关闭标签页。")
    else:
        log(f"结束：成功 {claimed} 个，合计 +{total:,} 魔力值（状态={reason}）。标签页保留。")
    notify_feishu("single", started, 1, claimed, total, daily_claimed, daily_bonus)
    return 0


if __name__ == "__main__":
    sys.exit(main())
