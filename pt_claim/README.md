# PT 认领与登录态检查

这是 `qbittorrent-pt-toolkit` 里的 PT 子模块，做三件事：

1. 检查 MoviePilot 里各 PT 站的**浏览器真实登录态**（不是只看 Cookie）。
2. 巡检各站有没有认领入口，并把正在做种的种子批量认领；认领后用站点侧数据复核，不只信脚本自己的 `+N`。
3. 检测全部 PT 站的**站免情况**（限时全站免、捐赠/众筹进度、站免池进度），只读首页与池页面，不做任何写操作。

## 文件

| 文件 | 作用 |
| --- | --- |
| `wb_login_check.py` | 用 Kimi WebBridge 打开站点，判断浏览器里是否已登录，输出 JSON/CSV |
| `summarize_login.py` | 把登录态 JSON 汇总成中文报告，直接列出异常站点 |
| `pt_claim.py` | NexusPHP 配额型、认领池型站点巡检与批量认领 |
| `claim_viewclaims.py` | 猫站/学校这类 `viewclaims.php` 型认领，带认领前后总数复核 |
| `verify_claims.py` | 拿历史报告回站点对账，检查报告里的 `+N` 是否真实 |
| `monthly_report.py` | 从站内短讯详情生成月度认领/奖励报告，可重复运行 |
| `tangpt_redpacket.py` | 唐PT 红包领取：支持无头 HTTP 模式（Cookie + 站点 PoW 降级校验，计划任务默认）和 Kimi WebBridge 浏览器模式 |
| `cookiecloud.py` | CookieCloud 客户端：拉取并解密站点 Cookie，写回唐PT 的 `sites_edge.yaml`（纯 Python AES，无额外依赖） |
| `site_free_check.py` | 检测全部 PT 站的站免情况：限时全站 FREE/2X Free、站免捐赠/众筹进度、站免池进度与登录态异常，支持飞书卡片推送 |
| `feishu_notify.py` | 飞书自定义机器人卡片构建与发送（HMAC 签名、curl + requests 双通道、卡片失败回退纯文本、Webhook 脱敏） |
| `site_free_check.bat` | 一键运行站免检测的批处理入口（无凭据，支持透传参数） |
| `tests/test_site_free_check.py` | 站免日期区间、进度、倒计时、站免池和登录态判定的单元测试 |
| `tests/test_feishu_notify.py` | 飞书卡片构建、截断、签名、Webhook 优先级与脱敏回退测试 |
| `tangpt_redpacket_daily.ps1` | 计划任务 `TangPT_RedPacket_Daily` 每天 00:00 调用的启动脚本 |
| `reports/MONTHLY_REPORT_20261213.md` | 2026-06～2026-11 月度认领汇总和逐站明细 |
| `reports/MONTHLY_REWARD_REPORT_20261213.md` | 同期魔力/工分/爆米花等奖励报告 |
| `reports/VERIFICATION.md` | 2026-12-13 批量认领结果对账记录 |
| `reports/CLAIM_RECHECK_20261213.md` | 月报改判 4 个站后的认领复核和站点链接 |
| `reports/DUBHE_CLAIM_IDS_20261213.md` | 天枢累计 331 个认领种子的详情页链接清单 |
| `reports/LOGIN_CHECK.md` | 2026-12-13 浏览器登录态检查结果和异常站清单 |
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

实测猫站旧报告写 `+68`，站点从 7 条变 83 条，实际 `+76`；学校报告写 `+95`，站点实际 101 条。说明**必须用站点侧数据复核**。详细对账见 [`reports/VERIFICATION.md`](reports/VERIFICATION.md)。

NexusPHP 配额型认领后，`pt_claim.py` 会重新读一次个人配额，写入 `quota_before` / `quota_after` / `verified_delta`；配额没涨就说明报告不可信。

## 站内短讯月报

`monthly_report.py` 是独立功能，不登录站点，只读消息详情 JSON。以后重新抓一份详情，换 `--details` 就能重跑：

```powershell
python pt_claim\monthly_report.py `
  --details pt_claim\logs\messages_details_all_20261213.json `
  --out pt_claim\reports\MONTHLY_REPORT_20261213.md `
  --json pt_claim\logs\messages_monthly_summary_20261213.json `
  --rewards pt_claim\reports\MONTHLY_REWARD_REPORT_20261213.md `
  --old-audit D:\workspace\reseedhound-rs\deploy\logs\claim_audit_mp_20261213.csv
