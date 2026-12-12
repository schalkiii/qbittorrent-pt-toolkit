#!/usr/bin/env python3
"""把浏览器登录态检查结果汇总成可读报告。"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

PKG = Path(__file__).resolve().parent
DEFAULT_REPORT = PKG / "logs" / "login_check_20261213.json"

LABELS = {
    "ok": "登录有效",
    "login_required": "未登录 / Cookie 失效",
    "cloudflare": "Cloudflare 验证页",
    "ddos_guard": "DDoS 防护页",
    "timeout": "打开超时",
    "unreachable": "打不开 / 扩展报错",
    "extension_blocked": "被其他扩展面板挡住",
    "maintenance": "维护中",
    "unknown": "无法判断",
}
ORDER = [
    "ok",
    "login_required",
    "cloudflare",
    "ddos_guard",
    "timeout",
    "unreachable",
    "extension_blocked",
    "maintenance",
    "unknown",
]


def summarize(results: list[dict]) -> str:
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in results:
        groups[str(row.get("status") or "unknown")].append(row)

    lines = [
        "# 浏览器登录态检查",
        "",
        f"共检查 {len(results)} 站，登录有效 {len(groups.get('ok', []))} 站，"
        f"异常 {len(results) - len(groups.get('ok', []))} 站。",
        "",
        "## 分类统计",
        "",
        "| 状态 | 数量 | 含义 |",
        "| --- | ---: | --- |",
    ]
    for status in ORDER:
        if groups.get(status):
            lines.append(f"| `{status}` | {len(groups[status])} | {LABELS.get(status, status)} |")
    for status in sorted(set(groups) - set(ORDER)):
        lines.append(f"| `{status}` | {len(groups[status])} | {status} |")

    lines += ["", "## 需要处理", ""]
    bad = [r for r in results if r.get("status") != "ok"]
    if not bad:
        lines.append("没有异常站点。")
    else:
        for row in sorted(bad, key=lambda r: (str(r.get("status")), str(r.get("site")))):
            lines.append(
                f"- **{row.get('site', '')}**：`{row.get('status', '')}`，"
                f"{row.get('detail', '') or '无详情'}  "
                f"{row.get('url', '')}"
            )

    lines += ["", "## 全部结果", "", "| 站点 | 状态 | 登录 | 页面标题 | 耗时 |", "| --- | --- | --- | --- | ---: |"]
    for row in results:
        lines.append(
            f"| {row.get('site', '')} | `{row.get('status', '')}` | "
            f"{'是' if row.get('logged_in') else '否'} | "
            f"{(row.get('title') or '').replace('|', '/')} | {row.get('sec', 0)}s |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    if not args.report.exists():
        raise SystemExit(f"报告不存在：{args.report}")
    payload = json.loads(args.report.read_text(encoding="utf-8"))
    results = payload.get("results") or []
    text = summarize(results)
    out = args.out or args.report.with_name(args.report.stem + "_summary.md")
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"汇总：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
