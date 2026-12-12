#!/usr/bin/env python3
"""复核认领报告：不只信脚本的 +N，回站点读当前配额/认领列表再对账。

支持两种报告：
  - pt_claim.py 的 claim_report_*.json（sites + results）
  - claim_viewclaims.py 的 viewclaims_*.json（site + before_total/after_total）

用法：
  python pt_claim\\verify_claims.py --report pt_claim\\logs\\viewclaims_猫站.json --baseline "猫站=7"
  python pt_claim\\verify_claims.py --report pt_claim\\logs\\claim_report_xxx.json
"""

from __future__ import annotations

import argparse
import csv
import json
import time
from pathlib import Path

import yaml

import claim_viewclaims
import pt_claim

PKG = Path(__file__).resolve().parent


def load_sites(path: Path) -> dict[str, dict]:
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {str(s.get("name")): s for s in doc.get("sites", [])}


def make_site(name: str, raw: dict) -> pt_claim.Site:
    return pt_claim.Site(
        name=name,
        url=str(raw.get("url") or ""),
        cookie=str(raw.get("cookie") or ""),
        passkey=str(raw.get("passkey") or ""),
        api_url=str(raw.get("api_url") or ""),
        enabled=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="复核认领报告的站点侧结果")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--sites", type=Path, default=PKG / "sites_mp.yaml")
    parser.add_argument("--baseline", action="append", default=[], help="站点=起始值，可多次传")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    baselines: dict[str, int] = {}
    for item in args.baseline:
        if "=" in item:
            k, v = item.split("=", 1)
            baselines[k.strip()] = int(v)

    report = json.loads(args.report.read_text(encoding="utf-8"))
    sites = load_sites(args.sites)
    rows: list[dict] = []

    def add(name: str, reported: int, before: int | None, after: int | None, kind: str):
        verified = after - before if before is not None and after is not None else None
        rows.append(
            {
                "site": name,
                "kind": kind,
                "reported_claimed": reported,
                "before": before,
                "after": after,
                "verified_delta": verified,
                "match": (verified == reported) if verified is not None else None,
            }
        )

    if "results" in report:
        before_by_name = {
            s.get("name"): s.get("quota_used")
            for s in report.get("sites", [])
        }
        for res in report.get("results", []):
            name = res.get("site")
            if not name or name not in sites:
                continue
            before = res.get("quota_before", before_by_name.get(name))
            after = res.get("quota_after")
            if after is None and res.get("claimed", 0) > 0:
                try:
                    site = pt_claim.detect(make_site(name, sites[name]))
                    after = site.quota_used
                except Exception:
                    after = None
            add(name, int(res.get("claimed", 0)), before, after, res.get("type") or "nexus")
    elif report.get("site"):
        name = report["site"]
        raw = sites.get(name, {})
        before = report.get("before_total", baselines.get(name))
        after = report.get("after_total")
        if after is None and raw:
            try:
                site = pt_claim.detect(make_site(name, raw))
                after = claim_viewclaims.count_viewclaims(site)
            except Exception:
                after = None
        add(name, int(report.get("claimed", 0)), before, after, report.get("type") or "viewclaims")
    else:
        print("不认识这个报告格式")
        return 1

    out = args.out or args.report.with_name(args.report.stem + "_verified.json")
    out.write_text(
        json.dumps(
            {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "source": str(args.report), "rows": rows},
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    csv_path = out.with_suffix(".csv")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["site"])
        w.writeheader()
        w.writerows(rows)

    for r in rows:
        flag = "OK" if r["match"] else ("无法判断" if r["match"] is None else "不一致")
        print(
            f"{r['site']}: 报告 +{r['reported_claimed']}，站点 {r['before']}->{r['after']} "
            f"实际 +{r['verified_delta']} [{flag}]"
        )
    print(f"写出 {out}")
    print(f"写出 {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
