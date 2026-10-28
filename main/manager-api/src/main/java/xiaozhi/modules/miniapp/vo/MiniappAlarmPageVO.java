package xiaozhi.modules.miniapp.vo;

import java.io.Serializable;
import java.util.List;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * 闹钟列表 VO（比版本号 → 整体替换，天然幂等）
 */
@Data
@Schema(description = "小程序-设备闹钟列表")
@NoArgsConstructor
@AllArgsConstructor
public class MiniappAlarmPageVO implements Serializable {
    private static final long serialVersionUID = 1L;

    @Schema(description = "服务端当前配置版本号（设备端同步比较用）")
    private Long serverVersion;

    @Schema(description = "闹钟列表")
    private List<MiniappAlarmVO> alarms;
}

