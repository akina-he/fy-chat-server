package xiaozhi.modules.miniapp.entity;

import java.io.Serializable;
import java.util.Date;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

/**
 * 小程序 C 端用户身份表
 * 身份与归属分离：本表只承载"谁在用"，归属链（device.userId）保持 B 端语义
 */
@Data
@Schema(description = "小程序C端用户身份")
@TableName("app_user")
public class AppUserEntity implements Serializable {
    private static final long serialVersionUID = 1L;

    @TableId(type = IdType.AUTO)
    @Schema(description = "主键")
    private Long id;

    @Schema(description = "微信openid伪匿名锚点 sha256(openid+服务端salt)，明文不落库")
    private String openidHash;

    @Schema(description = "手机号密文（ToC补绑预留列）")
    private byte[] phoneEnc;

    @Schema(description = "手机号补绑时间（预留）")
    private Date phoneVerifiedAt;

    @Schema(description = "状态（1正常 0已注销）")
    private Integer status;

    @Schema(description = "创建时间")
    private Date createdAt;

    @Schema(description = "更新时间")
    private Date updatedAt;
}

