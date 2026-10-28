package xiaozhi.modules.miniapp.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import lombok.Data;

/**
 * 再登录 DTO（老用户静默 wx.login 换新会话）
 */
@Data
@Schema(description = "小程序-再登录")
public class MiniappSessionDTO {

    @Schema(description = "wx.login 获取的 code（一次性）")
    @NotBlank(message = "code不能为空")
    private String code;
}

