package xiaozhi.modules.miniapp.controller;

import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import xiaozhi.common.utils.Result;
import xiaozhi.modules.miniapp.dto.ServerAlarmDTO;
import xiaozhi.modules.miniapp.service.MiniappService;
import xiaozhi.modules.miniapp.vo.ServerAlarmVO;

/**
 * 一句话设闹钟（语音设置）内部接口
 *
 * 调用方：xiaozhi-server alarm_clock function-call 插件（对话链路内 LLM 触发）。
 * 鉴权：/server/device/** 挂 server 密钥过滤器（ShiroConfig，同 /config/** 口径），
 * 与 /miniapp/**（C 端 token）、oauth2（B 端）三套互不渗透——严禁挪到小程序前缀下。
 * 写路径与小程序闹钟 CRUD 同源（同表/同版本号计数/同快照下发链路），
 * 云端写入的一次性闹钟均携带 alarm_date（绝对日期），冲突判定按真实响铃重叠计算。
 */
@RestController
@RequestMapping("/server/device")
@RequiredArgsConstructor
@Tag(name = "服务间接口-语音设置闹钟", description = "xiaozhi-server 对话服务经 server 密钥调用")
public class ServerAlarmController {

    private final MiniappService miniappService;

    @PostMapping("/{mac}/alarm")
    @Operation(summary = "语音设置闹钟", description = "action=set/cancel/list；set 含真实响铃重叠冲突判定（拒绝不覆盖）")
    public Result<ServerAlarmVO> alarm(@PathVariable String mac, @Valid @RequestBody ServerAlarmDTO dto) {
        return new Result<ServerAlarmVO>().ok(miniappService.voiceAlarm(mac, dto));
    }
}

