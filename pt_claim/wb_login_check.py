#!/usr/bin/env python3
"""用 Kimi WebBridge 检查 PT 站点的真实浏览器登录态。

和 pt_claim.py 的 requests 检查分开：
  - requests 只看 Cookie 能不能过站点；
  - 本脚本看用户当前浏览器里到底有没有登录，能识别登录页、Cloudflare、
    域名不通、被其它扩展面板挡住等情况。

用法：
  python pt_claim\\wb_login_check.py
  python pt_claim\\wb_login_check.py --only "猫站,学校" --out pt_claim\\logs\\login_test.json
  python pt_claim\\wb_login_check.py --start 40 --limit 20

输出：
  控制台汇总 + pt_claim/logs/login_check_<时间>.json + 同名 .csv
"""

from __future__ import annotations

import argparse
import csv
import json
import time
from pathlib import Path

import requests
import yaml

PKG = Path(__file__).resolve().parent
WB = "http://127.0.0.1:10086/command"

JS = r"""
(() => {
  const txt = (document.body ? document.body.innerText : '').replace(/\s+/g, ' ').slice(0, 2500);
  const html = document.documentElement ? document.documentElement.innerHTML : '';
  const q = (sel) => document.querySelector(sel);
  const logout = !!q('a[href*="logout.php"], a[href*="logout"]');
  const userLinks = [...document.querySelectorAll(
    'a[href*="userdetails.php?id="], a[href*="/users/"], a[href*="/user/"], a[href*="/account"], a[href*="/profile"], a[href*="/usercp"]'
  )].filter(a => !/login|logout|register|signup/i.test(a.href));
  const userLink = userLinks.find(a => {
    const s = (a.innerText || '').trim();
    return s && s.length <= 24 && !/个人|中心|控制面板|profile|user cp/i.test(s);
  }) || userLinks[0];
  const loginForm = !!q('form[action*="login.php"], form[action*="takelogin"], input[name="username"][type="text"], input[name="password"][type="password"]');
  const loginLink = !!q('a[href*="login.php"], a[href*="/user/login"], a[href*="/login"]');
  const welcome = (txt.match(/欢迎回来[，,\s]*([^\s\[\]]+)/) || [])[1] || '';
  const userBadge = (txt.match(/([A-Za-z0-9_]{3,24})\s*\[(\d{2,})\]/) || [])[1] || '';
  const bodyLower = txt.toLowerCase();
  const cf = /just a moment|checking your browser|cf-chl|attention required|cloudflare/i.test(txt + ' ' + document.title);
  const ddos = /ddos-guard|ddos protection/i.test(txt + ' ' + document.title);
  const maintenance = /维护|維護|maintenance|站点关闭|站點關閉/i.test(txt.slice(0, 800));
  return JSON.stringify({
    u: location.href,
    t: document.title || '',
    ready: document.readyState,
    logout,
    userLink: !!userLink,
    userText: userLink ? (userLink.innerText || '').trim().slice(0, 40) : '',
    userBadge,
    welcome,
    loginForm,
    loginLink,
    cf,
    ddos,
    maintenance,
    body: txt.slice(0, 700),
    htmlLen: html.length
  });
})()
"""


def post(action: str, args: dict, session: str, timeout: int = 60) -> dict:
    body = {"action": action, "args": args, "session": session}
    r = requests.post(WB, json=body, timeout=timeout)
    r.raise_for_status()
    return r.json()


def classify(page: dict) -> tuple[str, bool]:
    """返回 (状态, 是否已登录)。状态给报表看，不参与认领。"""
    if page.get("logout") or (page.get("userLink") and not page.get("loginForm")):
        return "ok", True
    text = (page.get("body") or "").lower()
    if page.get("cf"):
        return "cloudflare", False
    if page.get("ddos"):
        return "ddos_guard", False
    if page.get("loginForm") or "login.php" in (page.get("u") or "") or "登录" in (page.get("t") or ""):
        return "login_required", False
    if page.get("loginLink") and not page.get("userLink"):
        return "login_required", False
    if page.get("userBadge"):
        return "ok", True
    if any(x in text for x in ("欢迎回来", "歡迎回來", "退出", "登出", "logout")):
        return "ok", True
    if page.get("maintenance"):
        return "maintenance", False
    return "unknown", False


def status_detail(status: str, page: dict, error: str) -> str:
    if error:
        return error[:160]
    if status == "ok":
        return page.get("userText") or "检测到退出/用户链接"
    if status == "login_required":
        return "页面是登录页"
    if status == "cloudflare":
        return "Cloudflare 验证页"
    if status == "ddos_guard":
        return "DDoS-Guard 验证页"
    if status == "maintenance":
        return "站点维护/关闭"
    return (page.get("t") or page.get("body") or "没有识别到登录态")[:120]


