#!/usr/bin/env python3
"""把 MoviePilot 里的站点（含 Cookie）导出成 pt_claim.py 能直接读的 YAML。

MoviePilot 的站点存在 PostgreSQL 的 site 表里，Cookie 是明文。
本脚本不启动 MoviePilot 后端，直接读库，适合后端没开/502 时使用。

用法（用 MoviePilot 自带的 Python，里面有 psycopg2）：
  C:\\CommonTools\\MoviePilot-v3\\runtime\\venv\\Scripts\\python.exe ^
    pt_claim\\tools\\mp_sites_export.py

默认读取：
  C:\\CommonTools\\MoviePilot-v3\\server\\MoviePilot-V3\\config\\app.env
输出：
  pt_claim\\sites_mp.yaml
"""

from __future__ import annotations

import argparse
import collections
from pathlib import Path

import psycopg2
import yaml

PKG = Path(__file__).resolve().parent.parent
DEFAULT_ENV = Path(
    r"C:\CommonTools\MoviePilot-v3\server\MoviePilot-V3\config\app.env"
)
DEFAULT_OUT = PKG / "sites_mp.yaml"


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("'\"")
    return values


def main() -> int:
    parser = argparse.ArgumentParser(description="导出 MoviePilot 站点清单")
    parser.add_argument("--env", type=Path, default=DEFAULT_ENV)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--include-inactive", action="store_true", help="包含 is_active=false 的站"
    )
    args = parser.parse_args()

    env = read_env(args.env)
    conn = psycopg2.connect(
        host=env.get("DB_POSTGRESQL_HOST", "127.0.0.1"),
        port=int(env.get("DB_POSTGRESQL_PORT", "5432")),
        dbname=env.get("DB_POSTGRESQL_DATABASE", "moviepilot"),
        user=env.get("DB_POSTGRESQL_USERNAME", "moviepilot"),
        password=env.get("DB_POSTGRESQL_PASSWORD", ""),
    )
    cur = conn.cursor()
    cur.execute(
        "select id,name,domain,url,cookie,is_active from site order by id"
    )
    rows = cur.fetchall()
    conn.close()

    names = collections.Counter(row[1] for row in rows)
    sites = []
    for _sid, name, domain, url, cookie, active in rows:
        if not active and not args.include_inactive:
            continue
        if not cookie or len(cookie.strip()) < 20:
            continue
        label = name if names[name] == 1 else f"{name}({domain})"
        sites.append(
            {
                "name": label,
                "enabled": True,
                "url": url.rstrip("/"),
                "passkey": "",
                "api_url": "",
                "cookie": cookie.strip(),
            }
        )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        yaml.safe_dump({"sites": sites}, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    print(f"导出 {len(sites)} 个站点 -> {args.out}")
    print(
        f"（MoviePilot 共 {len(rows)} 条，"
        f"停用 {sum(1 for r in rows if not r[5])} 条，"
        f"无 Cookie {sum(1 for r in rows if r[5] and (not r[4] or len(r[4].strip()) < 20))} 条）"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
