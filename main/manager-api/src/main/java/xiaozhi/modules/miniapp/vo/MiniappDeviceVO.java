package xiaozhi.modules.miniapp.vo;

import java.io.Serializable;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

/**
 * 我的设备 VO（经 app_user_device 关系表查出，不走 device.userId）
 */
@Data
@Schema(description = "小程序-我的设备")
public class MiniappDeviceVO implements Serializable {
    private static final long serialVersionUID = 1L;

    @Schema(description = "设备MAC")
    private String mac;

    @Schema(description = "设备别名")
    private String alias;

    @Schema(description = "当前角色ID（agentId）")
    private String agentId;

    @Schema(description = "当前角色名称")
    private String agentName;

    @Schema(description = "当前角色头像URL（回溯角色模板，非MINI锚点角色为null，UI兜底占位图）")
    private String avatarUrl;

    @Schema(description = "当前音色ID（agent.tts_voice_id，P5 选中态高亮用）")
    private String ttsVoiceId;

    @Schema(description = "当前音色名称（P2 摘要/P5 回显用）")
    private String ttsVoiceName;

    @Schema(description = "最后连接时间")
    private String lastConnectedAt;

    @Schema(description = "固件版本号")
    private String appVersion;
}

