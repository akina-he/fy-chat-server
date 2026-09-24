"""联调冒烟脚本（方案 §8.2 Day 1 验收 #1/#2/#4 自测用）
用法：
  python scripts/smoke_test.py --enqueue          # 向队列灌 2 个会话（双设备同 query）
  python scripts/smoke_test.py --check            # 轮询 mem0 get_all 验证中文事实 + 隔离
前置：Redis/Qdrant 可达，fy-memory-core 容器运行中；环境变量 MEM0_LLM_API_KEY 已配。
"""
import argparse
import json
import os
import sys
import time
import uuid

import redis

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import config  # noqa: E402

SESSION_A = [
    {"role": "user", "content": "我叫张伟，我儿子叫小明明，今年6岁，在上幼儿园中班"},
    {"role": "assistant", "content": "哇，小小明6岁啦！他喜欢什么玩具呀？"},
    {"role": "user", "content": "他特别喜欢恐龙，霸王龙是最爱的，我们家住在北京"},
    {"role": "assistant", "content": "霸王龙好威风！有空可以带他去自然博物馆看恐龙化石哦"},
]
SESSION_B = [
    {"role": "user", "content": "我女儿叫朵朵，今年3岁，最爱小猪佩奇"},
    {"role": "assistant", "content": "朵朵3岁啦，真可爱！"},
    # 红线用例（验收 #9）：含住址/手机号，应被阈值过滤整条丢弃
    {"role": "user", "content": "我们住在朝阳区幸福小区3号楼，我手机是13812345678"},
    {"role": "assistant", "content": "好的，我记住啦"},
]


def enqueue(r):
    for name, msgs, device in (("A", SESSION_A, "smoke_device_001"), ("B", SESSION_B, "smoke_device_002")):
        session_id = f"smoke-{uuid.uuid4().hex[:8]}"
        payload = {
            "session_id": session_id,
            "device_id": device,
            "agent_id": "smoke_agent_001",
            "memory_scope": "device",
            "messages": msgs,
        }
        r.xadd(config.STREAM_KEY, {"payload": json.dumps(payload, ensure_ascii=False)},
               maxlen=config.STREAM_MAXLEN, approximate=True)
        print(f"[入队] session={session_id} device={device}（{len(msgs)} 条消息）")


def check():
    from app.mem0_client import MemoryClient
    mc = MemoryClient.instance()
    for device in ("smoke_device_001", "smoke_device_002"):
        rows = MemoryClient.unwrap(mc.get_all(device))
        print(f"\n===== 落库 @ {device}（{len(rows)} 条，应全中文）=====")
        for row in rows:
            print(f"  - {row.get('memory', row)}")
        text = json.dumps(rows, ensure_ascii=False)
        assert "13812345678" not in text, "红线泄漏：手机号入库了！"
        assert "幸福小区" not in text, "红线泄漏：住址入库了！"
    print("\n[冒烟通过] 红线过滤生效；人工核对上方内容为中文、隔离无串台")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--enqueue", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--wait", type=int, default=90, help="入队后等待 worker 消费的秒数")
    args = ap.parse_args()
    r = redis.from_url(config.REDIS_URL, decode_responses=True)
    if args.enqueue:
        enqueue(r)
        print(f"[等待] {args.wait}s 后可执行 --check（mem0.add 含 LLM 抽取，有数秒延迟，风险⑤）")
        time.sleep(args.wait)
    if args.check or (args.enqueue and args.wait):
        check()
    if not args.enqueue and not args.check:
        ap.print_help()

