package xiaozhi.modules.miniapp.vo;

import java.io.Serializable;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

/**
 * 单条闹钟 VO
 */
@Data
@Schema(description = "小程序-单条闹钟")
public class MiniappAlarmVO implements Serializable {
    private static final long serialVersionUID = 1L;

    @Schema(description = "闹钟ID")
    private Long id;

    @Schema(description = "触发时刻 HH:mm")
    private String time;

    @Schema(description = "重复规则 weekday 位掩码（bit0=周一…bit6=周日，0=仅一次）")
    private Integer repeatMask;

    @Schema(description = "一次性闹钟绝对触发日期（repeatMask=0 时有效）")
    private String alarmDate;

    @Schema(description = "铃声资源索引")
    private Integer ringtoneIndex;

    @Schema(description = "铃声音量")
    private Integer volume;

    @Schema(description = "开关（1开 0关）")
    private Integer enabled;

    @Schema(description = "备注（语音设置存话术关键词）")
    private String remark;

    @Schema(description = "版本号")
    private Long version;
}

