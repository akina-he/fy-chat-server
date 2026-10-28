package xiaozhi.modules.miniapp.controller;

import java.util.List;

import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import xiaozhi.common.utils.Result;
import xiaozhi.modules.miniapp.context.MiniappContext;
import xiaozhi.modules.miniapp.dto.MiniappAlarmDTO;
import xiaozhi.modules.miniapp.dto.MiniappBindDTO;
import xiaozhi.modules.miniapp.dto.MiniappChangeAgentDTO;
import xiaozhi.modules.miniapp.dto.MiniappChangeVoiceDTO;
import xiaozhi.modules.miniapp.dto.MiniappSessionDTO;
import xiaozhi.modules.miniapp.service.MiniappService;
import xiaozhi.modules.miniapp.vo.MiniappAlarmPageVO;
import xiaozhi.modules.miniapp.vo.MiniappDeviceVO;
import xiaozhi.modules.miniapp.vo.MiniappTemplateVO;
import xiaozhi.modules.miniapp.vo.MiniappTokenVO;
import xiaozhi.modules.model.dto.VoiceDTO;

/**
 * 小程序 C 端统一接口（§3.7-b）
 *
 * 鉴权：/miniapp/bind 与 /miniapp/session 匿名（微信 code 一次性）；
 * 其余接口要求 X-Mini-Token，经 MiniappFilter 验会话。
 */
@Validated
@RestController
@RequestMapping("miniapp")
@RequiredArgsConstructor
@Tag(name = "小程序 C 端")
public class MiniappController {

    private final MiniappService miniappService;

    @PostMapping("bind")
    @Operation(summary = "① 激活绑定", description = "code2session + mac 预置校验 + 首绑锁定，签发 30 天会话")
    public Result<MiniappTokenVO> bind(@Valid @RequestBody MiniappBindDTO dto) {
        return new Result<MiniappTokenVO>().ok(miniappService.bind(dto));
    }

    @PostMapping("session")
    @Operation(summary = "再登录", description = "老用户静默 wx.login 换新会话")
    public Result<MiniappTokenVO> session(@Valid @RequestBody MiniappSessionDTO dto) {
        return new Result<MiniappTokenVO>().ok(miniappService.session(dto));
    }

    @GetMapping("devices")
    @Operation(summary = "② 我的设备列表", description = "经 app_user_device 使用关系查出，不走 device.userId")
    public Result<List<MiniappDeviceVO>> devices() {
        return new Result<List<MiniappDeviceVO>>().ok(miniappService.devices(MiniappContext.openidHash()));
    }

    @GetMapping("templates")
    @Operation(summary = "角色模板列表", description = "ToC 角色选择页")
    public Result<List<MiniappTemplateVO>> templates() {
        return new Result<List<MiniappTemplateVO>>().ok(miniappService.templates());
    }

    @PutMapping("devices/{mac}/agent")
    @Operation(summary = "③ 切换角色", description = "克隆模板建私有 agent（幂等复用），B2B 场景出厂锁定不开放")
    public Result<MiniappDeviceVO> changeAgent(@PathVariable String mac,
            @Valid @RequestBody MiniappChangeAgentDTO dto) {
        return new Result<MiniappDeviceVO>()
                .ok(miniappService.changeAgent(MiniappContext.openidHash(), mac, dto.getTemplateId()));
    }

    @PutMapping("devices/{mac}/voice")
    @Operation(summary = "④ 切换音色", description = "更新私有 agent 的音色配置")
    public Result<MiniappDeviceVO> changeVoice(@PathVariable String mac,
            @Valid @RequestBody MiniappChangeVoiceDTO dto) {
        return new Result<MiniappDeviceVO>()
                .ok(miniappService.changeVoice(MiniappContext.openidHash(), mac, dto.getVoiceId()));
    }

    @GetMapping("devices/{mac}/voices")
    @Operation(summary = "④-a 音色列表", description = "设备当前角色 TTS 模型下的可选音色，voiceDemo 为试听 URL")
    public Result<List<VoiceDTO>> voices(@PathVariable String mac,
            @RequestParam(required = false) String voiceName) {
        return new Result<List<VoiceDTO>>()
                .ok(miniappService.voices(MiniappContext.openidHash(), mac, voiceName));
    }

    @DeleteMapping("devices/{mac}")
    @Operation(summary = "⑥ 设备解绑", description = "删使用关系（设备回池可再激活）+ 清空设备闹钟")
    public Result<Void> unbind(@PathVariable String mac) {
        miniappService.unbindDevice(MiniappContext.openidHash(), mac);
        return new Result<Void>();
    }

    @PostMapping("account/cancel")
    @Operation(summary = "⑦ 账号注销", description = "软注销 + 删全部关系行 + 删全部会话（微信上架审核要求）")
    public Result<Void> cancelAccount() {
        miniappService.cancelAccount(MiniappContext.openidHash());
        return new Result<Void>();
    }

    @GetMapping("devices/{mac}/alarms")
    @Operation(summary = "⑤ 闹钟列表", description = "设备维度配置，比版本号整体替换")
    public Result<MiniappAlarmPageVO> alarms(@PathVariable String mac) {
        return new Result<MiniappAlarmPageVO>().ok(miniappService.alarms(MiniappContext.openidHash(), mac));
    }

    @PostMapping("devices/{mac}/alarms")
    @Operation(summary = "⑤ 闹钟新增")
    public Result<MiniappAlarmPageVO> addAlarm(@PathVariable String mac,
            @Valid @RequestBody MiniappAlarmDTO dto) {
        return new Result<MiniappAlarmPageVO>()
                .ok(miniappService.addAlarm(MiniappContext.openidHash(), mac, dto));
    }

    @PutMapping("devices/{mac}/alarms/{alarmId}")
    @Operation(summary = "⑤ 闹钟更新")
    public Result<MiniappAlarmPageVO> updateAlarm(@PathVariable String mac, @PathVariable Long alarmId,
            @Valid @RequestBody MiniappAlarmDTO dto) {
        return new Result<MiniappAlarmPageVO>()
                .ok(miniappService.updateAlarm(MiniappContext.openidHash(), mac, alarmId, dto));
    }

    @DeleteMapping("devices/{mac}/alarms/{alarmId}")
    @Operation(summary = "⑤ 闹钟删除")
    public Result<MiniappAlarmPageVO> deleteAlarm(@PathVariable String mac, @PathVariable Long alarmId) {
        return new Result<MiniappAlarmPageVO>()
                .ok(miniappService.deleteAlarm(MiniappContext.openidHash(), mac, alarmId));
    }
}

