package xiaozhi.modules.miniapp.dao;

import java.util.List;

import org.apache.ibatis.annotations.Delete;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

import xiaozhi.common.dao.BaseDao;
import xiaozhi.modules.miniapp.entity.AppUserDeviceEntity;
import xiaozhi.modules.miniapp.vo.MiniappDeviceVO;

@Mapper
public interface AppUserDeviceDao extends BaseDao<AppUserDeviceEntity> {

    @Select("SELECT * FROM app_user_device WHERE openid_hash = #{openidHash} "
            + "AND mac_address = #{macAddress} LIMIT 1")
    AppUserDeviceEntity selectByOpenidAndMac(@Param("openidHash") String openidHash,
            @Param("macAddress") String macAddress);

    @Select("SELECT * FROM app_user_device WHERE mac_address = #{macAddress} LIMIT 1")
    AppUserDeviceEntity selectByMac(@Param("macAddress") String macAddress);

    @Select("SELECT COUNT(1) FROM app_user_device WHERE openid_hash = #{openidHash} AND mac_address = #{macAddress}")
    int countByOpenidAndMac(@Param("openidHash") String openidHash, @Param("macAddress") String macAddress);

    @Delete("DELETE FROM app_user_device WHERE openid_hash = #{openidHash} AND mac_address = #{macAddress}")
    int deleteByOpenidAndMac(@Param("openidHash") String openidHash, @Param("macAddress") String macAddress);

    @Delete("DELETE FROM app_user_device WHERE openid_hash = #{openidHash}")
    int deleteByOpenidHash(@Param("openidHash") String openidHash);

    /**
     * 我的设备列表（经使用关系表查，不走 device.userId）
     */
    @Select("SELECT d.mac_address AS mac, d.alias, d.agent_id AS agentId, "
            + "a.agent_name AS agentName, "
            + "a.tts_voice_id AS ttsVoiceId, v.name AS ttsVoiceName, "
            + "d.last_connected_at AS lastConnectedAt, "
            + "d.app_version AS appVersion "
            + "FROM app_user_device ud "
            + "JOIN ai_device d ON d.mac_address = ud.mac_address "
            + "LEFT JOIN ai_agent a ON a.id = d.agent_id "
            + "LEFT JOIN ai_tts_voice v ON v.id = a.tts_voice_id "
            + "WHERE ud.openid_hash = #{openidHash} "
            + "ORDER BY ud.bind_at DESC")
    List<MiniappDeviceVO> selectDevicesByOpenidHash(@Param("openidHash") String openidHash);
}

