# 批量认领结果复核（2026-12-13）

## 结论

批量脚本/油猴脚本报的 `+N` 不能直接当准。猫站、学校都出现了“脚本计数小于站点实际增量”的情况；以站点侧列表/配额为准。

## 逐站对账

| 站点 | 批量报告 | 站点侧复核 | 差异 |
| --- | ---: | ---: | --- |
| 猫站 | +68 | 7 → 83，实际 +76 | 少报 8 |
| 学校 | +95（任务日志） | 0 → 101，实际 +101 | 少报 6 |
| PTzone | +9 | 55 → 64，实际 +9 | 一致 |
| 织梦 | +7 | 163 → 170，实际 +7 | 一致 |
| 自由农场 | +8 | 135 → 143，实际 +8 | 一致 |
| 麒麟 | +41 | 360 → 401，实际 +41 | 一致 |
| 蝶粉 | +0 | 128 → 128 | 一致 |

猫站报告里的 26 条 `failed` 大多是页面返回“确定要认领这个种子吗？”确认弹窗，脚本把它当失败；站点实际已经增加了 8 条。学校任务日志的 `+95` 也少于页面实际 101 条，说明日志里的 `failed` 不能直接当失败。

## 复核方法

1. 认领前读一次 `viewclaims.php` 总行数，记 `before_total`。
2. 认领后再读一次，记 `after_total`。
3. `after_total - before_total` 才是站点实际增量；和脚本的 `claimed` 对比，不一致就报警。
4. NexusPHP 配额型则在认领前后各读一次个人配额 `quota_used`，看差值是否等于报告的 `claimed`。

对应工具：

```powershell
# viewclaims 型自动记录 before/after
python pt_claim\claim_viewclaims.py --site "猫站" --tids-file pt_claim\data\pterclub_tids_page0.json

# 历史报告单独对账
python pt_claim\verify_claims.py --report pt_claim\logs\viewclaims_猫站.json --baseline "猫站=7"
```

## 注意

- 本机 Edge 的 Tampermonkey 存储里没有找到认领脚本源码（`scripts` 为 0），全盘也没有 PT 相关的 `.user.js`；所以复核以站点侧数据为准，不复刻脚本逻辑。
- 猫站 `viewclaims.php` 页面有 83 行，脚本旧报告写 `claimed=68`；以 83 为准。
- 学校页面 101 行，且再认领返回“您无法认领更多种子”，个人配额已满。
- 这类站点不要用“脚本说成功”作为完成标准，必须重新打开认领列表数一遍。
