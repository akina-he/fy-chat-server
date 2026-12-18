package xiaozhi.modules.miniapp.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.Size;
import lombok.Data;

/**
 * 修改设备别名 DTO（仅 ToC）
 */
@Data
@Schema(description = "小程序-修改设备别名")
public class MiniappDeviceAliasDTO {

    @Schema(description = "设备别名（设备全局单值，写 ai_device.alias；空串/null = 清除别名）")
    @Size(max = 64, message = "别名最长64字")
    private String alias;
}