def main() -> int:
    parser = argparse.ArgumentParser(description="WebBridge 浏览器登录态检查")
    parser.add_argument("--sites", type=Path, default=PKG / "sites_mp.yaml")
    parser.add_argument("--only", default="", help="只查这些站点，逗号分隔")
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--refresh", action="store_true", help="忽略已有结果，全部重查")
    parser.add_argument("--session", default="pt-login-check")
    parser.add_argument("--timeout", type=int, default=45)
    args = parser.parse_args()

    doc = yaml.safe_load(args.sites.read_text(encoding="utf-8")) or {}
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    sites = [
        s
        for s in doc.get("sites", [])
        if s.get("enabled", True)
        and (not only or str(s.get("name")) in only)
        and str(s.get("url") or "").strip()
    ]
    sites = sites[args.start :]
    if args.limit:
        sites = sites[: args.limit]
    if not sites:
        print("没有匹配的站点")
        return 1

    # 健康检查：daemon 没起或扩展没连，直接报清楚，不逐站空跑
    try:
        st = requests.get("http://127.0.0.1:10086/status", timeout=5).json()
    except Exception as exc:
        print(f"WebBridge 不可用：{type(exc).__name__}；先跑 kimi-webbridge status")
        return 2
    if not st.get("running") or not st.get("extension_connected"):
        print(f"WebBridge 未就绪：{json.dumps(st, ensure_ascii=False)[:300]}")
        return 2
    print(
        f"WebBridge daemon={st.get('version', '?')} "
        f"extension={st.get('extension_version', '?')}"
    )

    out = args.out or PKG / "logs" / f"login_check_{time.strftime('%Y%m%d_%H%M%S')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    previous: dict[str, dict] = {}
    if out.exists() and not args.refresh:
        try:
            for row in json.loads(out.read_text(encoding="utf-8")).get("results", []):
                if row.get("site"):
                    previous[row["site"]] = row
        except Exception:
            previous = {}

    results: list[dict] = []
    for i, site in enumerate(sites, 1):
        name = str(site.get("name") or "")
        url = str(site.get("url") or "").rstrip("/")
        if name in previous:
            results.append(previous[name])
            print(f"[{i}/{len(sites)}] {name} 跳过（已有结果）", flush=True)
            continue

        row = {
            "site": name,
            "url": url,
            "status": "unknown",
            "logged_in": False,
            "username": "",
            "title": "",
            "detail": "",
            "sec": 0,
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        t0 = time.time()
        page: dict = {}
        error = ""
        try:
            nav = post(
                "navigate",
                {"url": url, "newTab": False, "group_title": "PT 登录态检查"},
                args.session,
                timeout=args.timeout,
            )
            if not nav.get("ok"):
                error = f"navigate: {str(nav)[:160]}"
            else:
                time.sleep(1.0)
                ev = post("evaluate", {"code": JS}, args.session, timeout=80)
                if not ev.get("ok"):
                    error = f"evaluate: {str(ev)[:160]}"
                else:
                    raw = (ev.get("data") or {}).get("value")
                    if isinstance(raw, str):
                        try:
                            page = json.loads(raw)
                        except Exception:
                            error = "页面数据不是 JSON"
                    else:
                        error = "evaluate 没有返回值"
        except Exception as exc:
            error = f"{type(exc).__name__}: {str(exc)[:160]}"

        # 有些站先返回 Redirecting/空壳页，等 2 秒再读一次
        if not error and (
            "redirecting" in (page.get("t") or "").lower()
            or len((page.get("body") or "").strip()) < 30
        ):
            time.sleep(2)
            try:
                ev = post("evaluate", {"code": JS}, args.session, timeout=80)
                raw = (ev.get("data") or {}).get("value") if ev.get("ok") else None
                if isinstance(raw, str):
                    page = json.loads(raw)
            except Exception:
                pass

        if error:
            low = error.lower()
            if "another browser extension" in low or "extension" in low and "panel" in low:
                row["status"] = "extension_blocked"
            elif "timeout" in low:
                row["status"] = "timeout"
            else:
                row["status"] = "unreachable"
            row["detail"] = error[:200]
        else:
            status, logged = classify(page)
            row.update(
                {
                    "status": status,
                    "logged_in": logged,
                    "username": page.get("welcome") or page.get("userText") or "",
                    "title": (page.get("t") or "")[:80],
                    "detail": status_detail(status, page, ""),
                }
            )
        row["sec"] = round(time.time() - t0, 1)
        results.append(row)
        print(
            f"[{i}/{len(sites)}] {name} {row['sec']}s "
            f"{row['status']} login={row['logged_in']} {row['detail'][:70]!r}",
            flush=True,
        )

        payload = {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "source": str(args.sites),
            "results": results,
        }
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    # CSV 方便直接看
    csv_path = out.with_suffix(".csv")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=["site", "url", "status", "logged_in", "username", "title", "detail", "sec", "checked_at"],
        )
        w.writeheader()
        w.writerows(results)

    ok = [r for r in results if r["status"] == "ok"]
    bad = [r for r in results if r["status"] != "ok"]
    print("")
    print(f"合计 {len(results)}：登录有效 {len(ok)}，失效/异常 {len(bad)}")
    if bad:
        print("登录态失效/异常站点：")
        for r in bad:
            print(f"  {r['site']}: {r['status']} - {r['detail'][:100]}")
    print(f"报告：{out}")
    print(f"表格：{csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
