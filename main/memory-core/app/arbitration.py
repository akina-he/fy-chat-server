"""写侧去旧仲裁（方案风险⑥定案）：
mem0 2.1.0 为 ADD-only + linked_memory_ids 链接（旧记忆不删不改）。
本模块在会话全部块抽取完成后，对去重后的 linked 旧记忆统一做**一次**小 LLM 取代判定：
  判定"取代" → m.delete()（history 留痕可审计）；判定"共存" → 不动。
语义判断只在写侧做一次，限定链接范围比对，保持"每会话仅多一次小模型调用"承诺。
"""
import json
import logging
import re
from typing import Dict, List

from openai import OpenAI

from . import config
from .mem0_client import MemoryClient

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """你是记忆系统的"新旧事实仲裁器"。输入：本次会话新提取的事实列表，以及被链接的旧记忆列表。
任务：判断每条旧记忆是否已被新事实**取代**（描述同一对象/属性的更新值，如年龄从6岁变7岁、年级、住址变更）。
判定标准：
- 取代：旧记忆的核心事实已过时，保留会与新事实矛盾（如「儿子6岁」 vs 「儿子7岁」）；
- 共存：新旧描述不同维度的事实（喜好、事件、人物关系不同），或无法确定；
只输出 JSON：{"supersede": ["<旧记忆id>", ...]}，不要输出其他内容。"""

client = OpenAI(base_url=config.LLM_BASE_URL, api_key=config.LLM_API_KEY)


def _llm_json(new_facts: List[str], old_items: List[Dict]) -> dict:
    old_lines = "\n".join(f'- id={it["id"]}：{it["memory"]}' for it in old_items)
    new_lines = "\n".join(f'- {f}' for f in new_facts) or "（本会话无新事实）"
    resp = client.chat.completions.create(
        model=config.LLM_MODEL,
        temperature=0.1,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"【新事实】\n{new_lines}\n\n【旧记忆】\n{old_lines}"},
        ],
    )
    text = resp.choices[0].message.content or "{}"
    match = re.search(r"\{.*\}", text, re.S)
    return json.loads(match.group(0)) if match else {}


def arbitrate(new_facts: List[str], linked_ids: List[str]) -> Dict[str, int]:
    """对去重后的 linked 旧记忆做一次取代判定。返回 {"superseded": n, "failed": n}。
    单条 delete 失败不阻塞整体（新旧暂存不影响读，仅占检索名额——方案风险⑥③）。

    TODO（P2，2026-09-24 对抗测试暴露的 mem0 软关联盲区）：
    mem0 内部相似度不足时不返回 linked_memory_ids，「同属性不同值」的矛盾记忆
    会并存（实测：「考100分/满分200」与「考50分/满分90」未链接，共存于 Qdrant）。
    计划：linked_ids 为空时兜底反查——用新事实向量在同 user 下检索 top-K
    （阈值取读链 0.45 与 mem0 内部阈值之间），命中候选仍交给 _llm_json 判定；
    更进一步可做天级任务全量扫查同 user 属性冲突对（配合 04:00 画像 cron 错峰）。
    """
    linked_ids = [i for i in dict.fromkeys(linked_ids) if i]  # 会话级去重
    if not linked_ids:
        return {"superseded": 0, "failed": 0}
    mc = MemoryClient.instance()
    old_items = []
    for mid in linked_ids:
        try:
            it = mc.get(mid)
            if it and (it.get("memory") or it.get("data")):
                old_items.append({"id": mid, "memory": it.get("memory") or it.get("data")})
        except Exception:
            log.warning("[仲裁] 旧记忆 %s 读取失败，跳过", mid)

    if not old_items:
        return {"superseded": 0, "failed": 0}

    superseded = failed = 0
    try:
        result = _llm_json(new_facts, old_items)
        to_delete = result.get("supersede", [])
        log.info("[仲裁] 链接旧记忆 %s 条，判定取代 %s 条：%s", len(old_items), len(to_delete), to_delete)
    except Exception:
        log.exception("[仲裁] LLM 判定失败，新旧暂存（下轮会话可再触发）")
        return {"superseded": 0, "failed": len(old_items)}

    for mid in to_delete:
        try:
            mc.delete(str(mid))
            superseded += 1
        except Exception:
            log.exception("[仲裁] delete %s 失败", mid)
            failed += 1
    return {"superseded": superseded, "failed": failed}

