# 数字人测试页容器（云端部署版）
# 说明：
#   - ECS 无麦克风，唤醒词检测(sherpa-onnx/sounddevice)按设计优雅降级：
#     start.py 捕获启动失败后页面仍正常使用（两者均为函数内惰性导入）
#   - 模块级必需依赖仅 numpy（wakeword_runtime.core 在 import 时引用），
#     故镜像只装 numpy，不装 sherpa-onnx/sounddevice（省 500MB+ 且云端用不上）
#   - 页面录音/播放/Live2D 渲染全部在浏览器端完成，服务端只做静态托管 + 事件桥
FROM python:3.11-slim

WORKDIR /app

RUN pip install --no-cache-dir numpy

COPY . /app

# start.py 内 TestRuntimeHttpServer 绑定 0.0.0.0:8006（静态页 /index.html + /wakeword-ws + /health）
EXPOSE 8006

CMD ["python", "start.py"]

