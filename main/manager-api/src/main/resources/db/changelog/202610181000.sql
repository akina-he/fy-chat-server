-- v1.1 小程序 C 端配套补齐（账号注销 / 设备解绑 / 角色模板卡片素材，2026-10-18）
-- 1) 角色模板卡片素材：P4 角色列表页头像与一句话人设（C 端 templates 接口直出）
ALTER TABLE `ai_agent_template`
  ADD COLUMN `avatar_url` VARCHAR(512) NULL COMMENT '角色卡片头像URL' AFTER `agent_name`,
  ADD COLUMN `intro` VARCHAR(128) NULL COMMENT '一句话人设（卡片副标题）' AFTER `avatar_url`;

-- 2) 注销留痕：app_user.status=0 软注销（列在 202610171000.sql 已建，此处仅留档说明）
--    注销动作：status=0 + 删全部 app_user_device 关系行（设备回池）+ 删全部 miniapp:session:* 会话

