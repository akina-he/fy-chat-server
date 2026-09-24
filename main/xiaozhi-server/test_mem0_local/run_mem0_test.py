# -*- coding: utf-8 -*-
"""
Mem0 + Chroma 本地验证脚本（路线A，无 Docker）
验证目标（对应 YUECHAT_V11_PLAN_0919.md §3.3 定版方案）：
  1. 7B/小模型中文事实抽取质量（Mem0 编排 LLM 调用商业小模型）
  2. 检索相似度分数分布（为 score_threshold 定值积累数据）
  3. user_id 隔离（短板#1：B 端多设备记忆不串台）
  4. 相似事实去重/取代（Mem0 内建 ADD/UPDATE）
  5. 记忆必须以中文存储（自定义中文抽取/更新 prompt）
"""
import os
import sys
import time

from mem0 import Memory
from openai import RateLimitError

# 内网 LLM 网关（OpenAI 兼容；根路径：openai 客户端自动拼接 /chat/completions 与 /embeddings）
# ⚠️ 凭证与地址一律走环境变量，严禁硬编码（本脚本曾因硬编码 key 险些入库，2026-11-21 整改）
AIGC_BASE_URL = os.getenv("AIGC_BASE_URL", "")
ARK_API_KEY = os.getenv("AIGC_API_KEY", "")

if not (AIGC_BASE_URL and ARK_API_KEY):
    sys.exit("请先 export AIGC_BASE_URL（OpenAI 兼容网关根路径）与 AIGC_API_KEY（密钥）")
LLM_MODEL = os.getenv("AIGC_LLM_MODEL", "qwen-plus")   # 商业小模型，与线上 LLM 同源
EMBED_MODEL = os.getenv("AIGC_EMBED_MODEL", "qwen3.7-text-embedding-flash")  # ⚠️ 须与线上 embedder 同款，分数分布才有参考价值

config = {
    "llm": {
        "provider": "openai",
        "config": {
            "model": LLM_MODEL,
            "api_key": ARK_API_KEY,
            "openai_base_url": AIGC_BASE_URL,
            "temperature": 0.1,
        },
    },
    "embedder": {
        "provider": "openai",
        "config": {
            "model": EMBED_MODEL,
            "api_key": ARK_API_KEY,
            "openai_base_url": AIGC_BASE_URL,
        },
    },
    # 路线A：Chroma 嵌入式，无需 Docker；数据持久化到本地目录
    "vector_store": {
        "provider": "chroma",
        "config": {"path": "./chroma_data"},
    },
    # 关闭 Mem0 内建历史库的额外开销（本地验证不需要）
    "history_db_path": "./mem0_history.db",
    # ── 强制中文存储：mem0 2.1.0 通过 custom_instructions 注入中文要求 ──
    # （2.x 已废弃 custom_fact_extraction_prompt / custom_update_memory_prompt，
    #   默认流程为 ADD-only + linked_memory_ids 链接式记忆）
    "custom_instructions": """语言与内容要求（最高优先级）：
1. 所有提取出的记忆条目必须用简体中文陈述，禁止英文输出（专有名词除外）。
2. 只提取关于用户的客观事实（姓名、家庭关系、年龄、喜好、所在地等），忽略寒暄与助手客套话。
3. 每条事实简洁、自包含、第三人称，例如：「儿子小明今年6岁，上幼儿园中班」。
4. 当新信息与已有记忆描述同一属性的新值（如年龄、年级、住址）时，仍需提取新记忆并链接旧记忆。""",
}


def show(title, results):
    print(f"\n===== {title} =====")
    rows = results.get("results", results) if isinstance(results, dict) else results
    if not rows:
        print("（无新增/变更事件）")
        return
    for r in rows:
        mem = r.get("memory", "")
        score = r.get("score", "?")
        event = r.get("event", "")
        print(f"  [event={event} score={score}] {mem}")


