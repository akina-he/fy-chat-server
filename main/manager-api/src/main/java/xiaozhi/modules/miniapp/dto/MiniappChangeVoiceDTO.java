package xiaozhi.modules.miniapp.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import lombok.Data;

/**
 * 切换音色 DTO（仅 ToC）
 */
@Data
@Schema(description = "小程序-切换音色")
public class MiniappChangeVoiceDTO {

    @Schema(description = "目标音色ID（TimbreController 音色资源）")
    @NotBlank(message = "voiceId不能为空")
    private String voiceId;
}

