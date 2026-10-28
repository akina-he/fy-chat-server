package xiaozhi.modules.miniapp.dto;

import java.io.Serializable;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import lombok.Data;

/**
 * 一句话设闹钟（语音设置）内部接口 DTO
 * 调用方：xiaozhi-server alarm_clock 插件（server 密钥鉴权），LLM function-call 输出的结构化参数
 */
@Data
@Schema(description = "语音设置闹钟")
public class ServerAlarmDTO implements Serializable {
    private static final long serialVersionUID = 1L;

    @Schema(description = "动作：set（设置）/ cancel（取消）/ list（查询）")
    @NotBlank(message = "action不能为空")
    @Pattern(regexp = "^(set|cancel|list)$", message = "action 仅支持 set/cancel/list")
    private String action;

    @Schema(description = "触发时刻 HH:mm（set 必填；cancel 可选匹配条件）")
    @Pattern(regexp = "^([01]\\d|2[0-3]):[0-5]\\d$", message = "time格式应为 HH:mm")
    private String time;

    @Schema(description = "重复规则 weekday 位掩码（bit0=周一…bit6=周日；0=一次性，set 时必带 alarmDate）")
    private Integer repeatMask;

    @Schema(description = "一次性闹钟绝对触发日期 YYYY-MM-DD（set：repeatMask=0 时必填；cancel：可选匹配条件）")
    @Pattern(regexp = "^\\d{4}-\\d{2}-\\d{2}$", message = "alarmDate格式应为 YYYY-MM-DD")
    private String alarmDate;

    @Schema(description = "话术关键词（可选，存入 remark，如\"起床\"）")
    @Size(max = 64, message = "label最长64字")
    private String label;
}

