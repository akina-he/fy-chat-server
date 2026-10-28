package xiaozhi.modules.miniapp.dao;

import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

import xiaozhi.common.dao.BaseDao;
import xiaozhi.modules.miniapp.entity.AppUserEntity;

@Mapper
public interface AppUserDao extends BaseDao<AppUserEntity> {

    @Select("SELECT * FROM app_user WHERE openid_hash = #{openidHash} LIMIT 1")
    AppUserEntity selectByOpenidHash(@Param("openidHash") String openidHash);
}

