package xiaozhi.modules.miniapp.service;

import java.util.List;

import xiaozhi.modules.miniapp.dto.MiniappAlarmDTO;
import xiaozhi.modules.miniapp.dto.MiniappBindDTO;
import xiaozhi.modules.miniapp.dto.MiniappSessionDTO;
import xiaozhi.modules.miniapp.dto.ServerAlarmDTO;
import xiaozhi.modules.miniapp.vo.MiniappAlarmPageVO;
import xiaozhi.modules.miniapp.vo.MiniappDeviceVO;
import xiaozhi.modules.miniapp.vo.MiniappTemplateVO;
import xiaozhi.modules.miniapp.vo.MiniappTokenVO;
import xiaozhi.modules.miniapp.vo.ServerAlarmVO;
import xiaozhi.modules.model.dto.VoiceDTO;

/**
 * 小程序 C 端统一服务（§3.7-b 六项接口 + 闹钟 CRUD）
 */
public interface MiniappService {

    /** ① 激活绑定：code2session + mac 预置校验 + 首绑锁定 + 签发会话 */
    MiniappTokenVO bind(MiniappBindDTO dto);

    /** 再登录：老用户静默 wx.login 换新会话（openid_hash 已知） */
    MiniappTokenVO session(MiniappSessionDTO dto);

    /** ② 我的设备列表（含当前角色详情） */
    List<MiniappDeviceVO> devices(String openidHash);

    /** 角色模板列表（ToC 角色选择页） */
    List<MiniappTemplateVO> templates();

    /** ③ 切换角色：克隆模板建私有 agent（幂等复用）+ 换绑 device.agent_id */
    MiniappDeviceVO changeAgent(String openidHash, String mac, String templateId);

    /** ④ 切换音色：更新私有 agent 的 tts_voice_id */
    MiniappDeviceVO changeVoice(String openidHash, String mac, String voiceId);

    /** ④-a 音色列表：设备当前角色 TTS 模型下的可选音色（含试听 URL） */
    List<VoiceDTO> voices(String openidHash, String mac, String voiceName);

    /** ④-b 修改设备别名：设备全局单值（写 ai_device.alias，B 端/通讯录回显同步可见）；空串/null 清除 */
    MiniappDeviceVO changeAlias(String openidHash, String mac, String alias);

    /** ⑤ 闹钟列表（设备维度） */
    MiniappAlarmPageVO alarms(String openidHash, String mac);

    /** 闹钟新增 */
    MiniappAlarmPageVO addAlarm(String openidHash, String mac, MiniappAlarmDTO dto);

    /** 闹钟更新 */
    MiniappAlarmPageVO updateAlarm(String openidHash, String mac, Long alarmId, MiniappAlarmDTO dto);

    /** 闹钟删除 */
    MiniappAlarmPageVO deleteAlarm(String openidHash, String mac, Long alarmId);

    /** 设备解绑：删使用关系（设备回池可再激活）+ 清闹钟 */
    void unbindDevice(String openidHash, String mac);

    /** 账号注销：软注销（status=0）+ 删全部使用关系 + 删全部会话 */
    void cancelAccount(String openidHash);

    /**
     * 一句话设闹钟（语音设置，xiaozhi-server function-call 插件经 server 密钥调内部接口）。
     * set/cancel/list 三动作；set 含真实响铃重叠冲突判定（拒绝不覆盖）；
     * 与小程序 CRUD 共用版本号计数与快照下发链路。
     */
    ServerAlarmVO voiceAlarm(String mac, ServerAlarmDTO dto);
}

