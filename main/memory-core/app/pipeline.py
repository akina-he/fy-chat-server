"""写链 pipeline（方案第四节定版规格）：
阈值过滤 → 分块 → 串行逐块 mem0.add（块级幂等）→ 会话级仲裁 → 完成标记
ACK 粒度 = 整个 session（consumer 层负责）；本模块任何异常向上抛 → 消息留在 pending 待认领重消费。
"""
import logging
from typing import Dict, List

from . import config
from .arbitration import arbitrate
from .chunker import chunk_messages
from .mem0_client import MemoryClient
from .rules import clean_messages

log = logging.getLogger(__name__)


def map_user_id(payload: Dict) -> str:
    """memory_scope 映射（方案模块4）：device→device_id / agent→agent_id；
    agent 范围需 producer 提供 owner_user_id（绑定归属校验），缺失则降级 device 并告警。
    """
    scope = (payload.get("memory_scope") or "device").lower()
    device_id = payload.get("device_id") or ""
    agent_id = payload.get("agent_id") or ""
    if scope == "agent" and agent_id:
        if payload.get("owner_user_id"):
            return agent_id
        log.warning("[scope] agent 范围缺 owner_user_id 校验，降级 device 维度：%s", device_id)
    return device_id


def _chunk_fp() -> str:
    """分块配置指纹：哨兵成员带指纹后，分块参数变更 → 旧标记自动失效、整体重跑
    （mem0 hash/相似度去重兼底，重跑不产生重复事实，只多几次 LLM 调用）。"""
    return f"c{config.CHUNK_ROUNDS}-{config.CHUNK_MAX_CHARS}"


def process_session(r, payload: Dict) -> Dict:
    """处理一个会话入队消息。返回统计；异常向上抛（consumer 决定重试/告警）。"""
    session_id = payload.get("session_id")
    device_id = payload.get("device_id", "")
    agent_id = payload.get("agent_id", "")
    messages = payload.get("messages") or []
    user_id = map_user_id(payload)
    done_key = config.KEY_DONE.format(session_id=session_id)
    fp = _chunk_fp()
    sentinel = f"{fp}:completed"

    # 重放保护：整个 session 已完成（sentinel）则直接跳过（防 producer 重复入队）
    if r.sismember(done_key, sentinel):
        log.info("[跳过] session %s 已完成（幂等 sentinel）", session_id)
        return {"skipped": True}

    # ① 阈值过滤（纯规则）
    cleaned, _ = clean_messages(messages)
    if not cleaned:
        log.info("[跳过] session %s 过滤后无可记忆内容", session_id)
        r.sadd(done_key, sentinel)
        r.expire(done_key, config.TTL_DONE)
        return {"skipped": True, "filtered": True}

    # ② 分块 + 串行逐块抽取（块间串行：Mem0 相似度去重按入库顺序比对，并行破坏去重）
    chunks = chunk_messages(cleaned)
    total = len(chunks)
    mc = MemoryClient.instance()
    new_facts: List[str] = []
    linked_ids: List[str] = []
    done_chunks = {m.split(":")[-1] for m in r.smembers(done_key)
                   if m.startswith(fp + ":") and m.split(":")[-1].isdigit()}

    for idx, chunk in enumerate(chunks):
        if str(idx) in done_chunks:
            log.info("[幂等] session %s chunk %s 已完成，跳过", session_id, idx)
            continue
        result = mc.add(
            chunk,
            user_id=user_id,
            metadata={"agent_id": agent_id, "device_id": device_id,
                      "session_id": session_id, "chunk_index": idx, "chunk_total": total},
        )
        rows = MemoryClient.unwrap(result)
        for row in rows:
            if row.get("memory"):
                new_facts.append(row["memory"])
            for lid in row.get("linked_memory_ids") or []:
                linked_ids.append(str(lid))
        r.sadd(done_key, f"{fp}:{idx}")  # 块级幂等：带分块配置指纹，配置变更旧标记自动失效
        r.expire(done_key, config.TTL_DONE)
        log.info("[抽取] session %s chunk %s/%s 完成，新增 %s 条事实",
                 session_id, idx + 1, total, len(rows))

    # ③ 会话级仲裁（全部块完成后一次收口，方案风险⑥）
    arb = arbitrate(new_facts, linked_ids)

    # ④ 完成标记（防重复入队重放；TTL 48h 兜底过期——比"清理"多一层防重放）
    r.sadd(done_key, sentinel)
    r.expire(done_key, config.TTL_DONE)

    # ⑤ 画像候选注册 + 例外触发①（有记忆但画像缺失 → 立即刷新，不等天级）
    from .profile import ensure_profile_exists
    r.sadd(config.KEY_PROFILE_USERS, user_id)
    try:
        ensure_profile_exists(r, user_id)
    except Exception:
        log.exception("[画像] 例外刷新失败（不影响记忆链路）：%s", user_id)

    stats = {"session_id": session_id, "user_id": user_id, "chunks": total,
             "new_facts": len(new_facts), **arb}
    log.info("[会话完成] %s", stats)
    return stats

