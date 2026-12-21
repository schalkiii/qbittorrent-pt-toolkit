# 浏览器登录态检查（2026-12-13，便携版 Edge）

用 `C:\CommonTools\Edge\App\msedge.exe` 的便携版 Edge（数据目录 `C:\CommonTools\Edge\Data`）逐站打开 122 个有 Cookie 的 PT 站，按页面上的退出链接、用户链接、用户名标记和登录表单判断浏览器里是否真的登录。检查脚本是 `pt_claim/wb_login_check.py`，这里只记录结果，不含 Cookie。

## 汇总

| 状态 | 数量 | 含义 |
| --- | ---: | --- |
| 登录有效 | 96 | 页面能看到当前账号或退出入口 |
| 未登录 / Cookie 失效 | 7 | 打开就是登录页 |
| Cloudflare 验证 | 2 | 被人机验证挡住，不能当作 Cookie 失效 |
| 打开超时 | 6 | 30 秒内没加载完，需换时间重试 |
| 站点维护 | 1 | 站点自己关闭/维护 |
| 无法判断 | 10 | 首页没有登录标记，或域名停泊、403、SPA |

## 明确未登录的 7 个站

- **GTK(pt.gtk.pw)**：https://pt.gtk.pw
- **动漫花园**：https://dmhy.org
- **吐鲁番**：https://pt.eastgame.org
- **天雪**：https://skyeysnow.com
- **星空**：https://star-space.net
- **瓷器(hdchina.org)**：https://hdchina.org
- **瓷器(hdwing.org)**：https://hdwing.org

这 7 个站在浏览器里打开就是登录页，需要重新登录后再跑登录态检查。

## Cloudflare / 维护

- **自然**：https://naturept.top（Cloudflare 验证页）
- **莫妮卡**：https://monikadesign.uk（Cloudflare 验证页）
- **PTS**：https://www.ptskit.org（站点维护/关闭）

## 打开超时的 6 个站

- **PTLGS**：https://ptlgs.org
- **UBits**：https://ubits.club
- **修道院**：https://xdypt.vip
- **天枢**：https://dubhe.site
- **海胆之家(haidan.video)**：https://www.haidan.video
- **财神**：https://cspt.top

超时是页面 30 秒没加载完，不等于 Cookie 失效；这 6 个站复查后仍然超时。

## 无法判断的 10 个站

- **HDVIDEO(hdvideo.one)**：https://hdvideo.one（域名停泊）
- **OshenPT**：https://www.oshen.win
- **Rousi**：https://rousi.pro
- **aling**：https://pt.aling.de
- **hdbao**：https://hdbao.cc
- **iHDBits**：https://ihdbits.me
- **北邮人**：https://byr.pt
- **猪猪**：https://piggo.me
- **皇后**：https://open.cd（403，未授权 IP：107.182.187.46）
- **象站**：https://ptvicomo.net（页面一直 Redirecting）

这些站要么首页不显示账号/退出入口，要么是域名停泊、403 或前端跳转，不能仅凭这次结果断言 Cookie 失效。需要登录后看用户菜单，或换用站点自己的 API 再判断。

## 便携版 Edge 复核记录

上一版用错了浏览器实例，结果里 90 个登录有效、17 个无法判断。这次改为便携版 Edge 后，重新检查了这 17 个无法判断的站：

- **恢复为已登录**：Sunny、朱雀、YemaPT、HUNO、OldToons、可乐PT；此前 `我的pt` 也已恢复。
- **确认未登录**：动漫花园。
- **仍无法判断**：HDVIDEO(hdvideo.one)、OshenPT、Rousi、aling、hdbao、iHDBits、北邮人、猪猪、皇后、象站。

便携版 Edge 里抽查猫站、学校、听听歌、家园、春天、彩虹岛、北洋园、天空，均返回 `Schalkiii`，说明这次用的是正确的浏览器配置。

## 无头复核补充（2026-12-13）

同一份便携版 Edge Cookie 注入无头 Edge 后，32 个被直接请求判为 Cookie 失效的站里有 26 个能打开。GTK 两个域名的首页显示已登录，但 `claim.php` 没有可新增认领；这与上面浏览器检查里 GTK 未登录的结果不一致，说明浏览器打开和纯 Cookie 注入不是同一个会话状态，不能把两边混用。6 个无头也打不开：hdbao、北邮人、OshenPT、aling、iHDBits、SpeedApp。

## 复跑

```powershell
cd D:\workspace\qbittorrent-skip-hash-check

# 全部站点，指定便携版 Edge 的 WebBridge
python pt_claim\wb_login_check.py --session pt-login-portable

# 只查异常站
python pt_claim\wb_login_check.py --only "GTK(pt.gtk.pw),动漫花园,吐鲁番,天雪,星空" --session pt-login-portable-retry

# 汇总
python pt_claim\summarize_login.py --report pt_claim\logs\login_check_20261213_portable_merged.json
```

检查过程中如果出现 `Another browser extension has opened its own panel`，说明浏览器里有密码管理器/翻译插件弹层，WebBridge 会拒绝操作整个页面；先关闭对应标签，再重启 WebBridge 后重跑这些站。本轮 HDVIDEO 的域名停泊页会触发这个弹层，已单独排除。
