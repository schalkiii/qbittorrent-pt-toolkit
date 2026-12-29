# qbittorrent-pt-toolkit

qBittorrent Web API 运维脚本与 PT 站点工具集：跳过种子校验、tracker 错误分类打标签、tracker 域名批量替换，以及 PT 站点登录态检查、认领、站内短讯月报和唐PT 红包领取。

## 目录

```text
.
├── qbtools/                 # qBittorrent Web API 脚本
│   ├── qb_auth.py
│   ├── qbittorrent-skip-hash-check.py
│   ├── qbittorrent-tracker-tagger.py
│   └── qbittorrent-tracker-url-replacer.py
├── pt_claim/                # PT 站点登录态、认领、月报与唐PT 红包
│   ├── pt_claim.py
│   ├── wb_login_check.py
│   ├── monthly_report.py
│   ├── cookiecloud.py
│   ├── tangpt_redpacket.py
│   ├── tangpt_redpacket_daily.ps1
│   ├── tests/
│   ├── tools/
│   └── reports/             # 历史审计和月报成稿
├── docs/
│   └── qbtools.md           # qBittorrent 脚本详细说明
├── outputs/                 # 本机运行产物，已在 .gitignore 排除
├── README.md
├── AGENTS.md
└── GOAL.md
```

`pt_claim/config.yaml`、`pt_claim/data/`、`pt_claim/logs/`、`outputs/`、三个带连接凭据的 `.bat` 和导出的 Excel/JSON 都在 `.gitignore` 排除，不要提交。

GitHub 仓库名已改为 [`qbittorrent-pt-toolkit`](https://github.com/schalkiii/qbittorrent-pt-toolkit)；本机目录仍保留 `D:\workspace\qbittorrent-skip-hash-check`，避免打断已有快捷方式和终端。

## 快速开始

```powershell
python -m pip install -r requirements.txt

# qBittorrent：先预览，确认后再执行
python qbtools\qbittorrent-skip-hash-check.py --host http://127.0.0.1:8080 --token qbt_xxx --filter checking --out checking.xlsx

# 4.6.7 已完成种子迁回 5.3.0 + 跨站辅种 skip-hash 恢复（默认预演，--execute 执行）
python qbtools\qbittorrent-migrate-restore.py

# PT 认领：先巡检或演练
python pt_claim\pt_claim.py survey --sites pt_claim\sites_mp.yaml --config pt_claim\config.yaml
python pt_claim\pt_claim.py claim --sites pt_claim\sites_mp.yaml --config pt_claim\config.yaml --dry-run

# PT 月报：只读消息详情，不登录站点
python pt_claim\monthly_report.py

# PT 站免检测：只读首页，输出 reports/SITE_FREE_CHECK.md，并推送飞书卡片（--no-push 可关闭）
python pt_claim\site_free_check.py

# 测试
python -m unittest discover -s pt_claim\tests -v
```

## 模块说明

- qBittorrent 脚本的鉴权、跳过校验、Tracker Tagger 和 Tracker URL Replacer 用法，见 [`docs/qbtools.md`](docs/qbtools.md)。
- PT 登录态检查、认领、站点侧复核、月报、站免检测和唐PT 红包，见 [`pt_claim/README.md`](pt_claim/README.md)。
- 2026-12-13 的认领复核和月报成稿在 [`pt_claim/reports/`](pt_claim/reports/)。

## 约定

- qBittorrent 实测版本为 v5.3.0，参数改名、异步删除和 202/409 返回码的坑写在 `AGENTS.md` 和 `docs/qbtools.md`，改脚本前先看。
- PT 认领结果以站点认领页或 `viewclaims.php` 的实际数字为准，不只信脚本返回的 `+N`。
- 本地运行产物（Excel、备份 JSON、日志）可能含 passkey 或 Cookie，默认不入库。
