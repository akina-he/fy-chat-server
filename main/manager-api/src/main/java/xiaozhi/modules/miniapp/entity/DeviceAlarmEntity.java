package xiaozhi.modules.miniapp.entity;

import java.io.Serializable;
import java.util.Date;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

/**
 * 设备闹钟配置表
 * 云端只负责存储与下发同步（iot commands SetAlarms），触发完全在设备端 RTC
 */
@Data
@Schema(description = "设备闹钟配置")
@TableName("ai_device_alarm")
public class DeviceAlarmEntity implements Serializable {
    private static final long serialVersionUID = 1L;

    @TableId(type = IdType.AUTO)
    @Schema(description = "主键")
    private Long id;

    @Schema(description = "设备MAC（闹钟挂设备维度，切角色不失效）")
    private String macAddress;

    @Schema(description = "触发时刻 HH:mm")
    private String alarmTime;

    @Schema(description = "一次性闹钟绝对触发日期（repeat_mask=0 时有效，YYYY-MM-DD；NULL=按下一个HH:mm触发）")
    private String alarmDate;

    @Schema(description = "重复规则 weekday 位掩码（bit0=周一…bit6=周日，0=仅一次）")
    private Integer repeatMask;

    @Schema(description = "铃声资源索引（枚举待恬源确认）")
    private Integer ringtoneIndex;

    @Schema(description = "铃声音量")
    private Integer volume;

    @Schema(description = "开关（1开 0关）")
    private Integer enabled;

    @Schema(description = "备注（语音设置存话术关键词）")
    private String remark;

    @Schema(description = "配置版本号（设备端增量同步幂等防乱序）")
    private Long version;

    @Schema(description = "创建时间")
    private Date createdAt;

    @Schema(description = "更新时间")
    private Date updatedAt;
}

