"""记忆提炼准确度评估（离线工具）：原始会话 vs 已落库事实 → LLM 逐条判定

目的（方案 §6.5 红线）：识别"事实仅来自 Agent 回复、用户并未确认"的过度提炼，
避免把 AI 的猜测/建议当成用户的长期画像。

流程：
  1) MySQL 取指定 session 的完整消息流（chat_type: 1-用户 / 2-智能体）；
  2) Qdrant 按 user_id=mac_address 滚出该设备的全部记忆点；
  3) 调 LLM（OpenAI 兼容，复用 MEM0_LLM_* 配置）逐条判定：
       confirmed     — 用户亲口陈述，直接支持
       unconfirmed   — 仅 Agent 提及，用户未确认（建议删除或降权）
       unsupported   — 对话中找不到依据（建议删除）
  4) 输出逐条报告 + 汇总建议。

用法（ECS）：
  docker compose exec -T memory-core python scripts/evaluate_extraction.py \
      --session-id 8392622b-e56e-4453-8dab-45e3053548a2
  # 不传 --session-id 则自动取最近 24h 消息最多的一个 session
"""
import argparse
import json
import sys

import pymysql
import requests

sys.path.insert(0, "/app")

from app import config  # noqa: E402

QDRANT_SCROLL = "{base}/collections/{col}/points/scroll"


def _pick_latest_session(conn, hours):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT session_id, COUNT(*) AS n
            FROM ai_agent_chat_history
            WHERE created_at >= NOW() - INTERVAL %s HOUR
              AND session_id IS NOT NULL AND session_id != ''
            GROUP BY session_id ORDER BY n DESC LIMIT 1
            """,
            (hours,),
        )
        row = cur.fetchone()
    return (row[0], row[1]) if row else (None, 0)


def _load_messages(conn, session_id):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT chat_type, content FROM ai_agent_chat_history
            WHERE session_id = %s ORDER BY id ASC
            """,
            (session_id,),
        )
        rows = cur.fetchall()
    role_map = {1: "用户", 2: "Agent"}
    msgs, device = [], ""
    for idx, (chat_type, content) in enumerate(rows, 1):
        role = role_map.get(chat_type)
        if role is None or not content or not str(content).strip():
            continue
        msgs.append(f"[{idx:02d}] {role}: {str(content).strip()}")
    return msgs


def _load_device_and_memories(session_id):
    r = requests.post(
        QDRANT_SCROLL.format(base=config.QDRANT_URL, col=config.QDRANT_COLLECTION),
        json={
            "limit": 100,
            "with_payload": True,
            "filter": {"must": [{"key": "session_id", "match": {"value": session_id}}]},
        },
        timeout=5,
    ).json()
    points = r.get("result", {}).get("points", [])
    memories, user_id = [], ""
    for p in points:
        pl = p.get("payload", {})
        mem = pl.get("memory") or pl.get("data") or ""
        if mem:
            memories.append(mem)
        user_id = pl.get("user_id") or user_id

    # 有些点不带 session_id（按 user_id 兜底捞，用创建时间对齐本次会话）
    if not memories:
        # 从 MySQL 反查 device，再按 user_id 过滤
        return memories, user_id
    return memories, user_id


def _memories_by_user(user_id):
    r = requests.post(
        QDRANT_SCROLL.format(base=config.QDRANT_URL, col=config.QDRANT_COLLECTION),
        json={
            "limit": 200,
            "with_payload": True,
            "filter": {"must": [{"key": "user_id", "match": {"value": user_id}}]},
        },
        timeout=5,
    ).json()
    out = []
    for p in r.get("result", {}).get("points", []):
        pl = p.get("payload", {})
        mem = pl.get("memory") or pl.get("data") or ""
        if mem:
            out.append({"id": p["id"], "memory": mem, "created": str(pl.get("created_at", ""))})
    return out


PROMPT = """你是一名严格的质量评估员。下面是一段用户与 AI Agent 的原始对话记录，以及记忆系统从这段对话中提炼出的"事实"列表。

对话记录（[序号] 角色: 内容）：
{transcript}

提炼出的事实（供逐条评估）：
{facts}

请逐条判断每个事实的依据类型：
- confirmed：用户在对话中亲口陈述过该信息（给出支持它的用户消息序号及原文摘录）
- unconfirmed：该信息只出现在 Agent 的回复/建议/想象中，用户从未确认（例如 Agent 说"带您儿子去博物馆"但用户没接话确认"儿子"的存在）
- unsupported：对话中完全找不到依据

只输出 JSON 数组，不要其他文字，格式：
[{{"fact": "事实原文", "verdict": "confirmed|unconfirmed|unsupported", "evidence": "支持/否定的依据：用户消息序号+原文摘录（unconfirmed 时引用 Agent 原文）", "risk": "一句话说明若存入长期记忆的风险", "action": "keep|delete"}}]"""


