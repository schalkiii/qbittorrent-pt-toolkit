#!/usr/bin/env python3
"""用 Kimi WebBridge 逐个站点复查认领入口。

不是只看首页有没有 claim.php：会打开站点，收集导航/用户面板里带
认领、claim、申请、求种、补种、候选的链接，并在同源页面里试探常见
认领页面，记录状态码和关键字。

用法：
  python scripts\\wb_audit.py --list noentry
  python scripts\\wb_audit.py --list bad
  python pt_claim\\wb_audit.py --names "52pt,听听歌" --out pt_claim\\logs\\wb_test.json
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import requests
import yaml

PKG = Path(__file__).resolve().parent
WB = "http://127.0.0.1:10086/command"
SESSION = "pt-claim-audit"
SURVEY = PKG / "logs" / "claim_report_latest.json"

JS = r"""
(async () => {
  const txt = document.body.innerText || '';
  const kws = /认领|认領|claim|申请|求种|补种|候选|一键认领/i;
  const links = [...document.querySelectorAll('a')]
    .map(a => ({t:(a.innerText||'').trim().replace(/\s+/g,' ').slice(0,36), h:a.href}))
    .filter(x => kws.test(x.t + ' ' + x.h))
    .slice(0, 24);
  const buttons = [...document.querySelectorAll('button,input[type=button],input[type=submit]')]
    .map(b => ({t:(b.innerText||b.value||'').trim().slice(0,30), a:b.getAttribute('data-action')||'', tid:b.getAttribute('data-torrent_id')||''}))
    .filter(x => kws.test(x.t + ' ' + x.a))
    .slice(0, 16);
  const paths = [
    '/claim.php',
    '/claim.php?act=seeder',
    '/claim.php?act=my',
    '/myclaim.php',
    '/claims.php',
    '/plugin.php?name=claim',
    '/mybonus.php?action=claim',
    '/torrents.php'
  ];
  const res = {};
  await Promise.all(paths.map(async p => {
    try {
      const c = new AbortController();
      const timer = setTimeout(() => c.abort(), 6000);
      const r = await fetch(p, {credentials:'include', signal:c.signal});
      clearTimeout(timer);
      const t = await r.text();
      const marks = [...new Set([...t.matchAll(/认领|认領|addClaim|claim\('add'|一键认领|申请认领|补种/gi)].map(m => m[0]))].slice(0, 6);
      res[p] = {s:r.status, n:t.length, m:marks};
    } catch (e) {
      res[p] = {e:String(e).slice(0, 50)};
    }
  }));
  return JSON.stringify({
    u: location.href,
    t: document.title,
    login: /logout\.php/.test(document.body.innerHTML),
    links: links,
    buttons: buttons,
    paths: res,
    body: txt.replace(/\s+/g, ' ').slice(0, 320)
  });
})()
"""


def post(action: str, args: dict, timeout: int = 60) -> dict:
    body = {"action": action, "args": args, "session": SESSION}
    r = requests.post(WB, json=body, timeout=timeout)
    r.raise_for_status()
    return r.json()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", choices=["noentry", "bad", "all"], default="noentry")
    parser.add_argument("--names", default="", help="只跑这些站，逗号分隔")
    parser.add_argument("--survey", type=Path, default=SURVEY, help="survey 报告 JSON")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    sites = {
        s["name"]: s
        for s in yaml.safe_load(
            (PKG / "sites_mp.yaml").read_text(encoding="utf-8")
        )["sites"]
    }
    survey = {"sites": []}
    if args.survey and args.survey.exists():
        survey = json.loads(args.survey.read_text(encoding="utf-8"))
    if args.names:
        names = [x.strip() for x in args.names.split(",") if x.strip()]
    elif not survey["sites"]:
        parser.error(
            f"找不到 {args.survey} 的 survey 结果；先跑 pt_claim.py survey，"
            "或用 --names 指定站点"
        )
    elif args.list == "noentry":
        names = [x["name"] for x in survey["sites"] if x["logged_in"] and not x["kind"]]
    elif args.list == "bad":
        names = [x["name"] for x in survey["sites"] if not x["logged_in"]]
    else:
        names = [x["name"] for x in survey["sites"] if not x["kind"]]

    out_path = args.out or PKG / "logs" / f"wb_audit_{args.list}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    results = []
    if out_path.exists():
        try:
            results = json.loads(out_path.read_text(encoding="utf-8")).get("results", [])
        except Exception:
            results = []

    names = names[args.start :]
    if args.limit:
        names = names[: args.limit]
    print(f"待查 {len(names)} 站 -> {out_path}", flush=True)

    for i, name in enumerate(names, 1):
        item = {"site": name, "url": sites.get(name, {}).get("url", "")}
        if not item["url"]:
            item["error"] = "没有 url"
            results.append(item)
            continue
        t0 = time.time()
        try:
            nav = post(
                "navigate",
                {"url": item["url"], "newTab": False, "group_title": "PT 认领入口复查"},
                timeout=45,
            )
            if not nav.get("ok"):
                item["error"] = f"navigate: {str(nav)[:160]}"
            else:
                data = nav.get("data") or {}
                item["opened"] = data.get("url", "")
                time.sleep(1.0)
                ev = post("evaluate", {"code": JS}, timeout=80)
                if not ev.get("ok"):
                    item["error"] = f"evaluate: {str(ev)[:160]}"
                else:
                    value = (ev.get("data") or {}).get("value")
                    if isinstance(value, str):
                        try:
                            item["page"] = json.loads(value)
                        except Exception:
                            item["page_raw"] = value[:4000]
                    else:
                        item["page_raw"] = str(value)[:4000]
        except Exception as exc:
            item["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        item["sec"] = round(time.time() - t0, 1)
        results.append(item)

        page = item.get("page") or {}
        marks = []
        for path, res in (page.get("paths") or {}).items():
            if res.get("m"):
                marks.append(f"{path}:{','.join(res['m'])}")
        print(
            f"[{i}/{len(names)}] {name} {item.get('sec')}s "
            f"title={page.get('t', '')[:40]!r} login={page.get('login')} "
            f"links={len(page.get('links') or [])} marks={marks[:4]} "
            f"{item.get('error', '')}",
            flush=True,
        )

        payload = {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "source": str(args.survey),
            "results": results,
        }
        out_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
        )

    print(f"完成，写入 {out_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
