"""Redis Stream consumer（方案第四节写路径）：
- consumer group 多实例分摊；XREADGROUP 新消息 + XAUTOCLAIM 认领 5min 僵死 pending（崩溃恢复）
- ACK 粒度 = 整个 session：pipeline 全部成功才 XACK；失败留在 pending，靠认领重消费 + 块级幂等续跑
- 入队侧由 xiaozhi-server 负责（XADD + mem:dedup 幂等键，fire-and-forget）
"""
import json
import logging
import os
import socket
import time

import redis as redis_lib
from redis.exceptions import ResponseError

from . import config
from .pipeline import process_session

log = logging.getLogger(__name__)


def ensure_group(r):
    try:
        r.xgroup_create(config.STREAM_KEY, config.CONSUMER_GROUP, id="0", mkstream=True)
    except ResponseError as e:
        if "BUSYGROUP" not in str(e):
            raise


def _handle(r, entry_id: str, fields):
    try:
        payload = json.loads(fields.get("payload") or "{}")
    except json.JSONDecodeError:
        log.error("[消息损坏] %s payload 非 JSON，XACK 丢弃：%s", entry_id, fields)
        r.xack(config.STREAM_KEY, config.CONSUMER_GROUP, entry_id)
        return
    if not payload.get("session_id") or not payload.get("messages"):
        log.error("[消息不合法] %s 缺 session_id/messages，XACK 丢弃", entry_id)
        r.xack(config.STREAM_KEY, config.CONSUMER_GROUP, entry_id)
        return
    try:
        process_session(r, payload)
        r.xack(config.STREAM_KEY, config.CONSUMER_GROUP, entry_id)
        log.info("[XACK] %s（session=%s）", entry_id, payload["session_id"])
    except Exception:
        # 不 ACK：消息留在 pending，5min 后被 XAUTOCLAIM 认领重消费，靠块级幂等续跑
        log.exception("[消费失败] %s（session=%s）留 pending 待认领重试", entry_id, payload.get("session_id"))


def _claim_pending(r, consumer: str):
    """认领僵死 pending（其他实例崩溃遗留）。兼容不同 redis-py 版本的返回结构。"""
    try:
        result = r.xautoclaim(config.STREAM_KEY, config.CONSUMER_GROUP, consumer,
                              min_idle_time=config.PENDING_CLAIM_MIN_IDLE_MS,
                              start_id="0-0", count=5)
        if isinstance(result, (list, tuple)):
            entries = result[1] if len(result) > 1 and isinstance(result[1], list) else (
                result[0] if result and isinstance(result[0], list) else [])
            return [e for e in entries if isinstance(e, (list, tuple)) and len(e) == 2]
    except ResponseError:
        pass
    return []


def run_consumer():
    r = redis_lib.from_url(config.REDIS_URL, decode_responses=True)
    ensure_group(r)
    consumer = f"{socket.gethostname()}:{os.getpid()}"
    log.info("[consumer 启动] group=%s consumer=%s stream=%s",
             config.CONSUMER_GROUP, consumer, config.STREAM_KEY)
    while True:
        try:
            entries = _claim_pending(r, consumer)
            if not entries:
                resp = r.xreadgroup(config.CONSUMER_GROUP, consumer,
                                    {config.STREAM_KEY: ">"}, count=5, block=5000)
                entries = resp[0][1] if resp else []
            for entry_id, fields in entries:
                _handle(r, entry_id, fields)
        except ResponseError as e:
            # 自愈：stream 键被 Redis 逐出后由 XADD 重建时，consumer group 会随之丢失
            # （NOGROUP）。运行中检测到即重建（id=0，积压的历史消息仍会被 '>' 投递）。
            if "NOGROUP" in str(e):
                log.warning("[NOGROUP] 消费组/stream 丢失，重建消费组（id=0 补读积压）")
                try:
                    ensure_group(r)
                except Exception:
                    log.exception("[NOGROUP] 重建失败，5s 后重试")
                time.sleep(5)
            else:
                log.exception("[consumer 循环异常] 5s 后重试")
                time.sleep(5)
        except Exception:
            log.exception("[consumer 循环异常] 5s 后重试")
            time.sleep(5)

