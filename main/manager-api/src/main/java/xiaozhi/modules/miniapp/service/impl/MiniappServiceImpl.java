package xiaozhi.modules.miniapp.service.impl;

import java.security.SecureRandom;
import java.text.SimpleDateFormat;
import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.util.Base64;
import java.util.Date;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.nio.charset.StandardCharsets;

import org.apache.commons.lang3.StringUtils;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;

import org.springframework.data.redis.core.RedisTemplate;
import org.springframework.data.redis.core.ScanOptions;
import org.springframework.data.redis.core.StringRedisTemplate;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import xiaozhi.common.exception.RenException;
import xiaozhi.common.redis.RedisUtils;
import xiaozhi.modules.agent.dao.AgentDao;
import xiaozhi.modules.agent.dto.AgentCreateDTO;
import xiaozhi.modules.agent.entity.AgentEntity;
import xiaozhi.modules.agent.entity.AgentTemplateEntity;
import xiaozhi.modules.agent.service.AgentService;
import xiaozhi.modules.agent.service.AgentTemplateService;
import xiaozhi.modules.device.entity.DeviceEntity;
import xiaozhi.modules.device.service.DeviceService;
import xiaozhi.modules.miniapp.dao.AppUserDao;
import xiaozhi.modules.miniapp.dao.AppUserDeviceDao;
import xiaozhi.modules.miniapp.dao.DeviceAlarmDao;
import xiaozhi.modules.miniapp.dto.MiniappAlarmDTO;
import xiaozhi.modules.miniapp.dto.MiniappBindDTO;
import xiaozhi.modules.miniapp.dto.MiniappSessionDTO;
import xiaozhi.modules.miniapp.dto.ServerAlarmDTO;
import xiaozhi.modules.miniapp.entity.AppUserDeviceEntity;
import xiaozhi.modules.miniapp.entity.AppUserEntity;
import xiaozhi.modules.miniapp.entity.DeviceAlarmEntity;
import xiaozhi.modules.miniapp.filter.MiniappFilter;
import xiaozhi.modules.miniapp.ratelimit.MiniappRateLimiter;
import xiaozhi.modules.miniapp.service.MiniappService;
import xiaozhi.modules.miniapp.vo.MiniappAlarmPageVO;
import xiaozhi.modules.miniapp.vo.MiniappAlarmVO;
import xiaozhi.modules.miniapp.vo.MiniappDeviceVO;
import xiaozhi.modules.miniapp.vo.MiniappTemplateVO;
import xiaozhi.modules.miniapp.vo.MiniappTokenVO;
import xiaozhi.modules.miniapp.vo.ServerAlarmVO;
import xiaozhi.modules.miniapp.wx.MiniappWxClient;
import xiaozhi.modules.model.dto.VoiceDTO;
import xiaozhi.modules.timbre.dao.TimbreDao;
import xiaozhi.modules.timbre.entity.TimbreEntity;
import xiaozhi.modules.timbre.service.TimbreService;

