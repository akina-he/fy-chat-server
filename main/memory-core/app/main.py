"""fy-memory-core 入口（方案第四节）：
职责 = 队列消费 → 阈值过滤 → 分块抽取 → 写侧仲裁 → 画像层；HTTP API 面供智控台/运营（§7.4）。
启动序：Qdrant 引导 → consumer group 确保 → 后台线程（consumer + 画像 cron）→ uvicorn。
"""
import logging
import threading

import uvicorn

from . import config
from .api import app
from .consumer import run_consumer
from .decay import decay_cron_loop
from .profile import profile_cron_loop
from .qdrant_init import ensure_collection

logging.basicConfig(level=config.LOG_LEVEL,
                    format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
log = logging.getLogger(__name__)


@app.on_event("startup")
def startup():
    try:
        created = ensure_collection()
        log.info("[启动] Qdrant 引导完成（新建 collection=%s）", created)
    except Exception:
        log.exception("[启动] Qdrant 引导失败（worker 首次 add 时 mem0 会重试建库）")
    threading.Thread(target=run_consumer, name="stream-consumer", daemon=True).start()
    threading.Thread(target=profile_cron_loop, name="profile-cron", daemon=True).start()
    if config.DECAY_ENABLED:
        threading.Thread(target=decay_cron_loop, name="decay-cron", daemon=True).start()
    log.info("[启动] fy-memory-core 就绪（port=%s，衰减任务=%s）",
             config.SERVICE_PORT, "on" if config.DECAY_ENABLED else "off")


def main():
    uvicorn.run("app.main:app", host="0.0.0.0", port=config.SERVICE_PORT, log_level=config.LOG_LEVEL.lower())


if __name__ == "__main__":
    main()

