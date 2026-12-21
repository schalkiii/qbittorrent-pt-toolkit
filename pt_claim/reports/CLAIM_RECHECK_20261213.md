# 月报改判后的认领复核（2026-12-13）

## 结论

旧审计把 **财神、太乙、天枢、DStudio** 判成“无入口”，站内月报却证明它们都有认领记录。四个站的认领页都能打开，实际结果如下：

| 站点 | 认领页 | 复核前 | 复核后 | 本轮新增 | 结果 |
| --- | --- | ---: | ---: | ---: | --- |
| [天枢](https://dubhe.site/claim.php?uid=10205) | 用户认领页 | 85/1000 | **416/1000** | **+331** | 成功 |
| [财神](https://cspt.top/claim.php?uid=1000474) | 用户认领页 | 8/1000 | 8/1000 | 0 | 官种限制 + 未下载 |
| [太乙](https://pt.tey.cc/claim.php?uid=10444) | 用户认领页 | 5/1000 | 5/1000 | 0 | 种子还不能认领 |
| [DStudio](https://dstudio.me/claim.php?uid=10263) | 用户认领页 | 2/3000 | 2/3000 | 0 | 当前做种已全部认领 |

天枢的 416 是认领页最终复核值，和 `85 + 331` 对得上；不是只信脚本返回的成功数。

## 天枢：本轮唯一实际新增

认领接口是 `POST /ajax.php`，参数 `action=addClaim`、`params[torrent_id]=<tid>`。先单测 `1079` 成功，随后按候选列表分批继续：

| 批次 | 提交 | 成功 | 名额已满 | 失败 | 复核后 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 首轮 | 23 | 21 | 2 | 0 | 106/1000 |
| 第二批 | 50 | 44 | 6 | 0 | 150/1000 |
| 第三批 | 50 | 35 | 15 | 0 | 185/1000 |
| 第四批（暂停） | 15 | 0 | 15 | 0 | 185/1000，连续名额上限停止 |
| 抽查批 | 20 | 17 | 3 | 0 | 202/1000 |
| 抽查批 | 25 | 20 | 5 | 0 | 222/1000 |
| 批量 6 | 50 | 41 | 9 | 0 | 263/1000 |
| 批量 7 | 50 | 33 | 17 | 0 | 296/1000 |
| 批量 8 | 50 | 43 | 7 | 0 | 339/1000 |
| 批量 9 | 50 | 38 | 9 | 3 | 377/1000 |
| 尾部批 | 64 | 39 | 25 | 0 | 416/1000 |
| 失败重试 | 3 | 0 | 0 | 3 | 416/1000，均返回“还不能被认领” |

累计新增 **331 个**。完整的 331 个种子详情链接见 [`DUBHE_CLAIM_IDS_20261213.md`](DUBHE_CLAIM_IDS_20261213.md)，不在这里重复堆一长串编号。

天枢当前还有约 78 个未认领做种候选，但其中大部分在提交时返回“认领达到人数上限”或“还不能被认领”；个人配额距离 1000 也还很远。

## 财神：认领点在，但只能认领官种，且要先有下载记录

- 认领页：[claim.php?uid=1000474](https://cspt.top/claim.php?uid=1000474)
- 官种页：[torrents.php?include_any_tags=3](https://cspt.top/torrents.php?include_any_tags=3)，当前 107 个官种
- 当前做种约 580 个，已认领 8 个；当前做种和官种交集为 0

测试结果：

- 当前种子 [5642](https://cspt.top/details.php?id=5642)：`当前仅开放官种认领`
- 官种 [241281](https://cspt.top/details.php?id=241281)：`没有下载过此种子`
- 官种 [262068](https://cspt.top/details.php?id=262068)：下载 `.torrent` 并挂到 qB 后仍返回 `没有下载过此种子`；tracker 没有连上，测试种子已清理

所以财神本轮没有新增。要新增，必须让站点侧产生官种下载记录；只在页面上点下载种子文件不够。

## 太乙：认领点在，但候选种子暂时不可认领

- 认领页：[claim.php?uid=10444](https://pt.tey.cc/claim.php?uid=10444)
- 官种页：[torrents.php?tag_id=1](https://pt.tey.cc/torrents.php?tag_id=1)，50 个官种
- 当前做种 6 个，已认领 5 个

测试结果：

- [624](https://pt.tey.cc/details.php?id=624)：`还不能被认领`，详情页没有 `add-claim`
- [628](https://pt.tey.cc/details.php?id=628)：`还不能被认领`

本轮没有新增。不是认领页不存在，而是现有候选不满足站点的可认领条件。

## DStudio：认领点在，当前做种已全部认领

- 认领页：[claim.php?uid=10263](https://dstudio.me/claim.php?uid=10263)
- 官种页：[torrents.php?tag_id=3](https://dstudio.me/torrents.php?tag_id=3)，100 个官种
- 当前做种只有 2 个：[1155](https://dstudio.me/details.php?id=1155)、[1528](https://dstudio.me/details.php?id=1528)，两个都已在认领列表里

测试官种 [5596](https://dstudio.me/details.php?id=5596)：`没有下载过此种子`。本轮没有新增。

## 月报侧的改判依据

四个站的 2026-11 月报：

- [财神月报](https://cspt.top/messages.php?action=viewmessage&id=229040)：认领 8
- [太乙月报](https://pt.tey.cc/messages.php?action=viewmessage&id=5098)：认领 5
- [天枢月报](https://dubhe.site/messages.php?action=viewmessage&id=11897)：认领 85
- [DStudio 月报](https://dstudio.me/messages.php?action=viewmessage&id=51555)：认领 2

这些数字和认领页复核前数值一一对应，所以“无入口”应改判为“有认领记录（月报确认）”。月报汇总已经抽成独立功能，见 [`../monthly_report.py`](../monthly_report.py) 和 [`MONTHLY_REPORT_20261213.md`](MONTHLY_REPORT_20261213.md)。

## 结论边界

- “所有站点都认领过”仍然不成立：122 个启用站里，月报可读的是 41 个，不是全部。
- 本报告只覆盖月报改判出来的 4 个站；其余 68 个待复核站的第一轮无头结果仍是 0 新增。
- 财神、DStudio 要新增，需要先解决官种下载记录；太乙要等种子进入可认领状态。这不是再点一次“认领”就能解决的问题。
