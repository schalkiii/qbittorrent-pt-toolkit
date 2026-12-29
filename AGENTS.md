# AGENTS.md

## 项目定位

qBittorrent WebAPI 批量运维脚本集：跳过种子校验、按 tracker 错误分类打标签、批量替换 tracker 域名；同时包含 PT 站点登录态检查、认领、全站站免检测和站内短讯月报。

## 怎么跑起来

```powershell
python -m pip install -r requirements.txt

# qBittorrent：支持 API token（>=5.2.0，推荐）或 用户名+密码，token 优先
python qbtools\qbittorrent-skip-hash-check.py --host http://192.168.10.111:9091 --token qbt_xxx --filter checking --out checking.xlsx

# PT 认领：先巡检或演练
python pt_claim\pt_claim.py survey --sites pt_claim\sites_mp.yaml --config pt_claim\config.yaml
python pt_claim\pt_claim.py claim --sites pt_claim\sites_mp.yaml --config pt_claim\config.yaml --dry-run

# PT 月报、站免检测与测试
python pt_claim\monthly_report.py
python pt_claim\site_free_check.py
python -m unittest discover -s pt_claim\tests -v
```

`.bat` 一键脚本含连接凭据，已在 `.gitignore` 中排除，不入库。

## 技术栈

Python 3 + requests + pandas + openpyxl；PT 认领模块另用 PyYAML，浏览器操作走 Kimi WebBridge，唐PT 红包计划任务默认走无头 HTTP（从 CookieCloud 自动同步 Cookie + 站点 PoW 降级校验）。qB 脚本没有独立测试；PT 子模块有 `unittest` 纯逻辑测试，共 70 条。

## 目录与约定

| 路径 | 作用 |
|---|---|
| `qbtools/qb_auth.py` | 共享鉴权模块，`QBClient` 封装全部 HTTP 调用 |
| `qbtools/qbittorrent-skip-hash-check.py` | 跳过校验 / 解除强制做种（删除后重导入） |
| `qbtools/qbittorrent-tracker-tagger.py` | 按 tracker 错误信息分类打标签（7 类，只打标签不删除） |
| `qbtools/qbittorrent-tracker-url-replacer.py` | 批量替换 tracker 域名，保留 passkey |
| `docs/qbtools.md` | qBittorrent 三个脚本的详细用法和参数说明 |
| `pt_claim/wb_login_check.py` | 用 Kimi WebBridge 检查浏览器真实登录态，输出 JSON/CSV |
| `pt_claim/summarize_login.py` | 把登录态 JSON 汇总成中文异常清单 |
| `pt_claim/pt_claim.py` | NexusPHP/认领池巡检与批量认领，认领后核对个人配额 |
| `pt_claim/claim_viewclaims.py` | `viewclaims.php` 型认领，记录认领前后站点总数 |
| `pt_claim/verify_claims.py` | 拿认领报告回站点对账，不只信脚本 `+N` |
| `pt_claim/monthly_report.py` | 从站内短讯详情生成月度认领/奖励报告，可重复运行 |
| `pt_claim/tangpt_redpacket.py` | 唐PT 红包领取：`--http` 无头模式（CookieCloud/ Cookie + 站点 PoW 降级校验）或 Kimi WebBridge 浏览器 UI，支持单次和守护 |
| `pt_claim/cookiecloud.py` | CookieCloud 客户端：拉取并解密 Cookie，写回 `sites_edge.yaml`（纯 Python AES） |
| `pt_claim/site_free_check.py` | 全 PT 站站免检测：限时全站免、捐赠/众筹进度、站免池进度（只读首页与池页面），默认推送飞书卡片（`--no-push` 关闭） |
| `pt_claim/feishu_notify.py` | 飞书 Card JSON 2.0 卡片构建与发送（原生 Markdown 表格、等宽块 `█░` 1/8 细分进度条与百分比同行）：HMAC 签名、curl（Windows `--ssl-no-revoke`）+ requests 兜底、卡片失败回退文本、Webhook 脱敏且不影响退出码 |
| `qbtools/qbittorrent-migrate-restore.py` | 4.6.7 已完成种子迁回 5.3.0（默认全站，仅留 `--exclude-tracker` 如 star-space）+ 严格布局核验后 skip-hash 恢复同种跨站辅种；`--organize-j` 先把 J 盘种子 setLocation 到分类目录再迁；默认 dry-run，`--execute` 执行 |
| `pt_claim/tangpt_redpacket_daily.ps1` | 计划任务 `TangPT_RedPacket_Daily` 每天 00:00 的启动脚本 |
| `pt_claim/claim_all.ps1` | PT 认领一键入口 |
| `pt_claim/reports/` | 历史登录态检查、认领复核和月报成稿 |

PT 子模块的配置、Cookie、日志都在 `pt_claim/` 下，已在 `.gitignore` 排除；细节看 `pt_claim/README.md`。`qbtools/` 下放 qB 脚本，`docs/` 下放跨模块文档。

