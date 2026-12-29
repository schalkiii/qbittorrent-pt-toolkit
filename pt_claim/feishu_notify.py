#!/usr/bin/env python3
"""飞书自定义机器人卡片推送工具（供 site_free_check 等只读脚本复用）。

参考 SeedHound 的卡片布局/HMAC 签名与 ai-ide-daily-checkin 的双通道发送：
- 推送通道：curl 主通道（Windows 加 --ssl-no-revoke 规避证书吊销离线检查失败）+ requests 兜底
- 消息格式：优先 interactive 卡片，卡片失败自动回退纯文本
- 安全约束：Webhook 不硬编码进仓库、日志/异常信息中的 Webhook 一律脱敏；推送失败仅告警，不影响退出码
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import requests
import yaml

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.yaml"
WEBHOOK_FILE = BASE_DIR / "data" / "feishu_webhook.txt"
# 复用唐PT 已配置好的飞书群机器人作为兜底（data/ 已 gitignore）
FALLBACK_WEBHOOK_FILE = BASE_DIR / "data" / "tangpt_feishu_webhook.txt"

MAX_ACTIVE_ROWS = 15
MAX_UPCOMING_ROWS = 10
MAX_POOL_ROWS = 10
MAX_ERROR_ROWS = 8


def gen_sign(timestamp: str, secret: str) -> str:
    """飞书自定义机器人签名：以 f"{timestamp}\\n{secret}" 为 HMAC-SHA256 密钥对空串签名再 Base64。"""
    string_to_sign = f"{timestamp}\n{secret}"
    digest = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


def _load_feishu_cfg(config_path: Path = CONFIG_PATH) -> dict:
    try:
        doc = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        cfg = doc.get("feishu") or {}
        return cfg if isinstance(cfg, dict) else {}
    except (OSError, ValueError, yaml.YAMLError):
        return {}


def _read_first_line(path: Path) -> str:
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                return line
    except OSError:
        pass
    return ""


def resolve_webhook(cli_value: str = "", config_path: Path = CONFIG_PATH) -> str:
    """webhook 优先级：CLI > 环境变量 > config.yaml feishu.webhook > data/feishu_webhook.txt > 唐PT webhook。"""
    if cli_value and cli_value.strip():
        return cli_value.strip()
    for env_key in ("SITE_FREE_FEISHU_WEBHOOK", "FEISHU_WEBHOOK"):
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            return env_val
    cfg = _load_feishu_cfg(config_path)
    cfg_hook = str(cfg.get("webhook") or "").strip()
    if cfg_hook:
        return cfg_hook
    for path in (WEBHOOK_FILE, FALLBACK_WEBHOOK_FILE):
        hook = _read_first_line(path)
        if hook:
            return hook
    return ""


def resolve_secret(cli_value: str = "", config_path: Path = CONFIG_PATH) -> str:
    """secret 优先级：CLI > 环境变量 > config.yaml feishu.secret；未启用签名的机器人留空即可。"""
    if cli_value and cli_value.strip():
        return cli_value.strip()
    for env_key in ("SITE_FREE_FEISHU_SECRET", "FEISHU_SECRET"):
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            return env_val
    return str(_load_feishu_cfg(config_path).get("secret") or "").strip()


def _redact(text: str, webhook: str) -> str:
    if webhook:
        text = text.replace(webhook, "***")
        # 兼容错误堆栈中只带 token 路径的情况
        token = webhook.rstrip("/").rsplit("/", 1)[-1]
        if len(token) >= 12:
            text = text.replace(token, "***")
    return text


def _ok_response(status_code: int, body: dict) -> bool:
    return status_code == 200 and (body.get("code") == 0 or body.get("StatusCode") == 0)


def _send_once(webhook: str, payload: dict, label: str, timeout: int = 15) -> bool:
    """发送单次 payload：curl 主通道 + requests 兜底；所有报错脱敏且不抛出。"""
    body = json.dumps(payload, ensure_ascii=False)
    try:
        args = [
            "curl", "-sS", "--max-time", str(timeout),
            "-H", "Content-Type: application/json", "-d", body, webhook,
        ]
        if sys.platform == "win32":
            args.insert(1, "--ssl-no-revoke")
        r = subprocess.run(
            args, capture_output=True, text=True, timeout=timeout + 5,
            check=False, encoding="utf-8", errors="replace",
        )
        out = (r.stdout or "").strip()
        try:
            data = json.loads(out) if out else {}
        except ValueError:
            data = {}
        if r.returncode == 0 and isinstance(data, dict) and _ok_response(200, data):
            print(f"[飞书] {label}推送成功（curl）")
            return True
        detail = _redact(out[:200] if out else (r.stderr or "")[:200], webhook)
        raise RuntimeError(f"curl rc={r.returncode}: {detail}")
    except Exception as exc:
        msg = _redact(f"{type(exc).__name__}: {exc}"[:200], webhook)
        print(f"[飞书] {label} curl 推送失败（{msg}），尝试 requests 兜底...", file=sys.stderr)

    try:
        resp = requests.post(webhook, json=payload, timeout=timeout)
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if isinstance(data, dict) and _ok_response(resp.status_code, data):
            print(f"[飞书] {label}推送成功（requests）")
            return True
        print(f"[飞书] {label} requests 推送失败：HTTP {resp.status_code} "
              f"{_redact(resp.text[:200], webhook)}", file=sys.stderr)
    except Exception as exc:
        msg = _redact(f"{type(exc).__name__}: {exc}"[:200], webhook)
        print(f"[飞书] {label} requests 推送异常：{msg}", file=sys.stderr)
    return False


def _with_sign(payload: dict, secret: str) -> dict:
    if not secret:
        return payload
    ts = str(int(time.time()))
    return {"timestamp": ts, "sign": gen_sign(ts, secret), **payload}


def push(webhook: str, text: str, card: dict | None = None, secret: str = "") -> bool:
    """优先发卡片，失败回退纯文本；任何异常仅告警并返回 False，绝不影响主流程退出码。"""
    if not webhook or not webhook.startswith("https://"):
        return False
    try:
        if card is not None:
            payload = _with_sign({"msg_type": "interactive", "card": card}, secret)
            if _send_once(webhook, payload, "卡片"):
                return True
            print("[飞书] 卡片推送失败，回退纯文本消息...", file=sys.stderr)
        payload = _with_sign(
            {"msg_type": "text", "content": {"text": text}}, secret
        )
        return _send_once(webhook, payload, "文本")
    except Exception as exc:
        print(f"[飞书] 推送异常已忽略：{_redact(str(exc)[:200], webhook)}", file=sys.stderr)
        return False


def _md_escape(text: str) -> str:
    return (str(text or "").replace("|", "/").replace("[", "（").replace("]", "）")
            .replace("<", "＜").replace(">", "＞").strip())


def _site_link(name: str, url: str) -> str:
    clean = _md_escape(name)
    safe_url = str(url or "").replace("|", "%7C").replace(" ", "%20").replace("<", "").replace(">", "")
    if safe_url.startswith("http"):
        return f"[{clean}]({safe_url})"
    return clean


_PARTIAL_BLOCKS = ("", "▏", "▎", "▍", "▌", "▋", "▊", "▉")  # 1/8 ~ 7/8 左填充块


def _progress_bar(pct: float, width: int = 10) -> str:
    """10 格窄块进度条（1/8 细分精度），所有字符都来自 Block Elements，总宽仅约 80px 不换行。"""
    pct = max(0.0, min(100.0, float(pct)))
    eighths = round(pct / 100.0 * width * 8)
    eighths = max(0, min(width * 8, eighths))
    if pct > 0 and eighths == 0:
        eighths = 1  # 极小非零进度（如 0.20%）保留一个最细刻度，不显示成纯空条
    full, rem = divmod(eighths, 8)
    if rem:
        return "█" * full + _PARTIAL_BLOCKS[rem] + "░" * (width - full - 1)
    return "█" * full + "░" * (width - full)


def _progress_cell(pct: float) -> str:
    """进度条与百分比合到同一单元格：行内代码强制等宽字体并带轨道底色，紧贴数值一眼对应。"""
    return f"`{_progress_bar(pct)}` {float(pct):.2f}%"


def _md_text(content: str, notation: bool = False) -> dict:
    el = {"tag": "markdown", "content": content}
    if notation:
        el["text_size"] = "notation"
    return el


def _md_table(headers: list[str], aligns: list[str], rows: list[list[str]]) -> dict:
    align_sep = {"left": ":---", "center": ":---:", "right": "---:"}
    sep = "| " + " | ".join(align_sep.get(a, ":---") for a in aligns) + " |"
    lines = ["| " + " | ".join(headers) + " |", sep]
    for row in rows:
        lines.append("| " + " | ".join(row) + " |")
    return _md_text("\n".join(lines))


def _remaining_str(active_until: str, now: datetime) -> str:
    if not active_until or "未标明" in active_until:
        return "—"
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            end = datetime.strptime(active_until, fmt)
        except ValueError:
            continue
        secs = int((end - now).total_seconds())
        if secs <= 0:
            return "即将结束"
        days, rem = divmod(secs, 86400)
        hours, rem = divmod(rem, 3600)
        mins = rem // 60
        if days:
            return f"{days}天{hours}时"
        if hours:
            return f"{hours}时{mins}分"
        return f"{mins}分钟"
    return "—"


def _sort_key_active(item, now: datetime):
    until = getattr(item, "active_until", "") or ""
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return (0, datetime.strptime(until, fmt))
        except ValueError:
            continue
    # 未标明结束时间的排在最后
    return (1, datetime.max)


def build_site_free_card(results: list, generated: str, source_label: str,
                         partial_note: str = "", now: datetime | None = None) -> dict:
    """构建 Card JSON 2.0 飞书交互卡片（原生渲染 Markdown 表格，非 lark_md 伪表格）。

    关键约束（来自飞书官方文档与社区实测）：
    - 只有 schema="2.0" 且元素放在 body.elements 下的 markdown 组件才渲染 GFM 表格；
      1.0 卡片的 lark_md / markdown 只支持子集，表格会原样输出竖线。
    - 2.0 不支持 note 组件（报 400），页脚用 markdown + text_size="notation"。
    - 单卡最多 5 个表格组件，本卡片最多输出 4 张表（生效/预告/进度/异常合并），余量充足。
    """
    now = now or datetime.now()
    groups: dict[str, list] = {
        k: [r for r in results if r.status == k]
        for k in ("active", "upcoming", "progress", "pool", "none", "login_required", "error")
    }
    n_active = len(groups["active"])
    n_up = len(groups["upcoming"])
    n_bad = len(groups["login_required"]) + len(groups["error"])

    if n_active:
        template, title = "green", f"🎉 PT 站免检测 · 生效中 {n_active} 站"
    elif n_up:
        template, title = "turquoise", f"⏰ PT 站免检测 · 即将开启 {n_up} 站"
    else:
        template, title = "blue", "📡 PT 站免检测报告"
    if partial_note:
        title += f"（{partial_note}）"

    elements: list[dict] = [
        {
            "tag": "div",
            "fields": [
                {"is_short": True, "text": {"tag": "lark_md", "content": f"🟢 **生效中**\n{n_active} 站"}},
                {"is_short": True, "text": {"tag": "lark_md", "content": f"🟡 **即将开启**\n{n_up} 站"}},
                {
                    "is_short": True,
                    "text": {"tag": "lark_md",
                             "content": f"🏊 **站免池/进度**\n{len(groups['pool']) + len(groups['progress'])} 站"},
                },
                {"is_short": True, "text": {"tag": "lark_md", "content": f"⚠️ **异常/失效**\n{n_bad} 站"}},
            ],
        },
    ]

    # 1) 生效中：按截止时间由近到远排序，方便优先抢救快结束的
    actives = sorted(groups["active"], key=lambda r: _sort_key_active(r, now))
    elements += [{"tag": "hr"}, _md_text(f"**🟢 当前站免生效中（{n_active}）**")]
    if actives:
        rows = [[_site_link(r.name, r.url), _md_escape(r.active_until or "—"), _remaining_str(r.active_until, now)]
                for r in actives[:MAX_ACTIVE_ROWS]]
        elements.append(_md_table(["站点", "免费截止", "剩余"], ["left", "left", "left"], rows))
        if len(actives) > MAX_ACTIVE_ROWS:
            elements.append(_md_text(f"其余 {len(actives) - MAX_ACTIVE_ROWS} 个站免站点详见本地报告", notation=True))
    else:
        elements.append(_md_text("暂无站点处于全站免状态。"))

    # 2) 即将开启
    ups = sorted(groups["upcoming"], key=lambda r: r.upcoming_start or "")
    elements += [{"tag": "hr"}, _md_text(f"**🟡 即将开启站免（{n_up}）**")]
    if ups:
        rows = [[_site_link(r.name, r.url), _md_escape(r.upcoming_start or "—"), _md_escape(r.upcoming_end or "—")]
                for r in ups[:MAX_UPCOMING_ROWS]]
        elements.append(_md_table(["站点", "开始时间", "结束时间"], ["left", "left", "left"], rows))
        if len(ups) > MAX_UPCOMING_ROWS:
            elements.append(_md_text(f"其余 {len(ups) - MAX_UPCOMING_ROWS} 个预告站点详见本地报告", notation=True))
    else:
        elements.append(_md_text("近期暂无预告中的站免窗口。"))

    # 3) 站免池 / 捐赠进度（两列布局：进度列分到半宽，等宽块条+百分比同行不折行）
    pools = groups["progress"] + groups["pool"]
    if pools:
        with_pct = [r for r in pools if r.progress is not None or r.pool_progress is not None]
        with_pct.sort(key=lambda r: -float(r.progress if r.progress is not None else r.pool_progress))
        without_pct = [r for r in pools if r not in with_pct]
        elements += [{"tag": "hr"}, _md_text(f"**🏊 站免池 / 捐赠众筹进度（{len(pools)}）**")]
        if with_pct:
            rows = []
            for r in with_pct[:MAX_POOL_ROWS]:
                pct = float(r.progress if r.progress is not None else r.pool_progress)
                rows.append([_site_link(r.name, r.url), _progress_cell(pct)])
            elements.append(_md_table(["站点", "进度"], ["left", "left"], rows))
            if len(with_pct) > MAX_POOL_ROWS:
                elements.append(_md_text(f"其余 {len(with_pct) - MAX_POOL_ROWS} 个进度项见报告", notation=True))
        if without_pct:
            names = "、".join(_site_link(r.name, r.url) for r in without_pct[:12])
            extra = f" 等 {len(without_pct)} 站" if len(without_pct) > 12 else ""
            elements.append(_md_text(f"有站免池入口但未公布进度：{names}{extra}", notation=True))

    # 4) 异常与登录失效（合并成一张表，控制在 5 张表上限内）
    bads = groups["login_required"] + groups["error"]
    if bads:
        elements += [{"tag": "hr"}, _md_text(f"**⚠️ 登录态 / 访问异常提醒（{len(bads)}）**")]
        brows = []
        for r in groups["login_required"]:
            brows.append([_site_link(r.name, r.url), "登录失效", _md_escape(r.note or "Cookie 失效")[:40]])
        for r in groups["error"]:
            brows.append([_site_link(r.name, r.url), "访问异常", _md_escape(r.error or "访问失败")[:40]])
        elements.append(_md_table(["站点", "类型", "说明"], ["left", "left", "left"], brows[:MAX_ERROR_ROWS]))
        if len(brows) > MAX_ERROR_ROWS:
            elements.append(_md_text(f"其余 {len(brows) - MAX_ERROR_ROWS} 个异常站点详见本地报告", notation=True))

    footer = f"扫描时间：{generated} · 来源：{source_label} · 共 {len(results)} 站"
    if partial_note:
        footer += f" · {partial_note}"
    elements += [
        {"tag": "hr"},
        _md_text(footer, notation=True),
        _md_text("报告：pt_claim/reports/SITE_FREE_CHECK.md · 只读检测，不捐赠不改种子", notation=True),
    ]

    return {
        "schema": "2.0",
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": title},
            "template": template,
        },
        "body": {"elements": elements},
    }


def build_site_free_text(results: list, generated: str, partial_note: str = "") -> str:
    """纯文本兜底内容（卡片发送失败时使用）。"""
    actives = [r for r in results if r.status == "active"]
    ups = [r for r in results if r.status == "upcoming"]
    bads = [r for r in results if r.status in ("login_required", "error")]
    lines = [f"PT 站免检测（{generated}）{('[' + partial_note + ']') if partial_note else ''}"]
    lines.append(f"生效中 {len(actives)} 站，即将开启 {len(ups)} 站，异常/失效 {len(bads)} 站")
    for r in actives:
        lines.append(f"- [生效] {r.name} 至 {r.active_until}")
    for r in ups:
        lines.append(f"- [预告] {r.name} {r.upcoming_start} ~ {r.upcoming_end}")
    lines.append("报告：pt_claim/reports/SITE_FREE_CHECK.md")
    return "\n".join(lines)
