# 浏览器登录态检查（2026-12-13）

用 Kimi WebBridge 打开 122 个有 Cookie 的 PT 站，按页面上的退出链接、用户链接、登录表单判断浏览器里是否真的登录。检查脚本是 `pt_claim/wb_login_check.py`，这里只记录结果，不含 Cookie。

## 汇总

| 状态 | 数量 | 含义 |
| --- | ---: | --- |
| 登录有效 | 90 | 页面能看到当前账号或退出入口 |
| 未登录 / Cookie 失效 | 6 | 打开就是登录页 |
| Cloudflare 验证 | 2 | 被人机验证挡住，不能当作 Cookie 失效 |
| 打开超时 | 6 | 30 秒内没加载完，需换时间重试 |
| 站点维护 | 1 | 站点自己关闭/维护 |
| 无法判断 | 17 | 首页没有登录标记，或域名停泊、403、503、SPA |

## 明确未登录的 6 个站

- **GTK(pt.gtk.pw)**：https://pt.gtk.pw
- **吐鲁番**：https://pt.eastgame.org
- **天雪**：https://skyeysnow.com
- **星空**：https://star-space.net
- **瓷器(hdchina.org)**：https://hdchina.org
- **瓷器(hdwing.org)**：https://hdwing.org

这 6 个站在浏览器里打开就是登录页，需要重新登录后再跑登录态检查。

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

## 无法判断的 17 个站

- **HDVIDEO(hdvideo.one)**：https://hdvideo.one（域名停泊）
- **HUNO**：https://hawke.uno
- **OldToons**：https://oldtoons.world
- **OshenPT**：https://www.oshen.win
- **Rousi**：https://rousi.pro
- **Sunny**：https://sunnypt.top
- **YemaPT**：https://www.yemapt.org
- **aling**：https://pt.aling.de
- **hdbao**：https://hdbao.cc
- **iHDBits**：https://ihdbits.me
- **动漫花园**：https://dmhy.org
- **北邮人**：https://byr.pt
- **可乐PT**：https://www.colapt.com
- **朱雀**：https://zhuque.in
- **猪猪**：https://piggo.me
- **皇后**：https://open.cd（403，未授权 IP）
- **象站**：https://ptvicomo.net（页面一直 Redirecting）

这些站要么首页不显示账号/退出入口，要么是域名停泊、403/503 或前端跳转，不能仅凭这次结果断言 Cookie 失效。需要登录后看用户菜单，或换用站点自己的 API 再判断。

## 和上一轮“31 个 Cookie 失效”的差异

上一轮只扫首页，把“首页没有登录标记”当成失效，误报较多。这次逐站打开浏览器页面，登录有效 90 个；明确登录页 6 个，Cloudflare 2 个，维护 1 个，超时 6 个，剩下 17 个无法判断。上一轮的 31 个里，很多这次都显示已登录，例如听听歌、家园、春天、彩虹岛、北洋园、天空、52pt、他吹吹风、海豹、海棠、萝莉、麒麟、学校、藏宝阁等。

## 复跑

```powershell
cd D:\workspace\qbittorrent-skip-hash-check

# 全部
python pt_claim\wb_login_check.py

# 只查异常站
python pt_claim\wb_login_check.py --only "GTK(pt.gtk.pw),吐鲁番,天雪,星空,瓷器(hdchina.org),瓷器(hdwing.org)"

# 汇总
python pt_claim\summarize_login.py --report pt_claim\logs\login_check_20261213_merged.json
```

检查过程中如果出现 `Another browser extension has opened its own panel`，说明浏览器里有密码管理器/翻译插件弹层，WebBridge 会拒绝操作整个页面；重启 WebBridge 后可恢复。本轮有 21 个站先被这个弹层挡成 `extension_blocked`，重启后重查，其中 12 个恢复为已登录，其余按实际状态重新归类。
