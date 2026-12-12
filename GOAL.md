goal: 把 PT 认领与浏览器登录态检查合入 qbittorrent-skip-hash-check，并用站点侧数据复核批量认领结果
acceptance: python -m unittest discover -s pt_claim/tests -v；wb_login_check.py 对猫站/学校返回 ok；claim_viewclaims.py 记录 before_total/after_total；122 站登录态全量检查完成
round: 4
status: completed
next_action: none
next_task: [round 3] 汇总登录态失效站点并收口
next_task_id: 2
next_task_status: completed
next_increment: pt_claim 已迁入目标项目；wb_login_check.py 全量跑完 122 站，登录有效 90、明确登录页 6、Cloudflare 2、超时 6、维护 1、无法判断 17；claim_viewclaims.py 已加站点前后总数复核；verify_claims.py 复现猫站报告 +68 vs 实际 +76；PTzone/织梦/自由农场/麒麟配额复核为 64/170/143/401
last_tool_call: PowerShell `git diff --check` + `python -m unittest discover -s pt_claim/tests -v`
last_output: 12 tests OK；git diff --check 通过；122 站登录态报告写入 pt_claim/LOGIN_CHECK.md
resume: none
evidence: pt_claim/tests 12 tests OK；pt_claim/logs/login_check_20261213_merged.json；pt_claim/logs/login_check_20261213_final.md；pt_claim/LOGIN_CHECK.md；pt_claim/VERIFICATION.md
stop_reason: goal complete
