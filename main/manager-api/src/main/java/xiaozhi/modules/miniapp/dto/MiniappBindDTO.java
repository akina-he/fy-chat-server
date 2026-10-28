package xiaozhi.modules.miniapp.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import lombok.Data;

/**
 * 激活绑定 DTO
 */
@Data
@Schema(description = "小程序-激活绑定")
public class MiniappBindDTO {

    @Schema(description = "wx.login 获取的 code（一次性，服务端 code2session 换 openid）")
    @NotBlank(message = "code不能为空")
    private String code;

    @Schema(description = "设备MAC（BLE 配网成功后直读，如 advertisData）")
    @NotBlank(message = "mac不能为空")
    private String mac;
}