## 必守的坑（下次别再踩）

- **成功判定用 2xx，不要写死 200**：该版本 `auth/login` 与 `torrents/editTracker` 成功均返回 **204** 且响应体为空。
- **tracker 错误状态码不要写死 4**：实测 v5.3.0 中错误状态可能是 **5**，错误判定统一用 `status >= 4`。
- **token 鉴权必须 `Authorization: Bearer`**：实测 `X-API-Key` 头在 v5.3.0 返回 403。
- **token 不能用于 `auth/` 端点**（403），验证 token 改为探测 `/api/v2/app/version`。
- **`editTracker` 参数是 `hash` + `url`（旧地址）+ `newUrl`**：`origUrl` 属于 editWebSeed，别混用。
- **跳过校验的参数名在 5.3.0 变了**：`torrents/add` 的 `skip_checking` 改名 `seedMode`，且服务端对不认识的参数**静默忽略**（HTTP 依然成功）。新旧名字必须一起发。
- **`paused` 在 5.3.0 改名 `stopped`**：不发时跟随全局偏好 `add_stopped_enabled`（本机为 `true`），种子会被直接加成 `stoppedUP`，即用户看到的「暂停状态」。同样双发，并显式置 `false`。
- **`torrents/delete` 是异步的**：`removeTorrent` 只把种子摘出会话，libtorrent 移除完成前重加同 hash 会被 `duplicate_is_error` 静默丢弃（上游 #24367）。必须轮询 `torrents/info?hash=` 确认消失后再重加。
- **`torrents/add` 现在返回 JSON 计数**：`success_count`/`failure_count`/`pending_count`/`added_torrent_ids`；有 pending 时 HTTP **202**，一条都没加时 **409**。只判 `== 200` 会把成功当失败。
- **AutoTMM 打开时不要发 `savepath`**：服务端见 `savepath` 会隐式关闭 AutoTMM（`initLoadTorrentParams`），改发 `autoTMM=true`。
- Windows 控制台是 GBK，脚本打印 emoji 前必须 `sys.stdout.reconfigure(encoding='utf-8', errors='replace')`。
- 大量种子（4 万+）时全量 `torrents/info` 约 89MB，服务端繁忙需 10-30s；复核必须用 `torrents/info?hashes=` 按 50 个分片，勿拉全量。
- **不要逐条轮询等待**：跳过校验采用批量流水线（先全部 add、再整批收敛复核），每轮只查未定论的 hash；逐条复核会让 N 个 0.5s 等待窗口相加。
- 服务端大量种子同时校验时偶发连接重置与查询长尾（0.04-26.7s），查询需分片重试，并保证至少 2 轮完整查询再下结论。
- **PT 认领结果以站点侧为准**：认领页或 `viewclaims.php` 的实际数字才算数；脚本返回 `+N` 只作线索。
- **PT 站免解析别只看字面「生效中」**：部分站点横幅长期静态写「生效中」但日期已过（如浦园PT），必须以时间区间或 JS `promoTime` 为准；无日期横幅只在没有任何时间线索时兜底。
- **PT 登录态判定要「已登录标志」优先**：`注销`/`欢迎回来` 也算已登录，只凭首屏出现「登录/密码」会把海豹等站误判为 Cookie 失效。

## 当前状态

