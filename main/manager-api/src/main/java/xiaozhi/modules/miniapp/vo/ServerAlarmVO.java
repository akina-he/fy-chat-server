package xiaozhi.modules.miniapp.vo;

import java.io.Serializable;
import java.util.List;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

/**
 * 一句话设闹钟（语音设置）结果 VO
 * status 语义由插件转译为 TTS 引导；conflictWith 供 LLM 播报存量上下文（"你已有工作日 7 点的闹钟"）
 */
@Data
@Schema(description = "语音设置闹钟结果")
public class ServerAlarmVO implements Serializable {
    private static final long serialVersionUID = 1L;

    @Schema(description = "结果状态：created 已创建 / conflict 时刻冲突被拒 / cancelled 已取消 / " +
            "not_found 未找到匹配 / ambiguous 匹配到多条 / limit_exceeded 超数量上限 / list 查询结果")
    private String status;

    @Schema(description = "基础结果文案（云端中性口吻，插件交给 LLM 按角色人设润色播报）")
    private String message;

    @Schema(description = "冲突存量闹钟摘要（仅 status=conflict 时非空）")
    private ConflictAlarm conflictWith;

    @Schema(description = "当前设备全量闹钟列表（供 LLM 播报/取消引导）")
    private List<MiniappAlarmVO> alarms;

    @Data
    @Schema(description = "冲突存量闹钟摘要")
    public static class ConflictAlarm implements Serializable {
        private static final long serialVersionUID = 1L;

        @Schema(description = "触发时刻 HH:mm")
        private String time;

        @Schema(description = "重复规则位掩码（bit0=周一…bit6=周日，0=一次性）")
        private Integer repeatMask;

        @Schema(description = "一次性闹钟触发日期（可能为 null，历史数据按\"下一个HH:mm\"触发）")
        private String alarmDate;

        @Schema(description = "人类可读描述，如\"工作日 07:00\"")
        private String describe;
    }

    public static ServerAlarmVO of(String status, String message, List<MiniappAlarmVO> alarms) {
        ServerAlarmVO vo = new ServerAlarmVO();
        vo.setStatus(status);
        vo.setMessage(message);
        vo.setAlarms(alarms);
        return vo;
    }
}

