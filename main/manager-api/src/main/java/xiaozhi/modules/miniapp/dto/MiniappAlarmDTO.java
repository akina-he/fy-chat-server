package xiaozhi.modules.miniapp.dto;

import java.io.Serializable;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import lombok.Data;

/**
 * 闹钟新增/更新 DTO
 */
@Data
@Schema(description = "小程序-闹钟配置")
public class MiniappAlarmDTO implements Serializable {
    private static final long serialVersionUID = 1L;

    @Schema(description = "触发时刻 HH:mm")
    @NotBlank(message = "time不能为空")
    @Pattern(regexp = "^([01]\\d|2[0-3]):[0-5]\\d$", message = "time格式应为 HH:mm")
    private String time;

    @Schema(description = "重复规则 weekday 位掩码（bit0=周一…bit6=周日，0=仅一次）")
    private Integer repeatMask;

    @Schema(description = "一次性闹钟绝对触发日期（可选，repeatMask=0 时有效，YYYY-MM-DD；云端校验真实日历日期）")
    @Pattern(regexp = "^\\d{4}-\\d{2}-\\d{2}$", message = "alarmDate格式应为 YYYY-MM-DD")
    private String alarmDate;

    @Schema(description = "铃声资源索引（枚举待恬源确认）")
    private Integer ringtoneIndex;

    @Schema(description = "铃声音量")
    private Integer volume;

    @Schema(description = "开关（1开 0关，默认1）")
    private Integer enabled;

    @Schema(description = "备注（可选，仅 C 端展示）")
    @Size(max = 64, message = "备注最长64字")
    private String remark;
}