/**
 * 小程序 C 端统一服务实现
 *
 * 身份与归属分离（§3.7-a）：
 * - 本服务只操作 app_user / app_user_device（使用关系域）
 * - ai_device.user_id 为 B 端厂商运营账号，只读；克隆 agent 归属沿用 device.userId
 * - sys_user 零改动
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class MiniappServiceImpl implements MiniappService {

    private static final SecureRandom SECURE_RANDOM = new SecureRandom();
    private static final String ALARM_VERSION_KEY_PREFIX = "miniapp:alarm:ver:";
    /** 闹钟全量快照（跨服务数据面）：{version, alarms[]}，xiaozhi-server 建连推送/变更推送都读它（对接清单五-A） */
    private static final String ALARM_SNAPSHOT_KEY_PREFIX = "fyai:alarm:snapshot:";
    /** 闹钟变更通知通道：PUBLISH 的 payload 为 mac，xiaozhi-server 常驻订阅后按快照 key 拉全量 */
    private static final String ALARM_CHANGED_CHANNEL = "fyai:alarm:changed";
    /** 快照序列化：StringRedisTemplate 存纯 JSON，保证 Python 侧可直接 json.loads（不用 RedisSerializer.json 的 @class 包装） */
    private static final com.fasterxml.jackson.databind.ObjectMapper SNAPSHOT_MAPPER =
            new com.fasterxml.jackson.databind.ObjectMapper();
    /** C 端克隆 agent 的幂等锚点前缀：MINI_{md5(templateId)前12位}_{mac去冒号} */
    private static final String MINI_CODE_PREFIX = "MINI_";
    private static final int MINI_CODE_HASH_LEN = 12;
    /** 单设备闹钟数量上限（对接清单五-A：建议 20，语音/小程序同口径） */
    private static final int ALARM_MAX_COUNT = 20;
    /** weekday 位名（bit0=周一…bit6=周日，口径与五-A 定稿一致） */
    private static final String[] WEEKDAY_NAMES = {"周一", "周二", "周三", "周四", "周五", "周六", "周日"};

    private final MiniappWxClient wxClient;
    private final AppUserDao appUserDao;
    private final AppUserDeviceDao appUserDeviceDao;
    private final DeviceAlarmDao deviceAlarmDao;
    private final DeviceService deviceService;
    private final AgentService agentService;
    private final AgentDao agentDao;
    private final AgentTemplateService agentTemplateService;
    private final TimbreService timbreModelService;
    private final TimbreDao timbreDao;
    private final RedisUtils redisUtils;
    private final RedisTemplate<String, Object> redisTemplate;
    private final StringRedisTemplate stringRedisTemplate;
    private final MiniappRateLimiter rateLimiter;

    @Value("${miniapp.session-ttl-days:30}")
    private long sessionTtlDays;

    // ---------------------------------------------------------------- 会话

    @Override
    @Transactional(rollbackFor = Exception.class)
    public MiniappTokenVO bind(MiniappBindDTO dto) {
        // 匿名入口限流：IP 维度在调微信之前拦（省 code2session 配额），openid 维度换出后拦（兜 NAT 误伤）
        rateLimiter.checkIp();
        String openidHash = wxClient.getOpenidHash(dto.getCode());
        rateLimiter.checkOpenid(openidHash);

        // mac 必须是产线预置白名单内的设备（未预置 → 拒绝，对应 OTA 未预置分支改拒绝）
        DeviceEntity device = findDevice(dto.getMac());
        if (device == null) {
            throw new RenException("设备未预置或 MAC 不正确");
        }
        String mac = device.getMacAddress();

        // 首绑锁定：任一用户已绑定 → 拒绝；同一用户重复激活 → 幂等签发
        AppUserDeviceEntity existing = appUserDeviceDao.selectByOpenidAndMac(openidHash, mac);
        AppUserDeviceEntity anyOwner = appUserDeviceDao.selectByMac(mac);
        if (anyOwner != null) {
            if (existing == null) {
                throw new RenException("设备已被其他用户激活");
            }
            log.info("[miniapp] bind idempotent mac={} openid_hash={}", mac, openidHash);
            return issueToken(openidHash);
        }

        ensureAppUser(openidHash);

        // 首绑：uk_mac(mac_address) 唯一键硬保证一台设备仅一行，
        // 跨用户并发绑定的毫秒窗口也由 DuplicateKeyException 兜底拒绝
        AppUserDeviceEntity rel = new AppUserDeviceEntity();
        rel.setOpenidHash(openidHash);
        rel.setMacAddress(mac);
        rel.setBindAt(new Date());
        try {
            appUserDeviceDao.insert(rel);
        } catch (DuplicateKeyException e) {
            throw new RenException("设备已被其他用户激活");
        }

        // 营销埋点（analytics_events / provision_ok）已决策不做（2026-10-26）：绑定落库即激活事实，日志留痕足够
        log.info("[miniapp] provision_ok mac={} openid_hash={}", mac, openidHash);

        return issueToken(openidHash);
    }

    @Override
    public MiniappTokenVO session(MiniappSessionDTO dto) {
        rateLimiter.checkIp();
        String openidHash = wxClient.getOpenidHash(dto.getCode());
        rateLimiter.checkOpenid(openidHash);
        ensureAppUser(openidHash);
        return issueToken(openidHash);
    }

    // ---------------------------------------------------------------- 设备 / 模板

    @Override
    public List<MiniappDeviceVO> devices(String openidHash) {
        List<MiniappDeviceVO> list = appUserDeviceDao.selectDevicesByOpenidHash(openidHash);
        if (!list.isEmpty()) {
            Map<String, String> hashToAvatar = templateHashToAvatar();
            list.forEach(vo -> vo.setAvatarUrl(resolveAvatarUrl(vo.getAgentId(), hashToAvatar)));
        }
        return list;
    }

    @Override
    public List<MiniappTemplateVO> templates() {
        // 全量平台模板（B 端运营维护的共享角色资产）
        return agentTemplateService.list().stream().map(t -> {
            MiniappTemplateVO vo = new MiniappTemplateVO();
            vo.setTemplateId(t.getId());
            vo.setAgentName(t.getAgentName());
            vo.setAvatarUrl(t.getAvatarUrl());
            vo.setIntro(t.getIntro());
            return vo;
        }).toList();
    }

    // ---------------------------------------------------------------- 换绑 / 音色

    @Override
    @Transactional(rollbackFor = Exception.class)
    public MiniappDeviceVO changeAgent(String openidHash, String mac, String templateId) {
        DeviceEntity device = requireUseRelation(openidHash, mac);
        AgentTemplateEntity template = agentTemplateService.getById(templateId);
        if (template == null) {
            throw new RenException("角色模板不存在");
        }

        // 幂等锚点：MINI_{templateId短哈希}_{mac去冒号}，压缩到 35 字符（agent_code 列宽 36）；
        // 同设备同模板重复切换 → 直接复用已克隆 agent
        String tplHash = org.springframework.util.DigestUtils
                .md5DigestAsHex(template.getId().getBytes(StandardCharsets.UTF_8)).substring(0, MINI_CODE_HASH_LEN);
        String agentCode = (MINI_CODE_PREFIX + tplHash + "_" + device.getMacAddress().replace(":", "").toLowerCase());
        AgentEntity existing = agentDao.selectOne(new QueryWrapper<AgentEntity>().eq("agent_code", agentCode));
        String agentId;
        if (existing != null) {
            agentId = existing.getId();
        } else {
            AgentCreateDTO dto = new AgentCreateDTO();
            dto.setAgentName(template.getAgentName());
            dto.setTemplateId(template.getId());
            // 克隆私有 agent 归属沿用 B 端归属域（device.userId），共享模板实例不被污染
            agentId = agentService.createAgent(dto, device.getUserId());
            AgentEntity marker = new AgentEntity();
            marker.setId(agentId);
            marker.setAgentCode(agentCode);
            agentService.updateById(marker);
        }

        if (!agentId.equals(device.getAgentId())) {
            device.setAgentId(agentId);
            deviceService.updateById(device);
            // TODO: 经 Redis 通知 xiaozhi-server 重载该设备的 agent 上下文（连接重建时自然生效）
        }
        return deviceVO(device);
    }

    @Override
    public MiniappDeviceVO changeVoice(String openidHash, String mac, String voiceId) {
        DeviceEntity device = requireUseRelation(openidHash, mac);
        if (StringUtils.isBlank(device.getAgentId())) {
            throw new RenException("设备尚未绑定角色");
        }
        AgentEntity agent = agentService.selectById(device.getAgentId());
        if (agent == null) {
            throw new RenException("设备角色不存在");
        }
        agent.setTtsVoiceId(voiceId);
        String language = timbreModelService.getDefaultLanguageById(voiceId);
        if (StringUtils.isNotBlank(language)) {
            agent.setTtsLanguage(language);
        }
        agentService.updateById(agent);
        // TODO: 经 Redis 通知 xiaozhi-server 刷新 TTS provider（连接重建时自然生效）
        return deviceVO(device);
    }

    @Override
