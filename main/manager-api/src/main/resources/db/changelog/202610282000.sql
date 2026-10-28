-- 一句话设闹钟（语音设置）补铃声/音量默认值（2026-10-28，方案 fyai-plan/YUECHAT_V11_PLAN_0919.md §3.7-b）：
-- 语音设置链路（ServerAlarmDTO）无铃声/音量入参，此前落库 NULL → 小程序卡片显示为空、
-- 快照 bell:{index,volume} 缺字段需固件兜底。改为列级 DEFAULT：
--   写入路径全覆盖（语音设置 / 小程序前端未传 / 未来导入），依赖 MyBatis-Plus 默认
--   field-strategy=NOT_NULL（null 字段不进 INSERT 列清单）触发列默认值。
-- 口径：0 号铃声 + 音量 50（铃声枚举待恬源确认，先与小程序端新增默认保持一致）。
-- ⚠️ 顺序红线：必须先回填存量 NULL 行，再 MODIFY 为 NOT NULL——
-- 表中已有 NULL 行时直接 MODIFY NOT NULL 会报 MySQL 1138 (Invalid use of NULL value)，
-- 且 Liquibase 变更集失败会阻断 Spring 启动（2026-10-28 生产实录，13:47 故障）
UPDATE `ai_device_alarm` SET `ringtone_index` = 0 WHERE `ringtone_index` IS NULL;
UPDATE `ai_device_alarm` SET `volume` = 50 WHERE `volume` IS NULL;

SET @ring_default_missing = (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE()
    AND TABLE_NAME = 'ai_device_alarm'
    AND COLUMN_NAME = 'ringtone_index'
    AND COLUMN_DEFAULT IS NULL);
SET @sql = IF(@ring_default_missing > 0,
'ALTER TABLE `ai_device_alarm`
  MODIFY COLUMN `ringtone_index` INT NOT NULL DEFAULT 0 COMMENT ''铃声资源索引（0号=默认铃声，枚举待恬源确认）'',
  MODIFY COLUMN `volume` INT NOT NULL DEFAULT 50 COMMENT ''铃声音量（0~100，默认50）''',
'SELECT ''default already exists, skip'' AS msg');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