```

它做三件事：

1. 只识别“YYYY-MM 认领结算”或“种子认领结算通知”，排除公告和内测奖励。
2. 解析认领种子数、达标数、保留/删除数，以及魔力、工分、爆米花、幸运星、法钱、蟹币、啤酒瓶等奖励。
3. 生成月度汇总、最新月逐站明细和单独的奖励报告；不同币种不跨站混算。

奖励为 0 的记录仍保留在认领月报里，单独的奖励报告只列大于 0 的金额，避免被清零行淹没。解析测试：

```powershell
python -m unittest pt_claim.tests.test_monthly_report -v
```

## 唐PT 红包领取

默认用 `--http` 无头模式：先按 `pt_claim/config.yaml` 的 `cookiecloud:` 段从 CookieCloud 拉取并解密唐PT Cookie（`www.tangpt.top` 或 `tangpt.top` 域名匹配，算法与 reseedhound 一致：`md5("{uuid}-{password}")` 前 16 位口令，兼容 legacy 与 aes-128-cbc-fixed），写回 `pt_claim/data/sites_edge.yaml` 里唐PT 条目的 `cookie` 字段，再直接调用站点红包接口；遇到 `antibot_required` 时申请 `fallback=1` 的 PoW 挑战，本地算完 nonce 后换取校验令牌再领取，不启动浏览器、不依赖 Kimi WebBridge。若站点要求 Turnstile 或 `require_confirm`（「本人操作，非脚本自动点击」），脚本不会代勾，按人工验证退避或停止。

CookieCloud 同步失败时只告警，继续使用 `sites_edge.yaml` 现有 Cookie；守护过程中 Cookie 临近过期（600 秒内）或站点返回登录失效时会自动重新拉取 CookieCloud，更新后 10 秒重试，连续 3 次仍失败才停止并推飞书卡片。设置 `--no-cookiecloud` 可关闭自动拉取，只用 `--cookie-file`。

```powershell
# 单次（无头 HTTP）
python pt_claim\tangpt_redpacket.py --http --max 20 --min-delay 6 --max-delay 10

# 守护：巡检到 23:59，无红包时 180 秒一轮
python pt_claim\tangpt_redpacket.py --http --watch --until 23:59 --idle-interval 180 --stall-cooldown 45 --batch-max 20

# 可选：--cookie-file 指定别的 Cookie 文件；--cookiecloud-config 指定配置；--no-cookiecloud 禁用自动同步；不加 --http 则沿用 Kimi WebBridge 浏览器 UI 模式
```

`pt_claim/config.yaml` 里的 CookieCloud 配置（该文件已忽略，不提交，凭据从 reseedhound 配置复制）：

```yaml
cookiecloud:
  enable: true
  url: http://127.0.0.1:8082/cookie
  uuid: <你的 uuid>
  password: <你的 password>
```

Windows 计划任务 `TangPT_RedPacket_Daily` 每天 00:00 调用 `pt_claim/tangpt_redpacket_daily.ps1`：先按 PID 文件防重入，默认带 `--http` 后台启动守护进程（不再检查 `127.0.0.1:10086` WebBridge 端口）；需要临时切回浏览器模式时手动执行 `tangpt_redpacket_daily.ps1 -Browser`。守护结束（到达截止时间、达到每日 300 上限、登录失效或连续需要人工）会推一条飞书卡片。

无头模式若 CookieCloud 也不可用，登录态只剩 `sites_edge.yaml` 的 Cookie；失效时日志会记录“站点登录状态已失效”，需手动更新该条目后重启守护。

运行文件都在 `.gitignore` 排除的目录里，不要提交：

- `pt_claim/logs/tangpt_redpacket.log`：当前日志，跨天自动归档为 `tangpt_redpacket.YYYY-MM-DD.log`
- `pt_claim/logs/tangpt_redpacket.scheduler.log`：计划任务调度日志
- `pt_claim/logs/tangpt_redpacket.pid`：守护进程 PID
- `pt_claim/data/tangpt_http_state.json`：无头模式的设备 ID 与校验令牌缓存
- `pt_claim/data/tangpt_feishu_webhook.txt`：飞书机器人 Webhook，单行 URL

解析、判定、CookieCloud 解密和无头请求逻辑的测试：

```powershell
python -m unittest pt_claim.tests.test_tangpt_redpacket pt_claim.tests.test_cookiecloud -v
```

## 检测全部 PT 站站免情况

默认读取 `pt_claim/data/sites_edge.yaml`（CookieCloud 每日同步，Cookie 更新鲜），不存在时回落 `pt_claim/sites_mp.yaml`；并发只读各站首页，必要时补抓一次站免池页面，不会捐赠、领奖或改动种子。

```powershell
# 全站检测（一键或命令行均可）
pt_claim\site_free_check.bat
python pt_claim\site_free_check.py --workers 10 --timeout 15

