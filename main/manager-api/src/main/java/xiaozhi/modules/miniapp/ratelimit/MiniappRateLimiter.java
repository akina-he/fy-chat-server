package xiaozhi.modules.miniapp.ratelimit;

import java.util.Collections;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.stereotype.Component;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

import jakarta.servlet.http.HttpServletRequest;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import xiaozhi.common.exception.RenException;

/**
 * bind/session 签发入口限流（§3.7 收尾项，2026-10-26）
 *
 * 背景：/miniapp/bind 与 /miniapp/session 是全系统仅有的两个匿名接口（MiniappFilter 放行），
 * 公网可直接构造请求；且每笔请求都会触发一次微信 code2session（外部 API 配额）。
 *
 * 设计：
 * - 双维固定窗口：IP 维度在 code2session 之前拦（省微信 API 调用、挡匿名洪水）；
 *   openid 维度在换出用户后拦（兜 NAT 场景——同一企业出口 IP 下多个真实用户，纯 IP 限流会误伤）
 * - 原子性：INCR+EXPIRE 用 Lua 脚本一次提交，避免"计数成功、EXPIRE 失败"留下永不过期的
 *   僵尸计数 key（该 IP/用户会被永久限流）
 * - 失败策略：Redis 不可用时放行（fail-open）并 log.error——限流是防护手段不是鉴权，
 *   不能因限流组件故障拖垮激活主链路；生产由 error 日志聚合告警兜底
 * - 已知边界：固定窗口在窗口交界处最坏放过 2 倍配额，对"匿名入口基本卫生"目标可接受，
 *   不引入滑动窗口的复杂度；阈值经验值跑一段数据后再调
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class MiniappRateLimiter {

    private static final String KEY_PREFIX = "miniapp:rl:";
    /** KEYS[1]=计数 key，ARGV[1]=窗口秒数；返回窗口内累计次数 */
    private static final DefaultRedisScript<Long> INCR_WINDOW_SCRIPT = new DefaultRedisScript<>();

    static {
        INCR_WINDOW_SCRIPT.setScriptText(
                "local n = redis.call('INCR', KEYS[1]) "
                        + "if n == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end "
                        + "return n");
        INCR_WINDOW_SCRIPT.setResultType(Long.class);
    }

    private final StringRedisTemplate stringRedisTemplate;

    @Value("${miniapp.rate-limit.enabled:true}")
    private boolean enabled;
    @Value("${miniapp.rate-limit.ip-limit:30}")
    private int ipLimit;
    @Value("${miniapp.rate-limit.ip-window-seconds:60}")
    private int ipWindowSeconds;
    @Value("${miniapp.rate-limit.openid-limit:10}")
    private int openidLimit;
    @Value("${miniapp.rate-limit.openid-window-seconds:60}")
    private int openidWindowSeconds;

    /** IP 维度检查：必须在 code2session 之前调用 */
    public void checkIp() {
        if (!enabled) {
            return;
        }
        check("ip", clientIp(), ipLimit, ipWindowSeconds);
    }

    /** openid 维度检查：在 code2session 换出 openid_hash 之后调用（哈希值本身即安全 key） */
    public void checkOpenid(String openidHash) {
        if (!enabled) {
            return;
        }
        check("openid", openidHash, openidLimit, openidWindowSeconds);
    }

    private void check(String dimension, String key, int limit, int windowSeconds) {
        if (key == null || key.isEmpty() || "unknown".equals(key)) {
            return;
        }
        String redisKey = KEY_PREFIX + dimension + ":" + key;
        Long count;
        try {
            count = stringRedisTemplate.execute(INCR_WINDOW_SCRIPT,
                    Collections.singletonList(redisKey), String.valueOf(windowSeconds));
        } catch (Exception e) {
            log.error("[miniapp] rate-limiter redis error, fail-open key={}", redisKey, e);
            return;
        }
        if (count != null && count > limit) {
            log.warn("[miniapp] rate-limited dim={} key={} count={} limit={}/{}s",
                    dimension, key, count, limit, windowSeconds);
            throw new RenException("操作过于频繁，请稍后再试");
        }
    }

    /**
     * 取客户端真实 IP。部署链路 ALB → nginx → 应用：nginx 配置了 X-Forwarded-For 时取链路首跳
     * （用户真实来源），退而取 X-Real-IP，最后 remoteAddr。
     * 信任边界：XFF 首跳可被直连客户端伪造——若将来发现绕过（攻击者每请求换 XFF），
     * 应改为信任 nginx 追加的最后一跳或改用 X-Real-IP；当前匿名接口风险可接受。
     */
    private String clientIp() {
        ServletRequestAttributes attrs =
                (ServletRequestAttributes) RequestContextHolder.getRequestAttributes();
        if (attrs == null) {
            return "unknown";
        }
        HttpServletRequest request = attrs.getRequest();
        String xff = request.getHeader("X-Forwarded-For");
        if (xff != null && !xff.isBlank()) {
            // 多级代理逗号分隔，第一个是客户端真实来源
            String ip = xff.split(",")[0].trim();
            if (!ip.isEmpty() && ip.length() <= 45) {
                return ip;
            }
        }
        String realIp = request.getHeader("X-Real-IP");
        if (realIp != null && !realIp.isBlank() && realIp.length() <= 45) {
            return realIp.trim();
        }
        return request.getRemoteAddr();
    }
}

