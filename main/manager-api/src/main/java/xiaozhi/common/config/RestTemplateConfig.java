package xiaozhi.common.config;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.web.client.RestTemplate;
import java.time.Duration;
import java.util.List;

/**
 * RestTemplate配置
 */
@Configuration
public class RestTemplateConfig {

    @Bean
    public RestTemplate restTemplate() {
        JdkClientHttpRequestFactory factory = new JdkClientHttpRequestFactory();
        factory.setReadTimeout(Duration.ofSeconds(30));
        RestTemplate restTemplate = new RestTemplate(factory);

        // 微信接口怪癖：jscode2session 返回 JSON 但 Content-Type 为 text/plain，
        // 默认 Jackson 转换器只认 application/json，会抛 UnknownContentTypeException。
        // 给 Jackson 转换器扩展 text/plain 支持（保留原 JSON 支持）。
        for (var converter : restTemplate.getMessageConverters()) {
            if (converter instanceof MappingJackson2HttpMessageConverter jackson) {
                jackson.setSupportedMediaTypes(List.of(
                        MediaType.APPLICATION_JSON,
                        MediaType.TEXT_PLAIN));
            }
        }

        return restTemplate;
    }
}