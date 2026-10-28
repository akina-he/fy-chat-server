package xiaozhi.modules.miniapp.vo;

import java.io.Serializable;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * 会话签发结果 VO
 */
@Data
@Schema(description = "小程序会话")
@NoArgsConstructor
@AllArgsConstructor
public class MiniappTokenVO implements Serializable {
    private static final long serialVersionUID = 1L;

    @Schema(description = "会话token（请求头 X-Mini-Token 携带）")
    private String token;

    @Schema(description = "有效期（秒）")
    private Long expiresIn;
}

