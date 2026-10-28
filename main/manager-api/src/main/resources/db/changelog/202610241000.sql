-- v1.1 小程序 C 端关系表简化（§3.7-a 2026-10-24 修订）
-- relation 判别位删除：当前唯一在用的值是 provisioner，user 为纯预留（YAGNI）；
-- 删除后唯一键改为 uk_mac(mac_address)——一台设备一行 = 首绑锁定升级为 DB 硬保证，
-- 同时根治跨用户并发绑定的毫秒窗口（旧三元组唯一键拦不住不同 openid 抢同一设备）。
-- 家人共用（relation='user'）未来启用时再加回列（ALTER ADD COLUMN + 回填，零迁移痛苦）。
-- 前提：同 mac 多行会令本 ALTER 失败（预期保护），上线前已核验无此数据；
-- 本 changeSet 必须与新代码同版发布：旧代码 bind SQL 引用 relation 列，先迁移会打断现网。
ALTER TABLE `app_user_device`
  DROP INDEX `uk_openid_mac_relation`,
  DROP COLUMN `relation`,
  ADD UNIQUE KEY `uk_mac` (`mac_address`);

