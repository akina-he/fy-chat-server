"""记忆衰减（方案 P2-10，2026-09-26 定案，按用户决策简化）：
天级任务（默认 04:30，与 04:00 画像 cron 错峰），对每个注册用户（mem:profile:users）：
  冷却删除：last_hit_at / updated_at / created_at 三者最新值仍早于 DECAY_DAYS 的事实
  → 直接物理删除（不做 archived 标记/不做 LLM 近邻治理——检索效果上等价，
    恢复依据=审计日志留存的原文 + mem0 history 留痕）。
依赖：xiaozhi-server 读链命中后异步回写 last_hit_at（命中记账，mem0ai.py _record_hits）。
删除走 audit() 留痕（与删除权同一审计文件）。
"""
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Dict

from qdrant_client import QdrantClient
from qdrant_client.models import FieldCondition, Filter, MatchValue

from . import config
from .audit import audit
from .mem0_client import MemoryClient

log = logging.getLogger(__name__)

_qc: QdrantClient | None = None


def _qdrant() -> QdrantClient:
    global _qc
    if _qc is None:
        _qc = QdrantClient(url=config.QDRANT_URL)
    return _qc


def _parse_ts(val) -> datetime:
    return MemoryClient.instance().parse_ts(val)


def _iter_user_points(user_id: str):
    """scroll 全页迭代（payload 即可，无需向量）。"""
    qc = _qdrant()
    offset = None
    while True:
        points, offset = qc.scroll(
            collection_name=config.QDRANT_COLLECTION,
            scroll_filter=Filter(must=[FieldCondition(
                key="user_id", match=MatchValue(value=user_id))]),
            limit=256, with_payload=True, with_vectors=False,
            offset=offset,  # 翻页参数名：qdrant-client 1.x 为 offset（scroll_id 是 REST 层旧名）
        )
        yield from points
        if offset is None:
            break


def run_decay_once(r=None) -> Dict[str, int]:
    """冷却删除跑一次（cron 主体；也可 docker exec 手动触发）。返回统计。"""
    users = list(r.smembers(config.KEY_PROFILE_USERS)) if r else []
    stats = {"users": len(users), "deleted": 0, "failed": 0}
    cutoff = datetime.now(timezone.utc) - timedelta(days=config.DECAY_DAYS)
    mc = MemoryClient.instance()
    for user_id in users:
        if not user_id:
            continue
        try:
            for p in _iter_user_points(user_id):
                pl = p.payload or {}
                latest = max(
                    _parse_ts(pl.get("last_hit_at")),
                    _parse_ts(pl.get("updated_at")),
                    _parse_ts(pl.get("created_at")),
                )
                if latest >= cutoff:
                    continue
                try:
                    mc.delete(str(p.id))
                    stats["deleted"] += 1
                    audit("decay_delete", {"user_id": user_id, "memory_id": str(p.id),
                                           "memory": pl.get("data") or pl.get("memory") or "",
                                           "last_active": str(latest)[:19]})
                    log.info("[衰减] %s 冷却删除 %s（最后活跃 %s）",
                             user_id, p.id, str(latest)[:19])
                except Exception:
                    stats["failed"] += 1
                    log.exception("[衰减] 删除 %s 失败", p.id)
            time.sleep(2)  # 用户间间隔，避免触发网关限流
        except Exception:
            log.exception("[衰减] 用户 %s 治理失败，跳过", user_id)
    log.info("[衰减] 本轮完成：%s", stats)
    return stats


def decay_cron_loop():
    """天级衰减 cron（默认每日 04:30，与画像 04:00 错峰）。独立线程，失败不影响消费链。"""
    import redis as redis_lib

    r = redis_lib.from_url(config.REDIS_URL, decode_responses=True)
    while True:
        now = datetime.now()
        nxt = now.replace(hour=config.DECAY_HOUR, minute=config.DECAY_MINUTE,
                          second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        wait = (nxt - now).total_seconds()
        log.info("[衰减 cron] 下次执行：%s（%.0f min 后）", nxt, wait / 60)
        time.sleep(max(wait, 60))
        try:
            run_decay_once(r)
        except Exception:
            log.exception("[衰减 cron] 执行异常")

