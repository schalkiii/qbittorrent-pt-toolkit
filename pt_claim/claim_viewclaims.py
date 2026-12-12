#!/usr/bin/env python3
"""认领 viewclaims.php 型站点（猫站、学校等）。

这类站点没有 ajax.php 的 addClaim，入口在种子详情页：
  学校: viewclaims.php?add_torrent_id=<tid>
  猫站: viewclaims.php?in_modal=yes&do_ajax=1&add_torrent_id=<tid>

做种列表优先用 getusertorrentlistajax.php；拿不到时可用 --tids-file
传入一个 JSON 数组（每项是站点 torrent_id）。
"""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

import yaml

import pt_claim

PKG = Path(__file__).resolve().parent
REPO = PKG.parent


def count_viewclaims(site: pt_claim.Site) -> int | None:
    """数站点当前已认领行数；猫站数“取消认领”，学校数用户名链接。"""
    try:
        text = site.get("/viewclaims.php", timeout=30).text or ""
    except Exception:
        return None
    n = text.count("取消认领")
    if n:
        return n
    if site.uid:
        n = len(re.findall(rf"userdetails\.php\?id={re.escape(site.uid)}", text))
        if n:
            return n
    return None


def parse_result(text: str) -> str:
    text = text or ""
    try:
        data = json.loads(text)
        msg = str(data.get("message") or data.get("msg") or "")
        if data.get("code") == 0 and ("成功" in msg or "添加成功" in msg):
            return "claimed"
        if "已经认领" in msg or "已认领" in msg:
            return "already"
        return f"failed:{msg[:60]}"
    except Exception:
        pass
    body = re.sub(r"<[^>]+>", " ", text)
    body = re.sub(r"\s+", " ", body)
    if "添加成功" in body or ("成功" in body and "认领" in body and "错误" not in body):
        return "claimed"
    if "已经认领" in body or "已认领该种子" in body:
        return "already"
    if "无法认领更多种子" in body:
        return "quota"
    if "做种后" in body:
        return "failed:做种后才可认领"
    if "错误" in body or "Error" in body:
        return "failed:" + body[-80:]
    return "failed:未识别返回"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--site", required=True)
    parser.add_argument("--sites", type=Path, default=PKG / "sites_mp.yaml")
    parser.add_argument("--tids-file", type=Path)
    parser.add_argument("--max-claims", type=int, default=1000)
    parser.add_argument("--start", type=int, default=0, help="从第 N 颗开始（断点续跑）")
    parser.add_argument("--sleep", type=float, default=0.35)
    parser.add_argument("--dry-run", action="store_true", help="只列计划，不发认领请求")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    raw = {
        s["name"]: s
        for s in yaml.safe_load(args.sites.read_text(encoding="utf-8"))["sites"]
    }
    if args.site not in raw:
        raise SystemExit(f"没有站点 {args.site}")
    cfg = raw[args.site]
    site = pt_claim.Site(
        name=args.site,
        url=cfg["url"],
        cookie=cfg.get("cookie", ""),
        passkey=cfg.get("passkey", ""),
        api_url=cfg.get("api_url", ""),
        enabled=True,
    )
    site = pt_claim.detect(site)
    print(f"{site.name} 登录={site.logged_in} uid={site.uid} 类型={site.kind} {site.note}")

    if args.tids_file:
        tids = json.loads(args.tids_file.read_text(encoding="utf-8"))
    else:
        tids = pt_claim.fetch_my_seeding_tids(site)
    tids = [str(x) for x in tids if str(x) != site.uid][args.start : args.start + args.max_claims]
    print(f"待认领 {len(tids)} 颗")
    if args.dry_run:
        print("dry-run：前 20 颗 " + ", ".join(tids[:20]))
        return 0

    ajax = "pterclub.net" in site.url
    before_total = count_viewclaims(site)
    if before_total is None:
        print("  警告：读不到当前认领总数，最后只能看脚本自己的计数")
    else:
        print(f"  认领前站点已认领 {before_total} 条")
    result = {
        "site": site.name,
        "claimed": 0,
        "already": 0,
        "failed": 0,
        "quota_full": 0,
        "before_total": before_total,
        "messages": [],
    }
    for i, tid in enumerate(tids, 1):
        if ajax:
            path = f"/viewclaims.php?in_modal=yes&do_ajax=1&add_torrent_id={tid}"
        else:
            path = f"/viewclaims.php?add_torrent_id={tid}"
        try:
            resp = site.get(path, timeout=30)
            status = parse_result(resp.text)
        except Exception as exc:
            status = f"failed:{type(exc).__name__}"
        if status == "claimed":
            result["claimed"] += 1
        elif status == "already":
            result["already"] += 1
        elif status == "quota":
            result["quota_full"] = result.get("quota_full", 0) + 1
            result["messages"].append(f"{tid}: 个人认领配额已满")
            print("  个人认领配额已满，停止该站", flush=True)
            break
        else:
            result["failed"] += 1
        result["messages"].append(f"{tid}: {status}")
        if i % 20 == 0 or status.startswith("failed"):
            print(f"  {i}/{len(tids)} {tid} {status} | +{result['claimed']}", flush=True)
        time.sleep(args.sleep)

    after_total = count_viewclaims(site)
    result["after_total"] = after_total
    result["verified_delta"] = (
        after_total - before_total
        if after_total is not None and before_total is not None
        else None
    )

    out = args.out or PKG / "logs" / f"viewclaims_{args.site}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"), **result}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(f"完成：+{result['claimed']} already {result['already']} failed {result['failed']} -> {out}")
    if result["verified_delta"] is not None:
        print(
            f"站点复核：{before_total} -> {after_total}，实际 +{result['verified_delta']}；"
            f"脚本计数 +{result['claimed']}"
        )
        if result["verified_delta"] != result["claimed"]:
            print("  警告：脚本计数与站点实际增量不一致，以站点列表为准")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
