package xiaozhi.modules.miniapp.dao;

import org.apache.ibatis.annotations.Mapper;

import xiaozhi.common.dao.BaseDao;
import xiaozhi.modules.miniapp.entity.DeviceAlarmEntity;

@Mapper
public interface DeviceAlarmDao extends BaseDao<DeviceAlarmEntity> {
}

