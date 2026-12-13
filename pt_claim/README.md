# PT 认领与登录态检查

这是 `qbittorrent-skip-hash-check` 里的 PT 子模块，做两件事：

1. 检查 MoviePilot 里各 PT 站的**浏览器真实登录态**（不是只看 Cookie）。
2. 巡检各站有没有认领入口，并把正在做种的种子批量认领；认领后用站点侧数据复核，不只信脚本自己的 `+N`。

## 文件

| 文件 | 作用 |
| --- | --- |
| `wb_login_check.py` | 用 Kimi WebBridge 打开站点，判断浏览器里是否已登录，输出 JSON/CSV |
| `summarize_login.py` | 把登录态 JSON 汇总成中文报告，直接列出异常站点 |
| `pt_claim.py` | NexusPHP 配额型、认领池型站点巡检与批量认领 |
| `claim_viewclaims.py` | 猫站/学校这类 `viewclaims.php` 型认领，带认领前后总数复核 |
| `verify_claims.py` | 拿历史报告回站点对账，检查报告里的 `+N` 是否真实 |
| `VERIFICATION.md` | 2026-12-13 批量认领结果对账记录 |
| `LOGIN_CHECK.md` | 2026-12-13 浏览器登录态检查结果和异常站清单 |
| `wb_audit.py` | 逐站翻页面找认领入口，专治“首页看不出来”的站 |
| `claim_all.ps1` | 一键导出 MoviePilot 站点 → 登录态检查可单独跑 → 认领 |
| `tools/mp_sites_export.py` | 从 MoviePilot PostgreSQL 导出站点 Cookie |

## 安装

```powershell
pip install requests pyyaml
# 只有跑 tools/mp_sites_export.py 才需要 psycopg2，建议用 MoviePilot 自带 Python
```

`config.yaml`、`sites_mp.yaml`、`logs/`、`data/` 都含 Cookie / API key，已在仓库 `.gitignore` 排除，不要提交。

`config.yaml` 格式：

```yaml
downloader:
  url: http://192.168.10.111:9091
  api_key: qbt_xxx
  bt_backup: 'C:\CommonTools\qBittorrent_5.3.0_portable\Profile\qBittorrent\data\BT_backup'
```

## 检查浏览器登录态

先确认 WebBridge 健康：

```powershell
~/.kimi-webbridge/bin/kimi-webbridge status
```

本机要检查的是 `C:\CommonTools\Edge\App\msedge.exe` 便携版（数据目录 `C:\CommonTools\Edge\Data`），不是系统安装版 Edge。启动便携版后，WebBridge 才会读到正确的 Cookie；如果同时开着别的 Edge，先在任务管理器里关掉错误实例。

全部站点顺序检查，单站约 7–30 秒，122 站大约 20–40 分钟；可以先用 `--only` 抽查，或分批 `--start/--limit` 跑。

```powershell
cd D:\workspace\qbittorrent-skip-hash-check

# 全部站点
python pt_claim\wb_login_check.py

# 只查两个站
python pt_claim\wb_login_check.py --only "猫站,学校" --out pt_claim\logs\login_test.json

# 断点续跑：同一个 --out 会跳过已有结果，加 --refresh 才全部重查
python pt_claim\wb_login_check.py --start 40 --limit 20 --out pt_claim\logs\login_part.json

# 汇总异常站点
python pt_claim\summarize_login.py --report pt_claim\logs\login_check_20261213.json
```

如果连续多个站都报 `Another browser extension has opened its own panel`，是浏览器里的密码管理器/翻译弹层挡住了 WebBridge，不是站点 Cookie 失效；执行 `kimi-webbridge restart` 后重跑这些站。

状态含义：

| status | 含义 |
| --- | --- |
| `ok` | 页面有退出链接/用户链接，浏览器已登录 |
| `login_required` | 页面是登录页，浏览器登录态失效 |
| `cloudflare` | 卡在 Cloudflare 验证页 |
| `ddos_guard` | 卡在 DDoS-Guard 验证页 |
| `timeout` | 页面加载超时 |
| `unreachable` | 域名解析/连接失败 |
| `extension_blocked` | 页面被其它浏览器扩展面板挡住，无法判定 |
| `maintenance` | 站点维护/关闭 |
| `unknown` | 页面打开了，但没识别出登录标记 |

脚本不会把 `Cookie 失效` 和 `浏览器没登录` 混为一谈：`pt_claim.py` 用 Cookie 发 HTTP 请求，`wb_login_check.py` 用真实浏览器会话。

## 认领

```powershell
# 巡检：哪些站有入口、配额用了多少
python pt_claim\pt_claim.py survey --sites pt_claim\sites_mp.yaml --config pt_claim\config.yaml

# 演练
python pt_claim\pt_claim.py claim --sites pt_claim\sites_mp.yaml --config pt_claim\config.yaml --dry-run

# 真认领
python pt_claim\pt_claim.py claim --sites pt_claim\sites_mp.yaml --config pt_claim\config.yaml --apply --max-claims-per-site 30
```

猫站/学校：

```powershell
python pt_claim\claim_viewclaims.py --site "学校" --max-claims 200
python pt_claim\claim_viewclaims.py --site "猫站" --tids-file pt_claim\data\pterclub_tids_page0.json --max-claims 100
```

猫站的做种列表对 `requests` 返回 403，所以猫站要先用浏览器或 `wb_audit.py` 导出 tid 到 JSON 数组。

## 复核“批量脚本”的结果

批量脚本（包括油猴脚本）报 `+N` 不一定可靠：页面可能返回确认弹窗、脚本把“确认”当失败、或者实际根本没提交。认领后要回站点数一遍。

`claim_viewclaims.py` 现在会自动记录：

- `before_total`：认领前站点已认领数
- `after_total`：认领后站点已认领数
- `verified_delta`：站点实际增量
- `claimed`：脚本自己数的成功数

两者不一致会打印警告。历史报告可以单独对账：

```powershell
python pt_claim\verify_claims.py `
  --report pt_claim\logs\viewclaims_猫站.json `
  --baseline "猫站=7"
```

实测猫站旧报告写 `+68`，站点从 7 条变 83 条，实际 `+76`；学校报告写 `+95`，站点实际 101 条。说明**必须用站点侧数据复核**。详细对账见 [`VERIFICATION.md`](VERIFICATION.md)。

NexusPHP 配额型认领后，`pt_claim.py` 会重新读一次个人配额，写入 `quota_before` / `quota_after` / `verified_delta`；配额没涨就说明报告不可信。

## 一键

```powershell
# 先演练
powershell -ExecutionPolicy Bypass -File pt_claim\claim_all.ps1 -DryRun

# 真跑
powershell -ExecutionPolicy Bypass -File pt_claim\claim_all.ps1 -MaxPerSite 30 -Workers 2

# 不重新导出 MoviePilot 站点
powershell -ExecutionPolicy Bypass -File pt_claim\claim_all.ps1 -SkipExport
```

`claim_all.ps1` 不会自动跑 `wb_login_check.py`，因为登录态检查要开浏览器、比较慢；需要时单独跑。
