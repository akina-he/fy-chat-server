"""画像层（方案建议1 + 6.7 决策①②定案）：
- 存储：Redis `mem:profile:{user_id}`（JSON，带 updated_at）
- 触发：天级 cron（默认 04:00，仅刷新"有新记忆"设备）；例外：画像缺失且有记忆 / 删除权操作后
- 生成：mem0.get_all 全量条目 + 上一版画像 → 一次小模型全量重写 JSON（≤PROFILE_BUDGET tok）
- 失败兜底：保留上一版继续注入 + 告警日志（方案 6.3）
"""
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Dict

from openai import OpenAI

from . import config
from .mem0_client import MemoryClient

log = logging.getLogger(__name__)

client = OpenAI(base_url=config.LLM_BASE_URL, api_key=config.LLM_API_KEY)

PROFILE_PROMPT = """你是儿童 AI 陪玩的用户画像生成器。输入：助手对该设备用户的全部长期记忆条目 + 上一版画像。
任务：全量重写一份画像 JSON（不是增量 patch），只保留稳定、对陪玩交互有用的信息。字段结构：
{{
  "nickname": "孩子称呼",
  "age_group": "年龄段，如 5-6 岁（不存精确生日）",
  "likes": ["喜欢的动画/角色/玩具/游戏类型"],
  "fears": ["害怕的东西（讲故事主动避险）"],
  "family": ["关系人物及称呼，如 妹妹糖糖、小狗豆花"],
  "interaction": ["爱玩的形式（猜谜/讲故事/角色扮演/唱歌）、互动时段"],
  "avoid": ["孩子不想被提的事"],
  "others": ["其他稳定事实"]
}}
要求：
1. 全部简体中文；无依据的字段填空数组/空字符串；
2. 总长度不超过 {budget} token（约 {budget_chars} 字），超长时优先保留：孩子基本信息 > 喜好/害怕 > 关系人物 > 互动习惯 > 回避项；
3. 只输出 JSON，不要其他内容。"""


def _llm_json(prompt: str) -> dict:
    resp = client.chat.completions.create(
        model=config.LLM_MODEL,
        temperature=0.1,
        messages=[{"role": "user", "content": prompt}],
    )
    text = resp.choices[0].message.content or "{}"
    match = re.search(r"\{.*\}", text, re.S)
    return json.loads(match.group(0)) if match else {}


def refresh_profile(r, user_id: str) -> Dict:
    """全量重刷一个用户的画像。返回 {"refreshed": bool, "memories": n}。"""
    mc = MemoryClient.instance()
    rows = MemoryClient.unwrap(mc.get_all(user_id))
    if not rows:
        r.delete(config.KEY_PROFILE.format(user_id=user_id))
        log.info("[画像] %s 无记忆，清空画像", user_id)
        return {"refreshed": False, "memories": 0}

    # 取最近 N 条（画像只承载稳定事实，防止被海量一次性事件稀释）
    rows = sorted(rows, key=lambda x: mc.parse_ts(x.get("created_at")), reverse=True)
    rows = rows[: config.PROFILE_MAX_MEMORIES]
    facts = "\n".join(f"- {row.get('memory', '')}" for row in rows if row.get("memory"))
    prev = r.get(config.KEY_PROFILE.format(user_id=user_id))
    prev_text = prev if prev else "（无上一版画像）"

    budget_chars = config.PROFILE_BUDGET_TOK * 2  # 汉字≈1.5 tok，留余量
    prompt = PROFILE_PROMPT.format(budget=config.PROFILE_BUDGET_TOK, budget_chars=budget_chars)
    profile = _llm_json(f"【上一版画像】\n{prev_text}\n\n【全部记忆条目】\n{facts}\n\n{prompt}")
    profile["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")  # 带本地时区偏移，与 mem0 aware 时间戳可比
    profile["source_memory_count"] = len(rows)
    r.set(config.KEY_PROFILE.format(user_id=user_id), json.dumps(profile, ensure_ascii=False))
    log.info("[画像] %s 刷新完成，来源记忆 %s 条", user_id, len(rows))
    return {"refreshed": True, "memories": len(rows)}


def ensure_profile_exists(r, user_id: str):
    """例外触发①：设备有记忆但画像缺失 → 立即刷新（不等天级）。"""
    if r.exists(config.KEY_PROFILE.format(user_id=user_id)):
        return
    rows = MemoryClient.unwrap(MemoryClient.instance().get_all(user_id))
    if rows:
        log.info("[画像] 例外触发①：%s 有 %s 条记忆但画像缺失，立即刷新", user_id, len(rows))
        refresh_profile(r, user_id)


def refresh_stale_profiles(r) -> int:
    """天级 cron 主体：遍历注册表，仅刷新"画像缺失 或 有新记忆"的设备。"""
    refreshed = 0
    users = [u for u in r.smembers(config.KEY_PROFILE_USERS) if u]
    for user_id in users:
        try:
            key = config.KEY_PROFILE.format(user_id=user_id)
            prev = r.get(key)
            updated_at = ""
            if prev:
                try:
                    updated_at = json.loads(prev).get("updated_at", "")
                except json.JSONDecodeError:
                    pass
            rows = MemoryClient.unwrap(MemoryClient.instance().get_all(user_id))
            if not rows:
                continue
            latest = max((mc_parse_ts(row.get("created_at")) for row in rows), default=None)
            if prev and latest and updated_at and _ts(updated_at) >= latest:
                continue  # 无新记忆，跳过（多数天零调用）
            refresh_profile(r, user_id)
            refreshed += 1
            time.sleep(2)  # 低频批处理，间隔避免触发网关限流
        except Exception:
            log.exception("[画像] %s 天级刷新失败，保留上一版（6.3 降级矩阵）", user_id)
    log.info("[画像] 天级刷新完成：%s/%s 个用户刷新", refreshed, len(users))
    return refreshed


def profile_cron_loop():
    """天级 cron 循环（默认每日 PROFILE_CRON_HOUR 点执行）。独立线程，失败不影响消费链。"""
    import redis as redis_lib
    r = redis_lib.from_url(config.REDIS_URL, decode_responses=True)
    while True:
        now = datetime.now()
        nxt = now.replace(hour=config.PROFILE_CRON_HOUR, minute=0, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        wait = (nxt - now).total_seconds()
        log.info("[画像 cron] 下次刷新：%s（%.0f min 后）", nxt, wait / 60)
        time.sleep(max(wait, 60))
        try:
            refresh_stale_profiles(r)
        except Exception:
            log.exception("[画像 cron] 执行异常")


def mc_parse_ts(val):
    return MemoryClient.instance().parse_ts(val)


def _ts(s: str) -> datetime:
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.astimezone()  # naive 按本地时区补齐：统一 aware，避免与 mem0 aware 时间戳比较抛 TypeError
        return dt
    except (ValueError, TypeError):
        return datetime(1970, 1, 1, tzinfo=timezone.utc)

