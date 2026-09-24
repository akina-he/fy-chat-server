# fy-memory-core（方案第四节：独立记忆服务，Mem0 以 Python 库集成）
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
# 运维脚本（scripts/reconcile.py 补录对账，cron 经 docker compose exec 调用）
COPY scripts ./scripts

# SQLite history 持久化目录（卷挂载 /data，方案 §7.4）
RUN mkdir -p /data
VOLUME ["/data"]

EXPOSE 8090
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8090"]

