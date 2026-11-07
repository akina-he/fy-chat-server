-- 设备指令直执行插件登记：xiaozhi-server 端 plugins_func/functions/device_control.py
-- （set_volume / change_volume / music_control）
-- 智控台"编辑功能"弹窗的插件列表读取 ai_model_provider (model_type='Plugin')，
-- 未登记的插件不会出现在可选列表中，此处补登记 device_control。
SET @dc_exists = (SELECT COUNT(*) FROM ai_model_provider WHERE id = 'SYSTEM_PLUGIN_DEVICE_CONTROL');
SET @sql = IF(@dc_exists = 0,
'INSERT INTO `ai_model_provider` (`id`, `model_type`, `provider_code`, `name`, `fields`, `sort`, `creator`, `create_date`, `updater`, `update_date`) VALUES (''SYSTEM_PLUGIN_DEVICE_CONTROL'', ''Plugin'', ''device_control'', ''音量与播放控制'', ''[{"key": "description", "type": "string", "label": "工具描述", "default": "设备本地指令直执行工具，包含 set_volume（音量调到指定值 0~100）、change_volume（相对调大/调低音量，如大点声/小声点）、music_control（暂停/继续播放/下一首/上一首）。用户给出具体音量数值用 set_volume，只说调大调小用 change_volume；要求播放具体歌曲走 play_music 不用本工具。执行成功即短确认播报。", "editing": false, "selected": false}]'', 91, 0, NOW(), 0, NOW())',
'SELECT ''data already exists, skip'' AS msg');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

