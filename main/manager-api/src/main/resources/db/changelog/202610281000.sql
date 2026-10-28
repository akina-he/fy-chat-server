-- 闹钟插件登记：xiaozhi-server 端 plugins_func/functions/alarm_clock.py（set_alarm/cancel_alarm/list_alarms）
-- 智控台"编辑功能"弹窗的插件列表读取 ai_model_provider (model_type='Plugin')，
-- 未登记的插件不会出现在可选列表中，此处补登记 alarm_clock。
SET @alarm_exists = (SELECT COUNT(*) FROM ai_model_provider WHERE id = 'SYSTEM_PLUGIN_ALARM_CLOCK');
SET @sql = IF(@alarm_exists = 0,
'INSERT INTO `ai_model_provider` (`id`, `model_type`, `provider_code`, `name`, `fields`, `sort`, `creator`, `create_date`, `updater`, `update_date`) VALUES (''SYSTEM_PLUGIN_ALARM_CLOCK'', ''Plugin'', ''alarm_clock'', ''闹钟设置'', ''[{"key": "description", "type": "string", "label": "工具描述", "default": "设备闹钟管理工具，包含 set_alarm（设置闹钟）、cancel_alarm（取消闹钟）、list_alarms（查询闹钟）。单次闹钟必须根据当前时间计算具体日期传入 alarm_date（YYYY-MM-DD）；按周重复闹钟传入 repeat_mask（周一为1、周日为64，多天按位相加）。若返回 conflictWith 表示与已有闹钟响铃时间冲突，需向用户播报冲突闹钟的时间并引导确认。", "editing": false, "selected": false}]'', 90, 0, NOW(), 0, NOW())',
'SELECT ''data already exists, skip'' AS msg');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