- qBittorrent v5.3.0 / WebAPI 2.16.2，约 4.1 万种子。
- 2026-11-01：三个 qB 脚本统一接入 `qbtools/qb_auth.py` 鉴权；新增 tracker 域名批量替换脚本并完成 `t.hddolby.com` → `www.uhddolby.com` 共 408 个种子迁移。
- 2026-11-01：修复 tagger 漏标问题——错误状态码判定改为 `>= 4`，`已删种` 增补中文模式（`种子不存在` 等），`站点不可达` 增补中文连接错误，`无权限` 增补客户端封禁，`服务端异常` 增补 `Not Found`/bencode 失败。
- 2026-11-07：修复 5.3.0 升级后跳过校验失效（`seedMode`/`stopped` 改名 + 异步删除竞态 + 202/409 判定）；重加时回填分类/标签/限速/分享率等属性，并增加复核与失败留档 `skip_check_backup/`。实测 8.09GB 种子 3.6s 完成且属性无损；**注意本地做种时长与上传量会被删除重加清零**。
- 2026-11-10：跳过校验改为批量流水线（`--batch-size` 默认 50、`--limit` 小样本），先全部 add 再整批收敛复核；消除逐条串行等待与重复全量 `info` 拉取。
- 2026-12-13：合入 PT 认领子模块 `pt_claim/`：浏览器登录态检查、NexusPHP/认领池认领、`viewclaims.php` 认领、站点侧复核。配置、Cookie、日志、qB key 均在 `.gitignore` 排除。
- 2026-12-13：新增 `pt_claim/monthly_report.py`，从站内短讯详情生成月度认领/奖励报告；天枢认领页 85→416（累计 +331），其余受官种下载/种子状态限制；天枢剩余候选多为“名额上限”或“还不能被认领”。
- 2026-12-13：目录整理为 `qbtools/`（qB 脚本）、`pt_claim/`（PT 工具）、`pt_claim/reports/`（历史报告）、`docs/`（详细文档）；GitHub 仓库名改为 `qbittorrent-pt-toolkit`。
- 2026-12-21：唐PT 红包脚本合入 `pt_claim/tangpt_redpacket.py`，启动脚本为 `pt_claim/tangpt_redpacket_daily.ps1`；日志移到 `pt_claim/logs/`，飞书 Webhook 移到 `pt_claim/data/tangpt_feishu_webhook.txt`（均不入库）。计划任务 `TangPT_RedPacket_Daily` 改为调用仓库内启动脚本；新增 9 条红包判定逻辑测试。
- 2026-12-21：唐PT 红包新增 `--http` 无头模式（从 `pt_claim/data/sites_edge.yaml` 读 Cookie，PoW 降级校验换令牌），计划任务启动脚本默认改为 `--http`，不再检查 WebBridge 端口；`-Browser` 可切回浏览器模式。实测一次领取 20 个红包、+226,473 魔力；红包脚本测试增至 18 条，全套 40 条通过。
- 2026-12-25：唐PT 无头模式新增 CookieCloud 自动同步（`pt_claim/cookiecloud.py`，参考 reseedhound 算法，纯 Python AES 解密 legacy/fixed-iv，配置在忽略的 `pt_claim/config.yaml` `cookiecloud:` 段）；启动时拉取并写回 `sites_edge.yaml`，Cookie 600 秒内过期或站点返回登录失效时自动重新拉取，连续 3 次失败才停。实测同步后 Cookie 有效期至 2027-12-13，`latest` 接口正常；全套测试 55 条。
- 2026-12-27：新增 `pt_claim/site_free_check.py` 全 PT 站站免检测，覆盖限时全站免/2X Free、捐赠众筹进度、站免池进度（兼容 `sitefreepool.php`/`freeleech_pool.php`/`magic_pool.php` 与 JS `promoTime` 倒计时），只读首页与池页面；122 站实测生效中 7、即将生效 2、捐赠进度 1、站免池 7、登录失效 2、访问异常 11，全套测试 70 条。
- 2026-12-29：站免检测接入飞书交互卡片推送（新增 `pt_claim/feishu_notify.py`，默认复用 `data/tangpt_feishu_webhook.txt`，支持 `config.yaml` `feishu.webhook`/`secret`、环境变量与 CLI 覆盖、`--no-push`），curl 主通道 + requests 兜底，卡片失败回退文本，推送失败不影响退出码且日志脱敏 Webhook。同日按反馈升级为 Card JSON 2.0 原生表格（1.0 `lark_md` 不支持表格会显示 md 原文；2.0 元素须在 `body.elements` 下、`note` 组件会报 400 改用 `text_size: "notation"` markdown），进度条改用独立列 `🟩⬜` emoji 方块，已实推验证。
- 2026-12-29：新增 `qbtools/qbittorrent-migrate-restore.py`（4.6.7 → 5.3.0 已完成种子迁移 + 同种跨站辅种 skip-hash 恢复，默认 dry-run，先停源再启目标、失败回滚源端）。用户规则：4.6.7 只留 `star-space.net`（星空，不支持 5.3.0 客户端）等受限 tracker 种子，其他完成的种子（含 K/Z 历史种子）都迁回 5.3.0；跨站辅种也必须排除这些 tracker。修复 `qb_auth.py` 密码登录只认 `QBT_SID` 导致 4.6.7（Cookie 名为 `SID`）误判登录失败的问题。
- 2026-12-29：站免检测加 502/503/504 与网络异常重试（`--retries` 默认 2），修复偶发 503 导致 `我的pt` 落入异常表而不在主表；飞书卡片所有表格统一左对齐（`:---`）。迁移脚本新增 `--organize-j`：源端暂停后对 J 盘种子 `setLocation` 到 `J:\Movies`/`J:\TV`/`J:\Anime`/`J:\Godforbid`/`J:\Games`（原快照 `save_path` 优先识别 Godforbid/Games，非 J 盘不动），落盘核验与同名根目录冲突检查通过后再迁，跨站辅种跟随目标分类目录；分类规则函数 `classify_category_key` 供价值清单脚本复用。全套测试 98 条。
- 2026-12-30：优化飞书卡片站免池/捐赠进度展示：原 10 个 `🟩⬜` emoji 进度条在 GFM 表格窄列折成两行且 10% 取整不直观，改为两列（`站点 | 进度`），进度条用行内代码包裹的 10 格 Block Elements（`█`/`░` + `▏▎▍▌▋▊▉` 1/8 细分刻度，非零极小值保留 `▏`）与百分比同行显示。
