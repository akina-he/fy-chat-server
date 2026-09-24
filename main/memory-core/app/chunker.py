"""分块抽取（方案风险⑧定案规格）：
- 按"轮"（user+assistant 为一轮）累计，满 CHUNK_ROUNDS 成块
- 受字符上限约束：块累计 > CHUNK_MAX_CHARS 提前成块；两条件取先到
- 会话结束残留不足一块也独立成块
按轮切而非按消息：事实语境跨 user/assistant 两轮，按消息切丢指代。
"""
import logging
from typing import List

from . import config

log = logging.getLogger(__name__)


def split_rounds(messages: List[dict]) -> List[List[dict]]:
    """把平铺消息按轮分组：一轮 = 一条 user + 其后的 assistant 回应（可能多条/缺失）。"""
    rounds, current = [], []
    for m in messages:
        if m.get("role") == "user" and current:
            rounds.append(current)  # 新 user 开启新轮，先收口上一轮
            current = []
        current.append(m)
    if current:
        rounds.append(current)  # 残留尾轮
    return rounds


def chunk_messages(messages: List[dict]) -> List[List[dict]]:
    rounds = split_rounds(messages)
    chunks, buf, buf_chars, buf_rounds = [], [], 0, 0
    for rnd in rounds:
        rnd_chars = sum(len(m.get("content", "")) for m in rnd)
        # 两条件取先到：轮数满 或 字符超限（保证至少并入一轮，避免空块死循环）
        if buf and (buf_rounds >= config.CHUNK_ROUNDS or buf_chars + rnd_chars > config.CHUNK_MAX_CHARS):
            chunks.append(buf)
            buf, buf_chars, buf_rounds = [], 0, 0
        buf.extend(rnd)
        buf_chars += rnd_chars
        buf_rounds += 1
    if buf:
        chunks.append(buf)
    log.info("[分块] %s 条消息 / %s 轮 → %s 块（rounds=%s chars=%s）",
             len(messages), len(rounds), len(chunks), config.CHUNK_ROUNDS, config.CHUNK_MAX_CHARS)
    return chunks

