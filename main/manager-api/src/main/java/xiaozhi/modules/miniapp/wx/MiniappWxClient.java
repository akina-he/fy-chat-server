package xiaozhi.modules.miniapp.wx;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Map;

import org.apache.commons.lang3.StringUtils;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestTemplate;

import xiaozhi.common.exception.RenException;

/**
 * 微信 code2session 对接 + openid 哈希
 *
 * 口径（§3.7-a 定稿）：
 * - openid 明文只在内存中短暂出现，落库前即哈希：openid_hash = sha256(openid + salt)
 * - session_key 不落库、不下发（本方案无服务端解密需求）
 */
@Component
public class MiniappWxClient {

    private static final String JSCODE2SESSION_URL =
            "https://api.weixin.qq.com/sns/jscode2session?appid=%s&secret=%s&js_code=%s&grant_type=authorization_code";

    private final RestTemplate restTemplate;

    @Value("${miniapp.wx.appid:}")
    private String appid;

    @Value("${miniapp.wx.secret:}")
    private String secret;

    @Value("${miniapp.openid-salt:}")
    private String salt;

    /**
     * dev 联调开关（默认 false）：开启后 code 以 "mock:" 开头时跳过微信，
     * 用 "mockopenid:" + code 派生确定性 openid_hash。生产严禁开启。
     */
    @Value("${miniapp.mock-openid:false}")
    private boolean mockOpenid;

    public MiniappWxClient(RestTemplate restTemplate) {
        this.restTemplate = restTemplate;
    }

    /**
     * wx.login code → openid_hash（微信 code 一次性，失败由微信侧报错）
     */
    @SuppressWarnings("unchecked")
    public String getOpenidHash(String code) {
        // dev 联调通道：显式开关 + "mock:" 前缀双条件才生效
        if (mockOpenid && code != null && code.startsWith("mock:")) {
            return sha256Hex("mockopenid:" + code.substring(5) + salt);
        }
        if (StringUtils.isBlank(appid) || StringUtils.isBlank(secret)) {
            throw new RenException("小程序微信配置缺失（miniapp.wx.appid/secret）");
        }
        Map<String, Object> resp;
        try {
            resp = restTemplate.getForObject(
                    String.format(JSCODE2SESSION_URL, appid, secret, code), Map.class);
        } catch (Exception e) {
            throw new RenException("微信登录失败：服务不可用", e);
        }
        if (resp == null) {
            throw new RenException("微信登录失败：微信侧无响应");
        }
        Object errcode = resp.get("errcode");
        if (errcode != null && errcode instanceof Number n && n.intValue() != 0) {
            throw new RenException("微信登录失败(" + n.intValue() + ")：" + resp.get("errmsg"));
        }
        String openid = (String) resp.get("openid");
        if (StringUtils.isBlank(openid)) {
            throw new RenException("微信登录失败：未获取到 openid");
        }
        return sha256Hex(openid + salt);
    }

    /**
     * sha256 hex（64 位小写），openid_hash 口径
     */
    static String sha256Hex(String input) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] hash = digest.digest(input.getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder(64);
            for (byte b : hash) {
                sb.append(Character.forDigit((b >> 4) & 0xF, 16));
                sb.append(Character.forDigit(b & 0xF, 16));
            }
            return sb.toString();
        } catch (Exception e) {
            throw new RenException("openid 哈希失败", e);
        }
    }
}

