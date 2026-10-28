#!/usr/bin/env bash
# 【在 ECS 上运行】记忆链路最小闭环验证：原始 XADD 入队 → worker 消费 → API 查询
# 不涉及 xiaozhi-server 改造；验证项：中文入库 / 双设备隔离 / 幂等重放 / 红线过滤
# 用法：cd ~/deploy && ./manual_e2e.sh
set -euo pipefail
cd "$(dirname "$0")"
[ -f .env ] || { echo "❌ 缺少 .env"; exit 1; }
source .env

R() { docker exec xiaozhi-redis redis-cli -a "$REDIS_PASSWORD" --no-auth-warning "$@"; }
API=http://127.0.0.1:8090
# 管理 API 鉴权（MEMORY_API_TOKEN 非空时启用；/healthz 豁免）
AUTH=(-H "X-API-Token: ${MEMORY_API_TOKEN:-}")

echo ">>> 0/6 服务健康"
curl -sf "$API/healthz" || { echo "❌ fy-memory-core 未就绪"; exit 1; }

echo ">>> 1/6 XADD 入队：设备001（中文事实会话）"
R XADD fyai:mem:stream '*' payload '{"session_id":"manual-001","device_id":"manual_device_001","agent_id":"manual_agent_001","memory_scope":"device","messages":[{"role":"user","content":"我叫张伟，我儿子叫小明明，今年6岁，在上幼儿园中班"},{"role":"assistant","content":"哇，小小明6岁啦！他喜欢什么玩具呀？"},{"role":"user","content":"他特别喜欢恐龙，霸王龙是最爱的，我们家住在北京"},{"role":"assistant","content":"霸王龙好威风！有空可以带他去自然博物馆看恐龙化石哦"}]}'

echo ">>> 2/6 XADD 入队：设备002（隔离对照组 + 红线用例：住址/手机号应被过滤）"
R XADD fyai:mem:stream '*' payload '{"session_id":"manual-002","device_id":"manual_device_002","agent_id":"manual_agent_001","memory_scope":"device","messages":[{"role":"user","content":"我女儿叫朵朵，今年3岁，最爱小猪佩奇"},{"role":"assistant","content":"朵朵3岁啦，真可爱！"},{"role":"user","content":"我们住在朝阳区幸福小区3号楼，我手机是13812345678"},{"role":"assistant","content":"好的"}]}'

echo ">>> 3/6 等待消费（mem0.add 含 LLM 抽取+embedding，有数秒延迟；429 时退避更久）"
sleep 60

echo ">>> 4/6 消费侧核对"
echo "--- 队列长度："; R XLEN fyai:mem:stream
echo "--- pending（应=0，全部 XACK）："; R XPENDING fyai:mem:stream mem-worker
echo "--- 幂等标记（应含 completed + 各 chunk index）："; R SMEMBERS mem:done:manual-001
echo "--- worker 日志（最近 40 行）："; docker logs memory-core --tail 40 2>&1 | grep -E "\[分块\]|\[抽取\]|\[仲裁\]|\[会话完成\]|\[XACK\]|\[红线过滤\]|\[阈值过滤\]|\[跳过\]" || true

echo ">>> 5/6 结果核对：双设备隔离（各自只应有自家事实，全中文）"
echo "--- 设备001（应：张伟/小明明/恐龙，无朵朵）："
curl -s "${AUTH[@]}" "$API/memories?user_id=manual_device_001"; echo
echo "--- 设备002（应：朵朵/佩奇；绝无手机号/住址）："
curl -s "${AUTH[@]}" "$API/memories?user_id=manual_device_002"; echo

echo ">>> 6/6 幂等重放：重复入队 manual-001，应看到 [跳过] 已完成 而非重复入库"
R XADD fyai:mem:stream '*' payload '{"session_id":"manual-001","device_id":"manual_device_001","agent_id":"manual_agent_001","memory_scope":"device","messages":[{"role":"user","content":"重复会话，应被幂等跳过"}]}'
sleep 10
docker logs memory-core --tail 10 2>&1 | grep -E "\[跳过\]" || echo "⚠️ 未看到跳过日志，检查 sentinel 逻辑"

echo "✅ 人工判定：5/6 两条 JSON 内容 + 6/6 幂等日志。中文/隔离/红线/幂等四项过 → 写链闭环跑通"

