package xiaozhi.modules.miniapp.context;

import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

import xiaozhi.common.exception.RenException;
import xiaozhi.modules.miniapp.filter.MiniappFilter;

/**
 * 小程序会话身份工具类（C 端接口取 openid_hash 用，与 SecurityUser 完全隔离）
 */
public final class MiniappContext {

    private MiniappContext() {
    }

    /**
     * 取当前请求的 C 端身份锚点（openid_hash）
     */
    public static String openidHash() {
        ServletRequestAttributes attrs = (ServletRequestAttributes) RequestContextHolder.getRequestAttributes();
        if (attrs == null) {
            throw new RenException("会话上下文缺失");
        }
        String openidHash = (String) attrs.getRequest().getAttribute(MiniappFilter.ATTR_OPENID_HASH);
        if (openidHash == null || openidHash.isEmpty()) {
            throw new RenException("会话无效，请重新登录");
        }
        return openidHash;
    }
}

