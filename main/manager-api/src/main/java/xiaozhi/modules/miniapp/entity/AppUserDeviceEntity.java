package xiaozhi.modules.miniapp.entity;

import java.io.Serializable;
import java.util.Date;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

/**
 * 小程序用户-设备使用关系表（一人一设备一行）
 * 首绑锁定靠 uk_mac(mac_address) 唯一约束——DB 硬保证，并发绑定由 DuplicateKeyException 兜底
 */
@Data
@Schema(description = "小程序用户-设备使用关系")
@TableName("app_user_device")
public class AppUserDeviceEntity implements Serializable {
    private static final long serialVersionUID = 1L;

    @TableId(type = IdType.AUTO)
    @Schema(description = "主键")
    private Long id;

    @Schema(description = "C端用户锚点（app_user.openid_hash）")
    private String openidHash;

    @Schema(description = "设备MAC（与 ai_device.mac_address 同口径）")
    private String macAddress;

    @Schema(description = "绑定时间")
    private Date bindAt;
}

