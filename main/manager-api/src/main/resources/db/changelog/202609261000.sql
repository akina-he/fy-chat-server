-- v1.1 用量风控：角色级日/月输出额度（方案 fyai-plan/YUECHAT_QUOTA_PLAN_0926.md §3.2）
-- 语义：NULL=跟随全局 sys_params，0=不限，>0=该角色每台设备的对应维度上限

-- 全局参数（默认 0 = 不限，先发计数、后开熔断，见方案 §7）
delete from `sys_params` where param_code = 'device_daily_output_limit';
INSERT INTO `sys_params` (id, param_code, param_value, value_type, param_type, remark) VALUES (520, 'device_daily_output_limit', '0', 'number', 1, '单台设备每天最多输出字数（全局默认值），0表示不限制，角色级配置可覆盖');

delete from `sys_params` where param_code = 'device_monthly_output_limit';
INSERT INTO `sys_params` (id, param_code, param_value, value_type, param_type, remark) VALUES (521, 'device_monthly_output_limit', '0', 'number', 1, '单台设备每月最多输出字数（全局默认值），0表示不限制，角色级配置可覆盖');

-- 智能体表：日/月额度列（幂等）
SET @col_exists = (SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'ai_agent' AND COLUMN_NAME = 'daily_output_limit');
SET @sql = IF(@col_exists = 0, 'ALTER TABLE `ai_agent` ADD COLUMN `daily_output_limit` INT NULL COMMENT ''单台设备每日输出字数上限（NULL跟随全局，0不限）'' AFTER `chat_history_conf`', 'SELECT ''Column daily_output_limit already exists'' AS msg');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @col_exists = (SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'ai_agent' AND COLUMN_NAME = 'monthly_output_limit');
SET @sql = IF(@col_exists = 0, 'ALTER TABLE `ai_agent` ADD COLUMN `monthly_output_limit` INT NULL COMMENT ''单台设备每月输出字数上限（NULL跟随全局，0不限）'' AFTER `daily_output_limit`', 'SELECT ''Column monthly_output_limit already exists'' AS msg');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- 智能体模板表：同步两列（与 chat_history_conf 等字段的模板同步策略一致）
SET @col_exists = (SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'ai_agent_template' AND COLUMN_NAME = 'daily_output_limit');
SET @sql = IF(@col_exists = 0, 'ALTER TABLE `ai_agent_template` ADD COLUMN `daily_output_limit` INT NULL COMMENT ''单台设备每日输出字数上限（NULL跟随全局，0不限）'' AFTER `chat_history_conf`', 'SELECT ''Column daily_output_limit already exists'' AS msg');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @col_exists = (SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'ai_agent_template' AND COLUMN_NAME = 'monthly_output_limit');
SET @sql = IF(@col_exists = 0, 'ALTER TABLE `ai_agent_template` ADD COLUMN `monthly_output_limit` INT NULL COMMENT ''单台设备每月输出字数上限（NULL跟随全局，0不限）'' AFTER `daily_output_limit`', 'SELECT ''Column monthly_output_limit already exists'' AS msg');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

