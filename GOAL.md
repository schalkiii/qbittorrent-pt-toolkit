goal: 在 qbittorrent-pt-toolkit 中维护 PT 认领与浏览器登录态检查，并用站点侧数据复核批量认领结果；把站内短讯月报做成可重复功能
acceptance: python -m unittest discover -s pt_claim/tests -v；wb_login_check.py 对猫站/学校返回 ok；claim_viewclaims.py 记录 before_total/after_total；122 站登录态全量检查完成；68 站无头 Cookie 复核完成；monthly_report.py 能生成 41 站 168 条月报和奖励报告
round: 8
status: completed
next_action: none
next_task: [round 8] 月报改判站认领 + 月报功能化
next_task_id: 8
next_task_status: completed
next_increment: 月报 41 站 168 条可重复生成；天枢认领页 85→416，累计新增 331；财神/太乙/DStudio 因官种下载或种子状态未新增
last_tool_call: PowerShell 按候选列表批量提交天枢认领并逐批复核认领页
last_output: 天枢 416/1000；新增 331 个种子；剩余候选多为名额上限或还不能认领；生成 pt_claim/reports/DUBHE_CLAIM_IDS_20261213.md
resume: 天枢还剩约 78 个候选，多数名额上限或还不能认领；财神/DStudio 需先解决官种下载记录，太乙等种子可认领
evidence: pt_claim/reports/MONTHLY_REPORT_20261213.md；pt_claim/reports/MONTHLY_REWARD_REPORT_20261213.md；pt_claim/reports/CLAIM_RECHECK_20261213.md；pt_claim/reports/DUBHE_CLAIM_IDS_20261213.md；pt_claim/logs/claim_batch_dubhe_20261213*.json；python -m unittest discover -s pt_claim/tests -v 22 passed
stop_reason: goal complete；天枢剩余候选连续名额上限，重试仍不可认领