# 只查指定站点
python pt_claim\site_free_check.py --only "13City,猫站,学校,PTzone,太乙"

# 指定未来站免的预告窗口天数（默认 60 天）
python pt_claim\site_free_check.py --days-ahead 90

# 502/503/504 或网络抖动自动重试（默认重试 2 次，--retries 0 关闭），避免我的pt 等偶发 503 漏出主表
python pt_claim\site_free_check.py --retries 2
```

输出：

- `pt_claim/reports/SITE_FREE_CHECK.md`：按「生效中 / 即将开启 / 捐赠进度 / 站免池 / 无站免 / 登录失效 / 访问异常」分组的中文报告。
- `pt_claim/logs/site_free_check.json`：逐站结构化明细（含时间区间、证据片段、进度百分比、池进度）；`pt_claim/logs/` 已忽略，不入库。

识别规则覆盖四类真实写法：

1. 日期区间与站免语义绑定，如 `2026.12.20~~2026.12.31 全站种子FREE`、`即将生效的全站 [2X Free] 时间：...`、`站免至4月16日0时`。
2. 首页明确写「全站 Free 生效中」但无日期的横幅，以及 JS 倒计时 `promoTime`（如 OldToons）；静态写「生效中」但日期已过的历史公告不会误判为生效。
3. 站免捐赠 / 众筹进度百分比（如 13City `站免捐赠: [捐赠进度：77.17%]`）。
4. 站免池入口及进度（如猫站、熊猫高清、躺平、织梦、PlayLet、HDVIDEO），自动兼容 `sitefreepool.php`、`freeleech_pool.php`、`magic_pool.php` 等自定义路径。

### 飞书卡片推送

默认解析到 Webhook 就会在生成报告后自动推送一张 **Card JSON 2.0** 交互卡片；推送失败只告警、不影响脚本退出码，卡片发送失败会自动回退纯文本。卡片包含：宽屏彩色标题（有生效站免为绿色、仅有预告为青色、其余为蓝色）、四格核心指标、生效中站点原生表格（带站点超链接、按截止时间从近到远排序并计算剩余时长，最多 15 行）、即将开启窗口表格、站免池/捐赠进度表格（两列 `站点 | 进度`，行内代码等宽块进度条 `█░` 带 1/8 细分刻度并与百分比同行，不折行），以及合并的登录失效/访问异常表格。**所有表格列一律左对齐**。页脚使用 `text_size: "notation"` 小字（2.0 不支持 `note` 组件）。

> 为什么必须用 Card JSON 2.0：飞书 1.0 卡片的 `lark_md` 只支持 Markdown 子集，不支持表格，会把 `| --- |` 原样输出；2.0 结构为顶层 `"schema": "2.0"` + `"body": {"elements": [...]}`，其 `markdown` 组件才能原生渲染表格（单卡表格组件控制在 5 个以内，本脚本最多 4 个）。

Webhook 解析优先级：`--feishu-webhook` > 环境变量 `SITE_FREE_FEISHU_WEBHOOK` / `FEISHU_WEBHOOK` > `pt_claim/config.yaml` 的 `feishu.webhook` > `pt_claim/data/feishu_webhook.txt`（单行 URL）> 复用 `pt_claim/data/tangpt_feishu_webhook.txt`（唐PT 已配置的机器人）。以上都未配置则跳过推送。

签名 Secret（可选，机器人开了「签名校验」才需要）优先级：`--feishu-secret` > 环境变量 `SITE_FREE_FEISHU_SECRET` / `FEISHU_SECRET` > `config.yaml` 的 `feishu.secret`。

```yaml
# pt_claim/config.yaml（已 gitignore）可选配置：
feishu:
  webhook: https://open.feishu.cn/open-apis/bot/v2/hook/xxxx
  secret: ""   # 未开启签名校验可留空
```

```powershell
# 关闭本次推送（用于本地试跑/部分站点测试）
python pt_claim\site_free_check.py --no-push
python pt_claim\site_free_check.py --only "LaJiDui,我的pt" --no-push

# 指定另一个群机器人或签名 Secret 推送
python pt_claim\site_free_check.py --feishu-webhook "https://open.feishu.cn/open-apis/bot/v2/hook/xxxx" --feishu-secret "xxx"
```

发送通道参考 SeedHound / ai-ide-daily-checkin 实战做法：优先 `curl`（Windows 自动加 `--ssl-no-revoke` 避免证书吊销离线检查失败），失败后回退 `requests`；Webhook 不会硬编码进代码或完整打印到报错日志中。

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
