package xiaozhi.modules.miniapp.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import lombok.Data;

/**
 * 切换角色 DTO（仅 ToC；B2B 出厂角色锁定）
 */
@Data
@Schema(description = "小程序-切换角色")
public class MiniappChangeAgentDTO {

    @Schema(description = "目标角色模板ID（ai_agent_template.id）")
    @NotBlank(message = "templateId不能为空")
    private String templateId;
}

