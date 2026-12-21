#!/usr/bin/env python3
"""PT 站月度认领报告生成器。

这个模块只做三件事：
  1. 从站内短讯详情里识别“YYYY-MM 认领结算”类月报；
  2. 抽出认领数、达标数、保留/删除数和奖励值；
  3. 生成可重复运行的 Markdown / JSON 报告。

它不负责登录站点，也不发任何认领请求。输入是一份消息详情 JSON，
所以以后换月份、换站点清单，只要重新抓一份详情就能复用。

用法：
  python pt_claim/monthly_report.py \
      --details pt_claim/logs/messages_details_all_20261213.json \
      --out pt_claim/reports/MONTHLY_REPORT_20261213.md \
      --json pt_claim/logs/messages_monthly_summary_20261213.json \
      --rewards pt_claim/reports/MONTHLY_REWARD_REPORT_20261213.md

也可以在代码里调用：
  from monthly_report import generate_reports
  generate_reports(details_path, md_path, json_path, reward_md_path)
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

PKG = Path(__file__).resolve().parent
DEFAULT_DETAILS = PKG / "logs/messages_details_all_20261213.json"
DEFAULT_OLD_AUDIT = Path(r"D:\workspace\reseedhound-rs\deploy\logs\claim_audit_mp_20261213.csv")
DEFAULT_OUT = PKG / "reports" / "MONTHLY_REPORT_20261213.md"
DEFAULT_JSON = PKG / "logs/messages_monthly_summary_20261213.json"
DEFAULT_REWARDS = PKG / "reports" / "MONTHLY_REWARD_REPORT_20261213.md"

MONTH_RE = re.compile(r"20\d{2}-\d{2}")
REWARD_NAME_RE = re.compile(r"^[\u4e00-\u9fffA-Za-z]{1,8}$")
BAD_REWARD_NAMES = {"本站最佳效果", "下载", "做种", "上传", "积分"}


def clean_text(value: Any) -> str:
    """去掉 HTML 标签和多余空白，保留正文里的数字。"""
    text = html.unescape(str(value or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def parse_number(value: str | None) -> float | None:
    if value is None:
        return None
    value = value.replace(",", "").replace("，", "").strip()
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def parse_int(value: str | None) -> int | None:
    number = parse_number(value)
    return int(number) if number is not None else None


def extract_reward(text: str) -> tuple[str | None, float | None]:
    """识别“获得X：N”“获得 N X”“获得X N”三类奖励写法。

    不把所有“获得”后面的文字当币种，只接受短的名称；这样不会把
    “获得 WEB-DL”之类的种子标题误识别成奖励。
    """
    text = clean_text(text)

    # 获得魔力：12,591.07 / 获得工分：62,641.02
    for match in re.finditer(r"获得\s*([^\s：:\d]{1,8})\s*[：:]\s*([\d,.]+)", text):
        name = match.group(1).strip()
        if name in BAD_REWARD_NAMES or not REWARD_NAME_RE.match(name):
            continue
        amount = parse_number(match.group(2))
        if amount is not None:
            return canonical_reward_name(name), amount

    # 获得 153886.62 魔力（少数站把数字放在币种前面）
    for match in re.finditer(r"获得\s*([\d,.]+)\s*([^\s，,。：:]{1,8})", text):
        amount = parse_number(match.group(1))
        name = match.group(2).strip()
        if amount is not None and REWARD_NAME_RE.match(name) and name not in BAD_REWARD_NAMES:
            return canonical_reward_name(name), amount

    # 获得爆米花 2000
    for match in re.finditer(r"获得\s*([^\s：:\d]{1,8})\s+([\d,.]+)", text):
        name = match.group(1).strip()
        if name in BAD_REWARD_NAMES or not REWARD_NAME_RE.match(name):
            continue
        amount = parse_number(match.group(2))
        if amount is not None:
            return canonical_reward_name(name), amount

    return None, None


def canonical_reward_name(name: str) -> str:
    name = name.strip()
    if name in {"魔力值", "魔法", "魔法值"}:
        return "魔力"
    return name


def parse_fields(body: str) -> dict[str, Any]:
    """从月报正文解析认领字段；不依赖 HTML 结构。"""
    text = clean_text(body)

    def grab(pattern: str, cast=parse_int):
        match = re.search(pattern, text)
        if not match:
            return None
        return cast(match.group(1))

    claimed = grab(r"认领种子数\s*[：:]\s*(\d+)")
    if claimed is None:
        claimed = grab(r"本月认领总数\s*[：:]\s*(\d+)")
    met = grab(r"达标数\s*[：:]\s*(\d+)")
    retained = grab(r"未达标保留数\s*[：:]\s*(\d+)")
    deleted = grab(r"未达标删除数\s*[：:]\s*(\d+)")
    reward_name, reward_value = extract_reward(text)
    popcorn = reward_value if reward_name == "爆米花" else None
    magic = reward_value if reward_name == "魔力" else None

    return {
        "claimed": claimed,
        "met": met,
        "magic": magic,
        "reward_name": reward_name,
        "reward_value": reward_value,
        "retained": retained,
        "deleted": deleted,
        "popcorn": popcorn,
        "magic_hour": grab(r"每小时[^：:]{0,10}[：:]\s*([\d,.]+)", parse_number),
        "avg_hours": grab(r"平均做种小时数[：:]\s*([\d,.]+)", parse_number),
    }


def get_report_month(record: dict[str, Any]) -> str | None:
    for key in ("report_month",):
        value = str(record.get(key) or "").strip()
        if MONTH_RE.fullmatch(value):
            return value
    for key in ("title", "list_title", "body_clean", "body"):
        match = re.search(r"(20\d{2}-\d{2})\s*认领结算", str(record.get(key) or ""))
        if match:
            return match.group(1)
    return None


def is_monthly_record(record: dict[str, Any]) -> bool:
    """排除公告、内测奖励等非月度结算消息。"""
    body = clean_text(record.get("body_clean") or record.get("body") or "")
    title = clean_text(record.get("title") or record.get("list_title") or "")
    if re.search(r"关于认领和限速|内测奖励", body + " " + title):
        return False
    month = get_report_month(record)
    if not month:
        return False
    if not re.search(
        r"20\d{2}-\d{2}\s*认领结算|种子认领结算通知|上个月\(20\d{2}-\d{2}\)认领结算|上月认领",
        body + " " + title,
    ):
        return False
    return True


def normalize_record(record: dict[str, Any]) -> dict[str, Any]:
    body = clean_text(record.get("body_clean") or record.get("body") or "")
    month = get_report_month(record)
    site = str(record.get("site") or "").strip()
    url = str(record.get("url") or "").rstrip("/")
    message_id = str(record.get("id") or "").strip()
    message_url = str(record.get("message_url") or "").strip()
    if not message_url and url and message_id:
        message_url = f"{url}/messages.php?action=viewmessage&id={message_id}"
    fields = parse_fields(body)
    return {
        **record,
        "site": site,
        "url": url,
        "report_month": month,
        "body_clean": body,
        "fields": fields,
        "message_url": message_url,
        "list_date": str(record.get("list_date") or ""),
        "list_title": str(record.get("list_title") or record.get("title") or ""),
    }


def load_records(path: Path) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{path} 不是消息详情数组")
    return [normalize_record(item) for item in data if isinstance(item, dict)]


def load_old_audit(path: Path | None) -> dict[str, dict[str, str]]:
    if not path or not Path(path).exists():
        return {}
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        return {row.get("站点", ""): row for row in csv.DictReader(handle)}


def build_summary(records: Iterable[dict[str, Any]], latest_month: str | None = None) -> dict[str, Any]:
    monthly = [record for record in records if is_monthly_record(record)]
    monthly.sort(key=lambda row: (row.get("report_month") or "", row.get("site") or ""))
    if not monthly:
        raise ValueError("没有识别到月度认领消息")

    months = sorted({row["report_month"] for row in monthly})
    latest_month = latest_month or months[-1]
    month_rows: list[dict[str, Any]] = []
    for month in months:
        rows = [row for row in monthly if row["report_month"] == month]
        numeric = [row for row in rows if row["fields"].get("claimed") is not None]
        reward_rows = [row for row in rows if row["fields"].get("reward_value") is not None]
        rewards: dict[str, float] = defaultdict(float)
        for row in reward_rows:
            rewards[row["fields"]["reward_name"]] += row["fields"]["reward_value"]
        month_rows.append(
            {
                "month": month,
                "sites": len(rows),
                "numeric_sites": len(numeric),
                "claimed": sum(row["fields"]["claimed"] for row in numeric),
                "met": sum((row["fields"].get("met") or 0) for row in numeric),
                "reward_sites": len(reward_rows),
                "rewards": dict(rewards),
                "unknown": [row["site"] for row in rows if row["fields"].get("claimed") is None],
            }
        )

    latest_rows = [row for row in monthly if row["report_month"] == latest_month]
    latest_rows.sort(key=lambda row: row["site"])
    return {
        "months": month_rows,
        "latest_month": latest_month,
        "sites": len({row["site"] for row in monthly}),
        "message_count": len(monthly),
        "latest": latest_rows,
        "monthly": monthly,
        "all_records": monthly,
    }


def reward_text(row: dict[str, Any]) -> str:
    name = row["fields"].get("reward_name")
    value = row["fields"].get("reward_value")
    if value is None:
        return "—"
    return f"{name} {value:,.2f}"


def field_int(row: dict[str, Any], key: str) -> str:
    value = row["fields"].get(key)
    return "—" if value is None else str(value)


def note_text(row: dict[str, Any]) -> str:
    fields = row["fields"]
    if fields.get("claimed") is None and fields.get("popcorn") is not None:
        return f"爆米花 {fields['popcorn']:,.2f}"
    if fields.get("claimed") is None:
        return "只发通知，无认领数字"
    extras: list[str] = []
    if fields.get("retained") is not None:
        extras.append(f"保留 {fields['retained']}")
    if fields.get("deleted") is not None:
        extras.append(f"删除 {fields['deleted']}")
    return "；".join(extras) or "—"


def render_monthly(summary: dict[str, Any], old_audit: dict[str, dict[str, str]] | None = None) -> str:
    old_audit = old_audit or {}
    lines = [
        "# PT 站认领月报汇总",
        "",
        "这份报告由 `pt_claim/monthly_report.py` 生成，只读站内短讯详情，不登录站点、不发认领请求。",
        "",
        "## 覆盖情况",
        "",
        f"- 有可读月度认领结算消息的站：**{summary['sites']} 个**；消息：**{summary['message_count']} 条**。",
        f"- 最新结算月：**{summary['latest_month']}**。",
        "- 没有月报消息或收件箱打不开的站，不能据此反推为“没有认领”。",
        "",
        "## 月度汇总",
        "",
        "| 结算月 | 有月报站 | 可读认领数站 | 认领种子合计 | 达标合计 | 有奖励站 | 无数字站 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for item in summary["months"]:
        lines.append(
            f"| {item['month']} | {item['sites']} | {item['numeric_sites']} | "
            f"{item['claimed']} | {item['met']} | {item['reward_sites']} | "
            f"{'、'.join(item['unknown']) or '无'} |"
        )
    lines += [
        "",
        "说明：合计只统计正文给出“认领种子数”的站。不同站的奖励币种不同（魔力、工分、爆米花、幸运星等），报告保留币种，不做跨站混算。",
        "",
        f"## {summary['latest_month']} 逐站明细",
        "",
        "| 站点 | 旧审计结论 | 认领数 | 达标数 | 奖励 | 备注 |",
        "| --- | --- | ---: | ---: | --- | --- |",
    ]
    for row in summary["latest"]:
        old = old_audit.get(row["site"], {}).get("结论", "未记录")
        site = f"[{row['site']}]({row['message_url']})" if row.get("message_url") else row["site"]
        lines.append(
            f"| {site} | {old} | {field_int(row, 'claimed')} | {field_int(row, 'met')} | "
            f"{reward_text(row)} | {note_text(row)} |"
        )

    contradictions = [
        row for row in summary["latest"]
        if old_audit.get(row["site"], {}).get("结论") == "无入口"
        and (row["fields"].get("claimed") or 0) > 0
    ]
    lines += ["", "## 与旧“有/无认领”结论对照", ""]
    if contradictions:
        lines.append("旧审计明确写“无入口”的站里，以下站点被月报证实存在认领记录：")
        lines.append("")
        for row in contradictions:
            lines.append(
                f"- **{row['site']}**：{summary['latest_month']} 认领 {row['fields']['claimed']} 个；"
                f"[消息原文]({row['message_url']})。"
            )
        lines.append("")
        lines.append("这些站应改判为“有认领记录（月报确认）”，原“无入口”是旧快照的漏判或漏查。")
    else:
        lines.append("没有发现旧结论“无入口”但月报有认领数的站点。")

    zero_quota_rows = []
    for row in summary["latest"]:
        old = old_audit.get(row["site"], {})
        quota = str(old.get("配额/已认领") or "")
        if quota.startswith("0/") and (row["fields"].get("claimed") or 0) > 0:
            zero_quota_rows.append(row)
    if zero_quota_rows:
        lines.append("")
        lines.append("旧审计配额为 0、但最新月报已经出现认领数的站：")
        lines.append("")
        for row in zero_quota_rows:
            lines.append(
                f"- **{row['site']}**：旧记录 `{old_audit.get(row['site'], {}).get('配额/已认领', '')}`，"
                f"{summary['latest_month']} 月报认领 {row['fields']['claimed']} 个；"
                f"[消息原文]({row['message_url']})。"
            )
    else:
        lines.append("")
        lines.append("没有发现旧配额为 0、但最新月报已出现认领数的站。")
    lines += [
        "",
        "## 复核口径",
        "",
        "1. 只收标题为“YYYY-MM 认领结算”或“种子认领结算通知”的月度消息，排除公告、内测奖励。",
        "2. 每月结算消息按发送日期归属上一个月；例如 2026-12-01 的消息记为 2026-11 月报。",
        "3. 认领数取正文“认领种子数”；只显示“魔力已发放”或“爆米花 N”的通知不计入认领数。",
        "4. 这是消息侧证据，不替代认领页面/配额页面的实时核对。",
    ]
    return "\n".join(lines) + "\n"


def render_rewards(summary: dict[str, Any]) -> str:
    rows = [row for row in summary["monthly"] if row["fields"].get("reward_value") is not None]
    magic_all = [row for row in rows if row["fields"].get("reward_name") == "魔力"]
    magic = [row for row in magic_all if row["fields"]["reward_value"] > 0]
    magic_zero = [row for row in magic_all if row["fields"]["reward_value"] == 0]
    latest = [
        row for row in rows
        if row["report_month"] == summary["latest_month"] and row["fields"]["reward_value"] > 0
    ]
    lines = [
        "# PT 站月度奖励报告",
        "",
        "这份报告由 `pt_claim/monthly_report.py` 生成，和认领月报使用同一份消息详情。",
        "奖励值按站点原始币种保留，不对不同币种做跨站合计。",
        "",
        "## 魔力奖励（大于 0，按站点、按月）",
        "",
    ]
    if magic:
        lines += [
            "| 月份 | 站点 | 魔力值 | 认领数 | 达标数 |",
            "| --- | --- | ---: | ---: | ---: |",
        ]
        for row in sorted(magic, key=lambda x: (x["report_month"], x["site"])):
            lines.append(
                f"| {row['report_month']} | [{row['site']}]({row['message_url']}) | "
                f"{row['fields']['reward_value']:,.2f} | {field_int(row, 'claimed')} | {field_int(row, 'met')} |"
            )
        total_magic = sum(row["fields"]["reward_value"] for row in magic)
        lines += ["", f"大于 0 的魔力记录 **{len(magic)} 条**，金额合计 **{total_magic:,.2f}**。"]
    else:
        lines.append("没有识别到大于 0 的魔力奖励值。")
    if magic_zero:
        sites = "、".join(sorted({row["site"] for row in magic_zero}))
        lines += ["", f"另有 **{len(magic_zero)} 条**魔力奖励为 0.00 的记录，涉及：{sites}。"]

    other = [row for row in latest if row["fields"].get("reward_name") != "魔力"]
    lines += [
        "",
        f"## {summary['latest_month']} 其他奖励（大于 0）",
        "",
    ]
    if other:
        lines += [
            "| 站点 | 币种 | 奖励值 | 认领数 | 达标数 |",
            "| --- | --- | ---: | ---: | ---: |",
        ]
        for row in sorted(other, key=lambda x: x["site"]):
            lines.append(
                f"| [{row['site']}]({row['message_url']}) | {row['fields']['reward_name']} | "
                f"{row['fields']['reward_value']:,.2f} | {field_int(row, 'claimed')} | {field_int(row, 'met')} |"
            )
    else:
        lines.append("没有识别到其他币种的正奖励值。")

    lines += [
        "",
        "## 说明",
        "",
        "- 魔力为 0.00 的记录仍在认领月报里保留，本奖励报告只列大于 0 的金额，避免被清零行淹没。",
        "- 只显示“魔力已发放”而没有金额的通用通知不会进入本表。",
        "- 奖励金额来自短讯正文；如果站点改模板，需要同步更新 `extract_reward()`。",
    ]
    return "\n".join(lines) + "\n"


def generate_reports(
    details_path: Path,
    md_path: Path,
    json_path: Path,
    reward_md_path: Path | None = None,
    old_audit_path: Path | None = None,
    latest_month: str | None = None,
) -> dict[str, Any]:
    records = load_records(Path(details_path))
    old_audit = load_old_audit(Path(old_audit_path)) if old_audit_path else {}
    summary = build_summary(records, latest_month=latest_month)
    md_path = Path(md_path)
    json_path = Path(json_path)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(render_monthly(summary, old_audit), encoding="utf-8")
    public_summary = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "months": summary["months"],
        "latest_month": summary["latest_month"],
        "sites": summary["sites"],
        "message_count": summary["message_count"],
        "latest": [
            {
                "site": row["site"],
                "month": row["report_month"],
                "claimed": row["fields"].get("claimed"),
                "met": row["fields"].get("met"),
                "reward_name": row["fields"].get("reward_name"),
                "reward_value": row["fields"].get("reward_value"),
                "old_conclusion": old_audit.get(row["site"], {}).get("结论", ""),
                "message_url": row.get("message_url", ""),
            }
            for row in summary["latest"]
        ],
    }
    json_path.write_text(json.dumps(public_summary, ensure_ascii=False, indent=1), encoding="utf-8")
    if reward_md_path:
        reward_md_path = Path(reward_md_path)
        reward_md_path.parent.mkdir(parents=True, exist_ok=True)
        reward_md_path.write_text(render_rewards(summary), encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 PT 站月度认领/奖励报告")
    parser.add_argument("--details", type=Path, default=DEFAULT_DETAILS)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--json", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--rewards", type=Path, default=DEFAULT_REWARDS)
    parser.add_argument("--old-audit", type=Path, default=DEFAULT_OLD_AUDIT)
    parser.add_argument("--latest-month", default="")
    args = parser.parse_args()

    summary = generate_reports(
        args.details,
        args.out,
        args.json,
        reward_md_path=args.rewards,
        old_audit_path=args.old_audit,
        latest_month=args.latest_month or None,
    )
    print(f"月报：{args.out}")
    print(f"汇总 JSON：{args.json}")
    print(f"奖励报告：{args.rewards}")
    print(f"站点 {summary['sites']} 个，月度消息 {summary['message_count']} 条，最新 {summary['latest_month']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