def call_with_retry(fn, *args, **kwargs):
    """AIGC 网关对 embedding 有每分钟限流，429 时退避重试"""
    for attempt in range(5):
        try:
            return fn(*args, **kwargs)
        except RateLimitError:
            wait = 30 * (attempt + 1)
            print(f"  [限流 429] 等待 {wait}s 后重试（第 {attempt + 1}/5 次）...")
            time.sleep(wait)
    raise RuntimeError("多次退避后仍被限流")


def main():
    from importlib.metadata import version
    print(f"mem0 版本: {version('mem0ai')}")
    m = Memory.from_config(config)
    print("Memory 初始化成功（Chroma 嵌入式）")

    # ── 测试1：写入 + 中文事实抽取质量 ─────────────────────────────
    session_a = [
        {"role": "user", "content": "我叫张伟，我儿子叫小明明，今年6岁，在上幼儿园中班"},
        {"role": "assistant", "content": "哇，小小明6岁啦！他喜欢什么玩具呀？"},
        {"role": "user", "content": "他特别喜欢恐龙，霸王龙是最爱的，我们家住在北京海淀区"},
        {"role": "assistant", "content": "霸王龙好威风！有空可以带他去自然博物馆看恐龙化石哦"},
    ]
    print("\n>>> mem0.add（张伟家的会话，观察抽取出哪些事实）...")
    r = call_with_retry(m.add, session_a, user_id="device_001")
    show("add 返回（Mem0 抽取结果，应为中文）", r)

    # ── 测试2：检索分数分布（为 score_threshold 定值积累数据）─────
    for q in ["我儿子多大了", "他喜欢什么", "我们住在哪里", "今天天气怎么样"]:
        show(f"search: 「{q}」", call_with_retry(m.search, q, filters={"user_id": "device_001"}, limit=5))
        time.sleep(5)

    # ── 测试3：user_id 隔离（短板#1 验收点）───────────────────────
    session_b = [
        {"role": "user", "content": "我女儿叫朵朵，今年3岁"},
        {"role": "assistant", "content": "朵朵3岁啦，真可爱！"},
    ]
    print("\n>>> mem0.add（李娜家的会话，另一台设备）...")
    call_with_retry(m.add, session_b, user_id="device_002")
    show("search「孩子多大」@device_002（应只有朵朵，无小明）",
         call_with_retry(m.search, "孩子多大", filters={"user_id": "device_002"}, limit=5))
    time.sleep(5)
    show("search「孩子多大」@device_001（应只有小明，无朵朵）",
         call_with_retry(m.search, "孩子多大", filters={"user_id": "device_001"}, limit=5))
    time.sleep(5)

    # ── 测试4：去重/取代（相似事实第二次写入应 UPDATE 而非新增）───
    session_a2 = [
        {"role": "user", "content": "对了，我儿子小明今年过完生日就7岁了，刚上一年级"},
        {"role": "assistant", "content": "哇，小明上一年级啦，大孩子了！"},
    ]
    print("\n>>> mem0.add（年龄更新：6岁→7岁，观察是否取代旧事实）...")
    r = call_with_retry(m.add, session_a2, user_id="device_001")
    show("add 返回（注意事件类型是否为 UPDATE）", r)
    time.sleep(5)
    show("search「儿子几岁」@device_001（应只有 7 岁，或新旧并存看版本行为）",
         call_with_retry(m.search, "儿子几岁", filters={"user_id": "device_001"}, limit=5))

    # ── 测试5：最终落库内容（验证记忆以中文存储）───────────────────
    for uid in ["device_001", "device_002"]:
        try:
            all_mem = m.get_all(filters={"user_id": uid})
        except TypeError:
            all_mem = m.get_all(user_id=uid)
        rows = all_mem.get("results", all_mem) if isinstance(all_mem, dict) else all_mem
        print(f"\n===== 落库内容 @ {uid}（共 {len(rows)} 条，应全为中文） =====")
        for r in rows:
            print(f"  - {r.get('memory', r)}")

    print("\n===== 验证完成：逐项检查上方分数分布、隔离性、去重行为、落库中文 =====")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"\n[ERROR] {e}", file=sys.stderr)
        raise

