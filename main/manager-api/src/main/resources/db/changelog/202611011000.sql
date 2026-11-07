-- v1.1 角色化唤醒（方案 fyai-plan/YUECHAT_V11_PLAN_0919.md §3.4）
-- 角色专属唤醒应答文案池：JSON 数组（每条一条），NULL = 跟随全局默认池（xiaozhi-server 端 LLM 自动生成兜底）
ALTER TABLE ai_agent ADD COLUMN wakeup_responses TEXT NULL COMMENT '角色专属唤醒应答文案池(JSON数组，NULL=跟随全局默认池)';
-- 模板表同步加列：克隆角色时文案池随模板透传（与 daily/monthly_output_limit 同模式）
ALTER TABLE ai_agent_template ADD COLUMN wakeup_responses TEXT NULL COMMENT '角色专属唤醒应答文案池(JSON数组，NULL=跟随全局默认池)';

