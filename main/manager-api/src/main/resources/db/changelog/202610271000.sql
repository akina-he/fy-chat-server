-- 一句话设闹钟（语音设置闹钟，2026-10-27，方案 fyai-plan/YUECHAT_V11_PLAN_0919.md §3.7-b 补充）
-- ① alarm_date：一次性闹钟（repeat_mask=0）的绝对触发日期——
--    解决"早上说明早七点"的相对时间歧义；云端在快照构建时 GC 清理过期条目（防离线设备连上后补响）
-- ② remark：闹钟备注（语音设置存话术关键词 label；小程序规格 A.7 的 remark 此前仅规格未落库，一并列上）
ALTER TABLE `ai_device_alarm`
  ADD COLUMN `alarm_date` DATE NULL COMMENT '一次性闹钟绝对触发日期（repeat_mask=0 时有效，YYYY-MM-DD；NULL=按下一个HH:mm触发）' AFTER `alarm_time`,
  ADD COLUMN `remark` VARCHAR(64) NULL COMMENT '备注（语音设置存话术关键词）' AFTER `enabled`;

