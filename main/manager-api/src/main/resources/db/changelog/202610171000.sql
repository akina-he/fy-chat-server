-- v1.1 小程序 C 端身份模型（方案 fyai-plan/YUECHAT_V11_PLAN_0919.md §3.7-a，2026-10-17 定稿）
-- 身份与归属分离：C 端身份独立成表；sys_user / ai_device.user_id 保持 B 端语义不动

CREATE TABLE IF NOT EXISTS `app_user` (
  `id` BIGINT NOT NULL AUTO_INCREMENT COMMENT '主键',
  `openid_hash` CHAR(64) NOT NULL COMMENT '微信openid伪匿名锚点 sha256(openid+服务端salt)，明文不落库',
  `phone_enc` VARBINARY(256) NULL COMMENT '手机号密文（ToC补绑预留列）',
  `phone_verified_at` DATETIME NULL COMMENT '手机号补绑时间（预留）',
  `status` TINYINT NOT NULL DEFAULT 1 COMMENT '状态（1正常 0已注销）',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `updated_at` DATETIME NULL COMMENT '更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_openid_hash` (`openid_hash`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='小程序C端用户身份表';

CREATE TABLE IF NOT EXISTS `app_user_device` (
  `id` BIGINT NOT NULL AUTO_INCREMENT COMMENT '主键',
  `openid_hash` CHAR(64) NOT NULL COMMENT 'C端用户锚点（app_user.openid_hash）',
  `mac_address` VARCHAR(32) NOT NULL COMMENT '设备MAC（与 ai_device.mac_address 同口径）',
  `relation` VARCHAR(16) NOT NULL DEFAULT 'provisioner' COMMENT '关系（provisioner配网人/user使用者）',
  `bind_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '绑定时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_openid_mac_relation` (`openid_hash`, `mac_address`, `relation`),
  KEY `idx_mac` (`mac_address`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='小程序用户-设备使用关系表（首绑锁定靠唯一约束）';

CREATE TABLE IF NOT EXISTS `ai_device_alarm` (
  `id` BIGINT NOT NULL AUTO_INCREMENT COMMENT '主键',
  `mac_address` VARCHAR(32) NOT NULL COMMENT '设备MAC（闹钟挂设备维度，切角色不失效）',
  `alarm_time` VARCHAR(5) NOT NULL COMMENT '触发时刻 HH:mm',
  `repeat_mask` INT NOT NULL DEFAULT 0 COMMENT '重复规则 weekday 位掩码（bit0=周一…bit6=周日，0=仅一次）',
  `ringtone_index` INT NULL COMMENT '铃声资源索引（枚举待恬源确认）',
  `volume` INT NULL COMMENT '铃声音量',
  `enabled` TINYINT NOT NULL DEFAULT 1 COMMENT '开关（1开 0关）',
  `version` BIGINT NOT NULL DEFAULT 1 COMMENT '配置版本号（设备端增量同步幂等防乱序）',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `updated_at` DATETIME NULL COMMENT '更新时间',
  PRIMARY KEY (`id`),
  KEY `idx_mac` (`mac_address`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备闹钟配置表（云端只存下发，触发在设备端RTC）';

