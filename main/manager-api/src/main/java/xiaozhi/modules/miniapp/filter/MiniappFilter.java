package xiaozhi.modules.miniapp.filter;

import java.util.Set;

import org.apache.shiro.web.filter.AccessControlFilter;
import org.apache.shiro.web.util.WebUtils;

import jakarta.servlet.ServletRequest;
import jakarta.servlet.ServletResponse;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import xiaozhi.common.redis.RedisUtils;

/**
 * 小程序 C 端会话过滤器（挂 /miniapp/**，与 oauth2/server 三套鉴权互不渗透）
 *
 * 鉴权逻辑：
 * 1. 签发入口（/miniapp/bind、/miniapp/session）匿名放行——各自有 code 微信一次性 +
 *    mac 预置白名单 + 首绑唯一约束 + Redis 限流防护
 * 2. 其余接口要求 X-Mini-Token header，查 Redis 会话（不透明 token，非 JWT，
 *    注销/风控删 key 即刻失效），命中则将 openid_hash 注入 request attribute
 * 3. 授权不在本过滤器做（无角色概念），service 层按使用关系（app_user_device）判权
 */
public class MiniappFilter extends AccessControlFilter {

    public static final String ATTR_OPENID_HASH = "miniapp.openid_hash";
    public static final String SESSION_KEY_PREFIX = "miniapp:session:";

    /** 签发入口匿名放行 */
    private static final Set<String> PUBLIC_PATHS = Set.of("/miniapp/bind", "/miniapp/session");

    private final RedisUtils redisUtils;

    public MiniappFilter(RedisUtils redisUtils) {
        this.redisUtils = redisUtils;
    }

    @Override
    protected boolean isAccessAllowed(ServletRequest request, ServletResponse response, Object mappedValue) {
        HttpServletRequest httpRequest = WebUtils.toHttp(request);
        String uri = httpRequest.getRequestURI();

        // 签发入口匿名放行
        for (String publicPath : PUBLIC_PATHS) {
            if (uri.endsWith(publicPath)) {
                return true;
            }
        }

        // 其余接口要求轻会话
        String token = httpRequest.getHeader("X-Mini-Token");
        if (token == null || token.isEmpty() || token.length() > 64) {
            return false;
        }
        Object openidHash = redisUtils.get(SESSION_KEY_PREFIX + token);
        if (openidHash == null) {
            return false;
        }
        // 身份注入：不走 Shiro Subject（与 oauth2 体系零耦合）
        request.setAttribute(ATTR_OPENID_HASH, openidHash);
        return true;
    }

    @Override
    protected boolean onAccessDenied(ServletRequest request, ServletResponse response) throws Exception {
        HttpServletResponse httpResponse = WebUtils.toHttp(response);
        httpResponse.setStatus(HttpServletResponse.SC_UNAUTHORIZED);
        httpResponse.setContentType("application/json;charset=UTF-8");
        httpResponse.getWriter().write("{\"msg\":\"unauthorized，请先激活或重新登录\"}");
        return false;
    }
}

