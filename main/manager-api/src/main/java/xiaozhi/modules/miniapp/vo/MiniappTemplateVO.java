package xiaozhi.modules.miniapp.vo;

import java.io.Serializable;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

/**
 * 角色模板卡片 VO（ToC 角色列表页）
 */
@Data
@Schema(description = "小程序-角色模板")
public class MiniappTemplateVO implements Serializable {
    private static final long serialVersionUID = 1L;

    @Schema(description = "模板ID（ai_agent_template.id）")
    private String templateId;

    @Schema(description = "角色名称")
    private String agentName;

    @Schema(description = "角色卡片头像URL（未配置为 null）")
    private String avatarUrl;

    @Schema(description = "一句话人设（卡片副标题，未配置为 null）")
    private String intro;
}