def _llm_evaluate(transcript, memories, model):
    facts = "\n".join(f"{i}. {m['memory']}" for i, m in enumerate(memories, 1))
    resp = requests.post(
        f"{config.LLM_BASE_URL}/chat/completions",
        headers={"Authorization": f"Bearer {config.LLM_API_KEY}"},
        json={
            "model": model,
            "messages": [{"role": "user", "content": PROMPT.format(transcript=transcript, facts=facts)}],
            "temperature": 0,
        },
        timeout=120,
    )
    resp.raise_for_status()
    text = resp.json()["choices"][0]["message"]["content"].strip()
    # 剥掉可能的 markdown 代码围栏
    if text.startswith("```"):
        text = text.split("```")[1]
        if text.startswith("json"):
            text = text[4:]
    return json.loads(text.strip())


def main():
    parser = argparse.ArgumentParser(description="记忆提炼准确度评估")
    parser.add_argument("--session-id", default="", help="要评估的 session_id（缺省自动取最近24h消息最多的）")
    parser.add_argument("--model", default="", help="评估用 LLM（缺省 qwen-plus，比抽取用的 qwen-flash 更稳）")
    parser.add_argument("--hours", type=int, default=24, help="自动选 session 的回看窗口")
    args = parser.parse_args()

    conn = pymysql.connect(
        host=config.MYSQL_HOST, port=config.MYSQL_PORT, user=config.MYSQL_USER,
        password=config.MYSQL_PASSWORD, database=config.MYSQL_DB,
        charset="utf8mb4", connect_timeout=5,
    )

    sid = args.session_id
    if not sid:
        sid, n = _pick_latest_session(conn, args.hours)
        print(f"[评估] 未指定 session，自动选择最近 {args.hours}h 消息最多的：{sid}（{n} 行）")
    if not sid:
        print("[评估] 窗口内没有会话")
        return

    msgs = _load_messages(conn, sid)
    # device_id 从明细反查（与 reconcile 同口径）
    with conn.cursor() as cur:
        cur.execute(
            "SELECT mac_address FROM ai_agent_chat_history WHERE session_id=%s AND mac_address!='' LIMIT 1",
            (sid,),
        )
        row = cur.fetchone()
        device = row[0] if row else ""
    conn.close()
    print(f"[评估] session={sid}  device={device}  原始消息 {len(msgs)} 条")
    memories = []
    if device:
        memories = _memories_by_user(device)
    print(f"[评估] Qdrant 中该设备的记忆 {len(memories)} 条：")
    for m in memories:
        print(f"  - {m['memory'][:80]}  (created {m['created'][:19]})")

    model = args.model or "qwen-plus"
    print(f"\n[评估] 调用 {model} 逐条判定中 ...")
    verdicts = _llm_evaluate("\n".join(msgs), memories, model)

    print("\n========== 逐条判定 ==========")
    keep = delete = 0
    for v in verdicts:
        verdict = v.get("verdict", "?")
        action = v.get("action", "?")
        print(f"\n事实：{v.get('fact', '')}")
        print(f"  判定：{verdict}  →  建议：{action}")
        print(f"  依据：{v.get('evidence', '')}")
        print(f"  风险：{v.get('risk', '')}")
        if action == "keep":
            keep += 1
        else:
            delete += 1

    print("\n========== 汇总 ==========")
    print(f"共 {len(verdicts)} 条事实：建议保留 {keep}，建议删除 {delete}")
    bad = [v for v in verdicts if v.get("verdict") != "confirmed"]
    if bad:
        print(f"\n⚠️ {len(bad)} 条非用户确认事实（过度提炼嫌疑），建议从 Qdrant 删除对应点 id：")
        for v in bad:
            hit = next((m["id"] for m in memories if m["memory"] == v.get("fact")), None)
            print(f"  - {v.get('fact', '')[:60]}  → qdrant_id={hit}")


if __name__ == "__main__":
    main()

