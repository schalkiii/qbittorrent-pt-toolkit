goal: 把 PT 认领与浏览器登录态检查合入 qbittorrent-skip-hash-check，并用站点侧数据复核批量认领结果
acceptance: python -m unittest discover -s pt_claim/tests -v；wb_login_check.py 对猫站/学校返回 ok；claim_viewclaims.py 记录 before_total/after_total；122 站登录态全量检查完成
round: 6
status: completed
next_action: none
next_task: [round 4] 审计 122 站认领覆盖
next_task_id: 4
next_task_status: completed
next_increment: 122 站中 54 个确认有认领入口，其中 44 个已有大于 0 的认领记录，7 个为 0，3 个无法读数或系统关闭；68 个仍是入口未确认，因此不能回答“全部站点都认领过”
last_tool_call: PowerShell `markdownlint pt_claim/VERIFICATION.md` + 提交
last_output: 提交 8a1cedc；覆盖结论写入 pt_claim/VERIFICATION.md
resume: 68 个入口未确认的站需要用便携版 Edge 登录后重跑入口审计
evidence: pt_claim/VERIFICATION.md；pt_claim/LOGIN_CHECK.md；D:\workspace\reseedhound-rs\deploy\logs\claim_audit_mp_20261213.csv
stop_reason: goal complete