public List<VoiceDTO> voices(String openidHash, String mac, String voiceName) {
DeviceEntity device = requireUseRelation(openidHash, mac);
if (StringUtils.isBlank(device.getAgentId())) {
throw new RenException("设备尚未绑定角色");
}
AgentEntity agent = agentService.selectById(device.getAgentId());
if (agent == null || StringUtils.isBlank(agent.getTtsModelId())) {
throw new RenException("设备角色不存在");
}
// C 端只看平台预置音色（ai_tts_voice），不触智控台克隆音色链路（voiceCloneDao 依赖 sys_user 会话）
QueryWrapper<TimbreEntity> wrapper = new QueryWrapper<TimbreEntity>()
.eq("tts_model_id", agent.getTtsModelId());
if (StringUtils.isNotBlank(voiceName)) {
wrapper.like("name", voiceName);
}
wrapper.orderByAsc("sort");
List<TimbreEntity> list = Optional.ofNullable(timbreDao.selectList(wrapper)).orElseGet(java.util.ArrayList::new);
return list.stream()
.map(e -> {
VoiceDTO dto = new VoiceDTO(e.getId(), e.getName());
dto.setVoiceDemo(e.getVoiceDemo());
dto.setLanguages(e.getLanguages());
dto.setIsClone(false);
return dto;
})
.collect(java.util.stream.Collectors.toList());
}

    // ---------------------------------------------------------------- 解绑 / 注销

    @Override
    @Transactional(rollbackFor = Exception.class)
    public void unbindDevice(String openidHash, String mac) {
        DeviceEntity device = requireUseRelation(openidHash, mac);
        String realMac = device.getMacAddress();
        // 删该用户对此设备的全部关系行 → 设备回池，其他用户可重新激活（首绑锁定随之解除）
        appUserDeviceDao.deleteByOpenidAndMac(openidHash, realMac);
        // 设备维度闹钟随解绑重置（设备回池 = 恢复出厂口径）；版本递增避免设备端旧缓存漏感知
        deviceAlarmDao.delete(new QueryWrapper<DeviceAlarmEntity>().eq("mac_address", realMac));
        redisUtils.increment(ALARM_VERSION_KEY_PREFIX + realMac);
        publishAlarmSnapshot(realMac); // 广播空快照：在线设备收到 version 更大的空列表即清空本地闹钟
        log.info("[miniapp] unbind mac={} openid_hash={}", realMac, openidHash);
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public void cancelAccount(String openidHash) {
        AppUserEntity user = appUserDao.selectByOpenidHash(openidHash);
        if (user == null || (user.getStatus() != null && user.getStatus() == 0)) {
            throw new RenException("该微信账号已注销");
        }
        // 软注销：status=0（openid_hash 保留锚点，同 openid 不可再激活；app_user 行不复用）
        AppUserEntity mark = new AppUserEntity();
        mark.setId(user.getId());
        mark.setStatus(0);
        mark.setUpdatedAt(new Date());
        appUserDao.updateById(mark);
        // 名下设备全部回池
        appUserDeviceDao.deleteByOpenidHash(openidHash);
        // 全部会话即刻失效（含本次请求自身的 token）
        cancelSessions(openidHash);
        log.info("[miniapp] account cancelled openid_hash={}", openidHash);
    }

    /**
     * 清理指定用户全部会话。会话 key = miniapp:session:{token} → openid_hash（无反向索引），
     * 用 SCAN 游标遍历比对 value；当前会话规模小可接受，量大后应改为签发时维护
     * 反向索引集合（miniapp:session:idx:{openid_hash} → token set）
     */
    private void cancelSessions(String openidHash) {
        List<String> toDelete = new java.util.ArrayList<>();
        try (var cursor = redisTemplate.scan(
                ScanOptions.scanOptions().match(MiniappFilter.SESSION_KEY_PREFIX + "*").count(200).build())) {
            while (cursor.hasNext()) {
                String key = cursor.next();
                Object owner = redisTemplate.opsForValue().get(key);
                if (openidHash.equals(owner)) {
                    toDelete.add(key);
                }
            }
        }
        if (!toDelete.isEmpty()) {
            redisTemplate.delete(toDelete);
        }
    }

    // ---------------------------------------------------------------- 闹钟（设备维度）

    @Override
    public MiniappAlarmPageVO alarms(String openidHash, String mac) {
        DeviceEntity device = requireUseRelation(openidHash, mac);
        gcExpiredAlarms(device.getMacAddress()); // 过期一次性闹钟 GC（云端兑底，防离线设备连上后补响）
        List<DeviceAlarmEntity> list = deviceAlarmDao.selectList(new QueryWrapper<DeviceAlarmEntity>()
                .eq("mac_address", device.getMacAddress())
                .orderByAsc("alarm_time"));
        // serverVersion 取 Redis 计数器（单调不回退）：若取行内 max，删除最新行会导致版本回退、
        // 设备端“比版本号→整体替换”漏感知删除
        Object counter = redisUtils.get(ALARM_VERSION_KEY_PREFIX + device.getMacAddress());
        long serverVersion = counter == null ? maxVersion(list) : Long.parseLong(counter.toString());
        return new MiniappAlarmPageVO(serverVersion, list.stream().map(this::alarmVO).toList());
    }

    @Override
    public MiniappAlarmPageVO addAlarm(String openidHash, String mac, MiniappAlarmDTO dto) {
        DeviceEntity device = requireUseRelation(openidHash, mac);
        long version = nextVersion(device.getMacAddress());

        DeviceAlarmEntity entity = new DeviceAlarmEntity();
        applyDto(entity, dto, version);
        entity.setMacAddress(device.getMacAddress());
        entity.setCreatedAt(new Date());
        deviceAlarmDao.insert(entity);

        log.info("[miniapp] alarm added mac={} id={} version={}", device.getMacAddress(), entity.getId(), version);
        publishAlarmSnapshot(device.getMacAddress());
        return alarms(openidHash, mac);
    }

    @Override
    public MiniappAlarmPageVO updateAlarm(String openidHash, String mac, Long alarmId, MiniappAlarmDTO dto) {
        DeviceEntity device = requireUseRelation(openidHash, mac);
        DeviceAlarmEntity entity = deviceAlarmDao.selectById(alarmId);
        if (entity == null || !device.getMacAddress().equals(entity.getMacAddress())) {
            throw new RenException("闹钟不存在");
        }
        long version = nextVersion(device.getMacAddress());
        applyDto(entity, dto, version);
        entity.setUpdatedAt(new Date());
        deviceAlarmDao.updateById(entity);

        publishAlarmSnapshot(device.getMacAddress());
        return alarms(openidHash, mac);
    }

    @Override
    public MiniappAlarmPageVO deleteAlarm(String openidHash, String mac, Long alarmId) {
        DeviceEntity device = requireUseRelation(openidHash, mac);
        DeviceAlarmEntity entity = deviceAlarmDao.selectById(alarmId);
        if (entity == null || !device.getMacAddress().equals(entity.getMacAddress())) {
            throw new RenException("闹钟不存在");
        }
        deviceAlarmDao.deleteById(alarmId);
        nextVersion(device.getMacAddress()); // 版本号必须递增，设备端才能感知删除
        publishAlarmSnapshot(device.getMacAddress());
        return alarms(openidHash, mac);
    }

    // ---------------------------------------------------------------- 一句话设闹钟（语音设置，server 内部接口）

    @Override
    public ServerAlarmVO voiceAlarm(String mac, ServerAlarmDTO dto) {
        DeviceEntity device = findDevice(mac);
        if (device == null) {
            throw new RenException("设备不存在");
        }
        String realMac = device.getMacAddress();
        switch (dto.getAction()) {
            case "set":
                return voiceSet(realMac, dto);
            case "cancel":
                return voiceCancel(realMac, dto);
            default: // DTO 正则已限定 set/cancel/list，兜底走 list
                return voiceList(realMac);
        }
    }

    /** 语音设置：真实响铃重叠冲突判定（拒绝不覆盖）+ 数量上限 + date 绝对日期写入 + 快照下发 */
    private ServerAlarmVO voiceSet(String mac, ServerAlarmDTO dto) {
        if (StringUtils.isBlank(dto.getTime())) {
            throw new RenException("闹钟时间不能为空");
        }
        int repeat = dto.getRepeatMask() == null ? 0 : dto.getRepeatMask();
        if (repeat < 0 || repeat > 127) {
            throw new RenException("repeatMask 取值范围为 0~127");
        }
        String alarmDate = normalizeAlarmDate(dto.getAlarmDate(), repeat);
        if (repeat == 0 && alarmDate == null) {
            // 云端写入的一次性闹钟均携带绝对日期（口径见对接清单五-A），杜绝相对时间歧义与离线复活
            throw new RenException("一次性闹钟必须提供 date（YYYY-MM-DD，可按对话上下文中的当前日期换算）");
        }

        DeviceAlarmEntity overlap = findRingOverlap(mac, dto.getTime(), repeat, alarmDate, null);
        if (overlap != null) {
            ServerAlarmVO vo = ServerAlarmVO.of("conflict",
                    "该时刻已有会同时响铃的闹钟，不重复设置，可对我说取消，或在小程序里调整",
                    alarmVOList(mac));
            ServerAlarmVO.ConflictAlarm c = new ServerAlarmVO.ConflictAlarm();
            c.setTime(overlap.getAlarmTime());
            c.setRepeatMask(overlap.getRepeatMask());
            c.setAlarmDate(overlap.getAlarmDate());
            c.setDescribe(describeAlarm(overlap));
            vo.setConflictWith(c);
            log.info("[miniapp] voice alarm set conflict mac={} new({} repeat={} date={}) vs id={}",
                    mac, dto.getTime(), repeat, alarmDate, overlap.getId());
            return vo;
        }

        Long count = deviceAlarmDao.selectCount(new QueryWrapper<DeviceAlarmEntity>().eq("mac_address", mac));
        if (count != null && count >= ALARM_MAX_COUNT) {
            return ServerAlarmVO.of("limit_exceeded", "闹钟数量已达上限" + ALARM_MAX_COUNT + "条", alarmVOList(mac));
        }

        long version = nextVersion(mac);
        DeviceAlarmEntity entity = new DeviceAlarmEntity();
        entity.setMacAddress(mac);
        entity.setAlarmTime(dto.getTime());
        entity.setRepeatMask(repeat);
        entity.setAlarmDate(alarmDate);
        entity.setEnabled(1);
        entity.setRemark(trimRemark(StringUtils.isBlank(dto.getLabel()) ? "语音设置" : dto.getLabel()));
        entity.setVersion(version);
        entity.setCreatedAt(new Date());
        deviceAlarmDao.insert(entity);

        publishAlarmSnapshot(mac);
        log.info("[miniapp] voice alarm set mac={} id={} time={} repeat={} date={} version={}",
                mac, entity.getId(), dto.getTime(), repeat, alarmDate, version);
        return ServerAlarmVO.of("created", describeAlarm(entity) + " 已设置", alarmVOList(mac));
    }

    /** 语音取消：按 time/repeatMask/date 任意组合匹配启用中闹钟——唯一命中删除，多条命中引导用户说明 */
    private ServerAlarmVO voiceCancel(String mac, ServerAlarmDTO dto) {
        QueryWrapper<DeviceAlarmEntity> qw = new QueryWrapper<DeviceAlarmEntity>()
                .eq("mac_address", mac).eq("enabled", 1);
        boolean hasCriteria = false;
        if (StringUtils.isNotBlank(dto.getTime())) {
            qw.eq("alarm_time", dto.getTime());
            hasCriteria = true;
        }
        if (dto.getRepeatMask() != null) {
            qw.eq("repeat_mask", dto.getRepeatMask());
            hasCriteria = true;
        }
        if (StringUtils.isNotBlank(dto.getAlarmDate())) {
            qw.eq("alarm_date", dto.getAlarmDate());
            hasCriteria = true;
        }
        if (!hasCriteria) {
            throw new RenException("取消闹钟至少提供 time / date / repeatMask 之一");
        }
        List<DeviceAlarmEntity> matches = deviceAlarmDao.selectList(qw);
        if (matches.isEmpty()) {
            return ServerAlarmVO.of("not_found", "没有找到匹配的闹钟", alarmVOList(mac));
        }
        if (matches.size() > 1) {
            return ServerAlarmVO.of("ambiguous", "匹配到多条闹钟，需要用户说明取消哪一个", alarmVOList(mac));
        }
        DeviceAlarmEntity removed = matches.get(0);
        deviceAlarmDao.deleteById(removed.getId());
        nextVersion(mac); // 版本号必须递增，设备端才能感知删除
        publishAlarmSnapshot(mac);
        log.info("[miniapp] voice alarm cancel mac={} id={}", mac, removed.getId());
        return ServerAlarmVO.of("cancelled", describeAlarm(removed) + " 已取消", alarmVOList(mac));
    }

    /** 语音查询：当前全量闹钟（供 LLM 播报） */
    private ServerAlarmVO voiceList(String mac) {
        gcExpiredAlarms(mac);
        List<MiniappAlarmVO> list = alarmVOList(mac);
        return ServerAlarmVO.of("list", list.isEmpty() ? "当前没有闹钟" : "共" + list.size() + "条闹钟", list);
    }

    /**
     * 真实响铃重叠判定（口径：对接清单五-A"云端写入语义与冲突处理"，2026-10-27 定稿）：
     * 新闹钟（date=D，time=T）与存量启用闹钟在同一时刻会响才算冲突，而非"同 time 即冲突"。
     * 例：存量"工作日 07:00"（repeat=31），新设 2026-11-07 周六 07:00 → 31 与周六位(bit5)不相交，不冲突。
     */
    private DeviceAlarmEntity findRingOverlap(String mac, String time, int repeat, String alarmDate, Long excludeId) {
        QueryWrapper<DeviceAlarmEntity> qw = new QueryWrapper<DeviceAlarmEntity>()
                .eq("mac_address", mac).eq("enabled", 1).eq("alarm_time", time);
        if (excludeId != null) {
            qw.ne("id", excludeId); // 为二期 update 预留：改时刻时排除自身
        }
        List<DeviceAlarmEntity> existing = deviceAlarmDao.selectList(qw);
        for (DeviceAlarmEntity a : existing) {
            if (repeat == 0) {
                // 新闹钟为一次性：仅当存量在 D 当天也会响才重叠
                if (ringsOnDate(a, alarmDate)) {
                    return a;
                }
            } else {
                int aRepeat = a.getRepeatMask() == null ? 0 : a.getRepeatMask();
                if (aRepeat > 0) {
                    // 双方均为周期：任一星期位相交即同刻响
                    if ((aRepeat & repeat) != 0) {
                        return a;
                    }
                } else {
                    String aDate = a.getAlarmDate();
                    if (aDate == null) {
                        // 历史 null-date 一次性闹钟按"下一个HH:mm"触发，无法排除重叠，保守判冲突
                        return a;
                    }
                    if (((repeat >> weekdayBit(aDate)) & 1) != 0) {
                        return a;
                    }
                }
            }
        }
        return null;
    }

    /** 存量闹钟是否会在指定日期响 */
    private boolean ringsOnDate(DeviceAlarmEntity a, String date) {
        int aRepeat = a.getRepeatMask() == null ? 0 : a.getRepeatMask();
        if (aRepeat == 0) {
            String aDate = a.getAlarmDate();
            // null-date 一次性按"下一个HH:mm"触发，保守视为重叠
            return aDate == null || aDate.equals(date);
        }
        return ((aRepeat >> weekdayBit(date)) & 1) != 0;
    }

    /** ISO 日期 → weekday 位序（bit0=周一…bit6=周日，与五-A 定稿一致；LocalDate 周一=1） */
    private int weekdayBit(String isoDate) {
        return LocalDate.parse(isoDate).getDayOfWeek().getValue() - 1;
    }

    /**
     * 日期归一：date 仅对一次性闹钟（repeat=0）有效；周期闹钟带 date 一律忽略。
     * 校验真实日历日期且不早于今天（话术解析错误在此拦截，失败模式良性）。
     */
    private String normalizeAlarmDate(String alarmDate, int repeat) {
        if (repeat > 0 || StringUtils.isBlank(alarmDate)) {
            return null;
        }
        LocalDate d;
        try {
            d = LocalDate.parse(alarmDate);
        } catch (DateTimeParseException e) {
            throw new RenException("date 不是有效的日历日期（YYYY-MM-DD）");
        }
        if (d.isBefore(LocalDate.now())) {
            throw new RenException("date 不能早于今天");
        }
        return d.toString();
    }

    /**
     * 过期一次性闹钟 GC：repeat=0 且 alarm_date < 今天 → 删除 + 版本递增。
     * 挂点：① 快照构建时（publishAlarmSnapshot，任何变更都会触发）
     *      ② 小程序/语音查询列表时——防离线设备重连后补响已过期闹钟（云端 GC 兑底）。
     */
    private int gcExpiredAlarms(String mac) {
        List<DeviceAlarmEntity> expired = deviceAlarmDao.selectList(new QueryWrapper<DeviceAlarmEntity>()
                .eq("mac_address", mac).eq("repeat_mask", 0).isNotNull("alarm_date")
                .lt("alarm_date", LocalDate.now().toString()));
        if (expired.isEmpty()) {
            return 0;
        }
        deviceAlarmDao.deleteBatchIds(expired.stream().map(DeviceAlarmEntity::getId).toList());
        nextVersion(mac);
        log.info("[miniapp] expired alarms gc mac={} count={}", mac, expired.size());
        return expired.size();
    }

    private String trimRemark(String remark) {
        if (remark == null) {
            return null;
        }
        String t = remark.trim();
        return t.isEmpty() ? null : (t.length() > 64 ? t.substring(0, 64) : t);
    }

    /** 人类可读描述（供 LLM 播报上下文），如"工作日 07:00""2026-11-07(周六) 07:00""每天 07:00" */
    private String describeAlarm(DeviceAlarmEntity a) {
        int repeat = a.getRepeatMask() == null ? 0 : a.getRepeatMask();
        String time = a.getAlarmTime();
        if (repeat == 0) {
            String d = a.getAlarmDate();
            return d == null ? "一次性 " + time : d + "(" + WEEKDAY_NAMES[weekdayBit(d)] + ") " + time;
        }
        if (repeat == 127) {
            return "每天 " + time;
        }
        if (repeat == 31) {
            return "工作日 " + time;
        }
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < 7; i++) {
            if (((repeat >> i) & 1) != 0) {
                if (sb.length() > 0) {
                    sb.append("、");
                }
                sb.append(WEEKDAY_NAMES[i]);
            }
        }
        return sb + " " + time;
    }

    private List<MiniappAlarmVO> alarmVOList(String mac) {
        return deviceAlarmDao.selectList(new QueryWrapper<DeviceAlarmEntity>()
                .eq("mac_address", mac).orderByAsc("alarm_time"))
                .stream().map(this::alarmVO).toList();
    }

    // ---------------------------------------------------------------- 内部方法

    /**
     * 宽容查设备：精确 → 小写 → 大写（BLE 直读与产线预置的大小写口径待恬源对齐前先兼容）
     */
    private DeviceEntity findDevice(String mac) {
        if (StringUtils.isBlank(mac)) {
            return null;
        }
        String trimmed = mac.trim();
        DeviceEntity device = deviceService.getDeviceByMacAddress(trimmed);
        if (device == null) {
            device = deviceService.getDeviceByMacAddress(trimmed.toLowerCase());
        }
        if (device == null) {
            device = deviceService.getDeviceByMacAddress(trimmed.toUpperCase());
        }
        return device;
    }

    /**
     * 使用关系判权：C 端一切设备操作的前提（不经 device.userId / sys_user）
     */
    private DeviceEntity requireUseRelation(String openidHash, String mac) {
        DeviceEntity device = findDevice(mac);
        if (device == null) {
            throw new RenException("设备不存在");
        }
        if (appUserDeviceDao.countByOpenidAndMac(openidHash, device.getMacAddress()) == 0) {
            throw new RenException("无该设备的使用权限");
        }
        return device;
    }

    private void ensureAppUser(String openidHash) {
        AppUserEntity user = appUserDao.selectByOpenidHash(openidHash);
        if (user == null) {
            user = new AppUserEntity();
            user.setOpenidHash(openidHash);
            user.setStatus(1);
            user.setCreatedAt(new Date());
            appUserDao.insert(user);
        } else if (user.getStatus() != null && user.getStatus() == 0) {
            throw new RenException("该微信账号已注销");
        }
    }

    private MiniappTokenVO issueToken(String openidHash) {
        byte[] bytes = new byte[32];
        SECURE_RANDOM.nextBytes(bytes);
        String token = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
        long ttlSeconds = sessionTtlDays * 86400L;
        redisUtils.set(MiniappFilter.SESSION_KEY_PREFIX + token, openidHash, ttlSeconds);
        return new MiniappTokenVO(token, ttlSeconds);
    }

    private MiniappDeviceVO deviceVO(DeviceEntity device) {
        MiniappDeviceVO vo = new MiniappDeviceVO();
        vo.setMac(device.getMacAddress());
        vo.setAlias(device.getAlias());
        vo.setAgentId(device.getAgentId());
        Map<String, String> hashToAvatar = templateHashToAvatar();
        vo.setAvatarUrl(resolveAvatarUrl(device.getAgentId(), hashToAvatar));
        if (device.getAgentId() != null) {
            AgentEntity agent = agentService.selectById(device.getAgentId());
            if (agent != null) {
                vo.setAgentName(agent.getAgentName());
                // 当前音色回显：P2 摘要 / P5 选中态高亮；名称走 Redis 缓存，miss 时回源 ai_tts_voice
                vo.setTtsVoiceId(agent.getTtsVoiceId());
                vo.setTtsVoiceName(timbreModelService.getTimbreNameById(agent.getTtsVoiceId()));
            }
        }
        vo.setAppVersion(device.getAppVersion());
        vo.setLastConnectedAt(device.getLastConnectedAt() == null ? null
                : new SimpleDateFormat("yyyy-MM-dd HH:mm:ss").format(device.getLastConnectedAt()));
        return vo;
    }

    /**
     * 模板哈希映射：md5(templateId) 前 12 位 → avatarUrl。
     * 头像/简介是运营展示素材，单一数据源在 ai_agent_template（克隆实例不落库，
     * 运营改图全网即时生效），展示时按 agent_code 前缀哈希反查。
     */
    private Map<String, String> templateHashToAvatar() {
        Map<String, String> map = new HashMap<>();
        for (AgentTemplateEntity t : agentTemplateService.list()) {
            if (t.getId() != null) {
                map.put(org.springframework.util.DigestUtils
                        .md5DigestAsHex(t.getId().getBytes(StandardCharsets.UTF_8)).substring(0, MINI_CODE_HASH_LEN),
                        t.getAvatarUrl());
            }
        }
        return map;
    }

    /**
     * 当前角色头像回溯：agent_code 形如 MINI_{12位模板哈希}_{mac}，
     * 截取哈希段查模板；非 MINI 锚点（B 端自建/出厂角色）返回 null，UI 兜底占位图。
     */
    private String resolveAvatarUrl(String agentId, Map<String, String> hashToAvatar) {
        if (StringUtils.isBlank(agentId) || hashToAvatar.isEmpty()) {
            return null;
        }
        AgentEntity agent = agentService.selectById(agentId);
        String code = agent == null ? null : agent.getAgentCode();
        int hashEnd = MINI_CODE_PREFIX.length() + MINI_CODE_HASH_LEN;
        if (code == null || !code.startsWith(MINI_CODE_PREFIX) || code.length() < hashEnd) {
            return null;
        }
        String tplHash = code.substring(MINI_CODE_PREFIX.length(), hashEnd);
        return hashToAvatar.get(tplHash);
    }

    private MiniappAlarmVO alarmVO(DeviceAlarmEntity entity) {
        MiniappAlarmVO vo = new MiniappAlarmVO();
        vo.setId(entity.getId());
        vo.setTime(entity.getAlarmTime());
        vo.setRepeatMask(entity.getRepeatMask());
        vo.setAlarmDate(entity.getAlarmDate());
        vo.setRingtoneIndex(entity.getRingtoneIndex());
        vo.setVolume(entity.getVolume());
        vo.setEnabled(entity.getEnabled());
        vo.setRemark(entity.getRemark());
        vo.setVersion(entity.getVersion());
        return vo;
    }

    private void applyDto(DeviceAlarmEntity entity, MiniappAlarmDTO dto, long version) {
        entity.setAlarmTime(dto.getTime());
        int repeat = dto.getRepeatMask() == null ? 0 : dto.getRepeatMask();
        entity.setRepeatMask(repeat);
        // date 仅对一次性闹钟（repeat=0）有效；周期闹钟带 date 一律忽略
        entity.setAlarmDate(normalizeAlarmDate(dto.getAlarmDate(), repeat));
        entity.setRingtoneIndex(dto.getRingtoneIndex());
        entity.setVolume(dto.getVolume());
        entity.setEnabled(dto.getEnabled() == null ? 1 : dto.getEnabled());
        entity.setRemark(trimRemark(dto.getRemark()));
        entity.setVersion(version);
    }

    /**
     * 闹钟全量快照写 Redis + 变更广播（下发链路 b-③，协议 = 对接清单五-A）。
     * 数据面：key = fyai:alarm:snapshot:{mac}，值 = {"version":N,"alarms":[{id,time,repeat,enabled,bell{index,volume}}]}
     *        存纯 JSON 字符串（StringRedisTemplate），xiaozhi-server 直接 json.loads；
     * 控制面：PUBLISH fyai:alarm:changed → payload = mac，xiaozhi-server 常驻订阅，收到后拉快照对在线连接下发 SetAlarms。
     * 口径：每次变更均全量下发（≤20 条约 1~2KB），设备端按 version 比本地大才整体替换，天然幂等防乱序；
     *      下发失败静默（不影响 CRUD），设备离线时由建连全量推送兜底（重连即同步，最终一致）。
     * repeatMask 位序注意：小程序规格 4.10 为 bit0=周一…bit6=周日，对接清单五-A 为 bit0=周日…bit6=周六，
     *      31=工作日/127=每天 两口径一致，单日位序待与固件定稿前保持透传（勿在云端换算）。
     */
    private void publishAlarmSnapshot(String mac) {
        try {
            gcExpiredAlarms(mac); // 过期一次性闹钟 GC（快照构建时兑底，防离线复活）
            List<DeviceAlarmEntity> list = deviceAlarmDao.selectList(new QueryWrapper<DeviceAlarmEntity>()
                    .eq("mac_address", mac)
                    .orderByAsc("alarm_time"));
            Object counter = redisUtils.get(ALARM_VERSION_KEY_PREFIX + mac);
            long version = counter == null ? maxVersion(list) : Long.parseLong(counter.toString());

            List<Map<String, Object>> alarms = new java.util.ArrayList<>();
            for (DeviceAlarmEntity e : list) {
                Map<String, Object> a = new LinkedHashMap<>();
                a.put("id", "alm_" + e.getId());
                a.put("time", e.getAlarmTime());
                a.put("repeat", e.getRepeatMask() == null ? 0 : e.getRepeatMask());
                a.put("enabled", e.getEnabled() == null || e.getEnabled() == 1);
                if (e.getAlarmDate() != null) {
                    a.put("date", e.getAlarmDate()); // 一次性闹钟绝对日期（五-A 契约，固件可选消费）
                }
                Map<String, Object> bell = new LinkedHashMap<>();
                bell.put("index", e.getRingtoneIndex() == null ? 0 : e.getRingtoneIndex());
                bell.put("volume", e.getVolume() == null ? 70 : e.getVolume());
                a.put("bell", bell);
                alarms.add(a);
            }
            Map<String, Object> snapshot = new LinkedHashMap<>();
            snapshot.put("version", version);
            snapshot.put("alarms", alarms);

            String json = SNAPSHOT_MAPPER.writeValueAsString(snapshot);
            stringRedisTemplate.opsForValue().set(ALARM_SNAPSHOT_KEY_PREFIX + mac, json);
            stringRedisTemplate.convertAndSend(ALARM_CHANGED_CHANNEL, mac);
            log.info("[miniapp] alarm snapshot published mac={} version={} count={}", mac, version, alarms.size());
        } catch (Exception ex) {
            log.error("[miniapp] alarm snapshot publish failed mac={}", mac, ex);
        }
    }

    private long maxVersion(List<DeviceAlarmEntity> list) {
        return list.stream().mapToLong(e -> e.getVersion() == null ? 0L : e.getVersion()).max().orElse(0L);
    }

    /**
     * 设备维度配置版本号：Redis 自增，删除也递增（行内 version 只增不减）
     */
    private long nextVersion(String mac) {
        Number n = redisUtils.increment(ALARM_VERSION_KEY_PREFIX + mac, RedisUtils.NOT_EXPIRE);
        return n == null ? System.currentTimeMillis() : n.longValue();
    }
}

