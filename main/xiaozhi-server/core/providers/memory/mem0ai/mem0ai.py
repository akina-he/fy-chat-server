"""mem0ai 记忆 provider（v1.1 OSS 版，方案 §四/模块3）

双模式（灰度开关，回滚 = mode 切回 saas 或整个 Memory 模块切回 mem_local_short）：
  oss  = 自托管链路（2026-09-23 定版，与 fy-memory-core 配套）：
         写：save_memory → Redis Stream XADD（fyai:mem:stream，fire-and-forget），
             真正的抽取/仲裁由 fy-memory-core worker 消费，主进程零阻塞（方案风险⑤）
         读：query_memory → DashScope embedding + Qdrant 检索（无 LLM），
             provider 内部 asyncio.wait_for(0.3) 超时 fail-open（方案读路径红线），
             调用现场（connection.py query_memory 调用点）零改动
  saas = 旧 Mem0 Platform SaaS（回滚备用，保留原实现）

配置优先级：config.yaml Memory.mem0ai.* > 环境变量（云端 compose 注入，免动配置下发链）> 内置默认。
隐私级联（验收 #8）：chat_history_conf=0 时（连接期由 init_memory 注入）不入队、不注入。
"""

import asyncio
import json
import os
import threading
import traceback

from core.utils.util import check_model_key

from ..base import MemoryProviderBase, logger

TAG = __name__


def _cfg_or_env(config, key, env_key, default=""):
    value = config.get(key)
    if value not in (None, ""):
        return value
    return os.getenv(env_key, default)


class MemoryProvider(MemoryProviderBase):
    def __init__(self, config, summary_memory=None):
        super().__init__(config)
        self.mode = str(config.get("mode") or os.getenv("MEM0_MODE", "oss")).lower()
        # 连接期由 connection._initialize_memory 经 init_memory kwargs 注入（隐私级联，验收 #8）
        self.chat_history_conf = 1
        # 角色维度元数据（xiaozhi-server 侧无 agent 上下文，云端经 env/配置注入，空则 memory-core 侧留空）
        self.agent_id = config.get("agent_id") or os.getenv("MEM0_AGENT_ID", "")

        if self.mode == "saas":
            self._init_saas(config)
        else:
            self._init_oss(config)

    # ────────────────────── SaaS 模式（旧链路，回滚备用） ──────────────────────

    def _init_saas(self, config):
        self.api_key = config.get("api_key", "")
        model_key_msg = check_model_key("Mem0ai", self.api_key)
        if model_key_msg:
            logger.bind(tag=TAG).error(model_key_msg)
            self.use_mem0 = False
            return
        self.use_mem0 = True
        try:
            from mem0 import MemoryClient

            self.client = MemoryClient(api_key=self.api_key)
            logger.bind(tag=TAG).info("成功连接到 Mem0ai 服务(SaaS)")
        except Exception as e:
            logger.bind(tag=TAG).error(f"连接到 Mem0ai 服务时发生错误: {str(e)}")
            logger.bind(tag=TAG).error(f"详细错误: {traceback.format_exc()}")
            self.use_mem0 = False

    async def _save_saas(self, msgs, session_id=None):
        try:
            if self.use_mem0 and len(msgs) >= 2:
                messages = self._clean_messages(msgs)
                if messages:
                    result = await asyncio.to_thread(
                        self.client.add, messages, user_id=self.role_id
                    )
                    logger.bind(tag=TAG).debug(f"Save memory result: {result}")
        except Exception as e:
            logger.bind(tag=TAG).error(f"保存记忆失败: {str(e)}")
        return None

    async def _query_saas(self, query: str) -> str:
        if not self.use_mem0:
            return ""
        try:
            if not getattr(self, "role_id", None):
                return ""

            filters = {"user_id": self.role_id}
            search_query = self._unwrap_content(query)

            results = await asyncio.to_thread(
                self.client.search, search_query, filters=filters
            )
            if not results or "results" not in results:
                return ""

            memories = []
            for entry in results["results"]:
                timestamp = entry.get("updated_at", "")
                if timestamp:
                    try:
                        dt = timestamp.split(".")[0]
                        formatted_time = dt.replace("T", " ")
                    except Exception:
                        formatted_time = timestamp
                memory = entry.get("memory", "")
                if timestamp and memory:
                    memories.append((timestamp, f"[{formatted_time}] {memory}"))

            memories.sort(key=lambda x: x[0], reverse=True)
            memories_str = "\n".join(f"- {memory[1]}" for memory in memories)
            logger.bind(tag=TAG).debug(f"Query results: {memories_str}")
            return memories_str
        except Exception as e:
            logger.bind(tag=TAG).error(f"查询记忆失败: {str(e)}")
            return ""

    # ────────────────────── OSS 模式（定版链路） ──────────────────────

    def _init_oss(self, config):
        self.use_mem0 = True
        # 写链：Redis Stream（fy-memory-core 消费）
        self.redis_url = _cfg_or_env(config, "redis_url", "MEM0_REDIS_URL", "")
        self.stream_key = _cfg_or_env(config, "stream_key", "MEM0_STREAM_KEY", "fyai:mem:stream")
        self.stream_maxlen = int(
            _cfg_or_env(config, "stream_maxlen", "MEM0_STREAM_MAXLEN", "10000")
        )
        # 读链：embedding + Qdrant（无 LLM）
        self.qdrant_url = _cfg_or_env(config, "qdrant_url", "MEM0_QDRANT_URL", "http://qdrant:6333")
        self.collection = _cfg_or_env(config, "collection", "MEM0_QDRANT_COLLECTION", "fyai_memory")
        self.embed_base_url = _cfg_or_env(
            config, "embed_base_url", "MEM0_EMBED_BASE_URL",
            "https://maas.qianwenaiapi.com/api/v1/services/embeddings/text-embedding/text-embedding",
        )
        self.embed_api_key = _cfg_or_env(config, "embed_api_key", "MEM0_EMBED_API_KEY", "")
        self.embed_model = _cfg_or_env(
            config, "embed_model", "MEM0_EMBED_MODEL", "qwen3.7-text-embedding-flash"
        )
        self.score_threshold = float(
            _cfg_or_env(config, "score_threshold", "MEM0_SCORE_THRESHOLD", "0.45")
        )
        self.limit = int(_cfg_or_env(config, "limit", "MEM0_SEARCH_LIMIT", "5"))
        # 注入预算：≤800 tok，汉字≈1.5 tok 简化估算 → 1200 字符硬上限（方案 §关键配置口径）
        self.budget_chars = int(
            _cfg_or_env(config, "budget_chars", "MEM0_INJECT_BUDGET_CHARS", "1200")
        )

        self._redis = None
        self._qdrant = None
        self._client_lock = threading.Lock()

        if not self.redis_url:
            logger.bind(tag=TAG).warning("[mem0ai/oss] 未配置 redis_url/MEM0_REDIS_URL，写链入队不可用")
        if not self.embed_api_key:
            logger.bind(tag=TAG).warning("[mem0ai/oss] 未配置 embed_api_key/MEM0_EMBED_API_KEY，读链检索不可用")

        # 读链 embedding 用长连接 Client（复用 TCP/TLS）：每次 httpx.post 新建连接的
        # 握手开销 200~500ms 会撑爆 0.3s fail-open 预算，首问必丢记忆（2026-09-25 E2E 实测）
        # ⚠️ httpx 0.28 已移除 keepalive_expiry 参数（Client/Timeout/Transport 均不收），
        # 内部 httpcore 固定 5s 空闲回收：静默超 5s 后首问会重建连接，可能 fail-open 一次后自愈——已知残余风险，接受
        # 创建失败不抛：读链退化为逐次建连，fail-open 兑底——记忆组件初始化绝不能打断主对话装配
        try:
            import httpx as _httpx

            self._embed_client = _httpx.Client(timeout=0.8)
        except Exception as e:
            logger.bind(tag=TAG).warning(f"[mem0ai/oss] embedding 长连接创建失败，退化为逐次建连: {e}")
            self._embed_client = None

        logger.bind(
            tag=TAG
        ).info(
            f"[mem0ai/oss] 初始化完成 mode=oss qdrant={self.qdrant_url} "
            f"collection={self.collection} stream={self.stream_key} threshold={self.score_threshold}"
        )

        # 预热放最后：字段/锁全部就绪后再热身（预热线程失败只降级，不影响主流程）
        threading.Thread(target=self._prewarm_embed, daemon=True).start()

    def _prewarm_embed(self):
        """后台预热读链：embedding 建连 + Qdrant client 就绪（不做真实检索，role_id 尚未注入）。"""
        try:
            self._embed("预热")
            self._get_qdrant()
            logger.bind(tag=TAG).info("[mem0ai/oss] 读链预热完成（embedding 建连 + qdrant client 就绪）")
        except Exception:
            logger.bind(tag=TAG).warning("[mem0ai/oss] 读链预热失败（不影响功能，首次查询会重建）")

    def _get_redis(self):
        if self._redis is None:
            with self._client_lock:
                if self._redis is None:
                    import redis as redis_lib

                    self._redis = redis_lib.from_url(
                        self.redis_url,
                        decode_responses=True,
                        socket_connect_timeout=1,
                        socket_timeout=1,
                    )
        return self._redis

    def _get_qdrant(self):
        if self._qdrant is None:
            with self._client_lock:
                if self._qdrant is None:
                    from qdrant_client import QdrantClient

                    self._qdrant = QdrantClient(url=self.qdrant_url, timeout=1.0)
        return self._qdrant

    @staticmethod
    def _unwrap_content(text: str) -> str:
        """ASR 输出可能是 JSON（带情绪/语言标签），剥出 content——与上游 query/save 逻辑同源"""
        try:
            if text and text.strip().startswith("{") and text.strip().endswith("}"):
                data = json.loads(text)
                if "content" in data:
                    return data["content"]
        except (json.JSONDecodeError, KeyError, TypeError):
            pass
        return text

    def _clean_messages(self, msgs):
        """dialogue 消息 → mem0/队列格式（去 system/tool、剥 JSON content）"""
        messages = []
        for message in msgs:
            if message.role in ("system", "tool"):
                continue
            content = message.content
            if content is None:
                continue
            content = self._unwrap_content(content)
            messages.append({"role": message.role, "content": content})
        return messages

    # ── 写：XADD 入队（fire-and-forget，方案 §四 写路径） ──

    def _enqueue(self, messages, session_id):
        payload = {
            "session_id": session_id,
            "device_id": self.role_id or "",
            "agent_id": self.agent_id or "",
            "memory_scope": "device",
            "messages": messages,
        }
        self._get_redis().xadd(
            self.stream_key,
            {"payload": json.dumps(payload, ensure_ascii=False)},
            maxlen=self.stream_maxlen,
            approximate=True,
        )
        logger.bind(tag=TAG).info(
            f"[mem0ai/oss] 会话已入队 session={session_id} device={self.role_id} 消息 {len(messages)} 条"
        )

    async def save_memory(self, msgs, session_id=None):
        if self.mode == "saas":
            return await self._save_saas(msgs, session_id)

        # 隐私级联（验收 #8）：chat_history_conf=0 → 不入队
        if getattr(self, "chat_history_conf", 1) == 0:
            logger.bind(tag=TAG).debug("[mem0ai/oss] chat_history_conf=0，隐私级联跳过入队")
            return None
        if not session_id or not self.redis_url or len(msgs) < 2:
            return None
        messages = self._clean_messages(msgs)
        if not messages:
            return None
        try:
            await asyncio.to_thread(self._enqueue, messages, session_id)
        except Exception as e:
            # 降级矩阵 6.3#4：Redis 挂 → 丢弃+告警，不阻塞断连
            logger.bind(tag=TAG).error(f"[mem0ai/oss] 入队失败（当次会话记忆丢弃+告警）: {e}")
        return None

    # ── 读：embedding + Qdrant 检索（无 LLM，≤0.3s fail-open） ──

    def _search_oss(self, query: str) -> str:
        from qdrant_client.models import FieldCondition, Filter, MatchValue

        vec = self._embed(query)
        client = self._get_qdrant()
        # qdrant-client >=1.10 用 query_points（1.14+ 移除旧 search()；上游镜像自带 1.17.1）
        if hasattr(client, "query_points"):
            resp = client.query_points(
                collection_name=self.collection,
                query=vec,
                query_filter=Filter(
                    must=[FieldCondition(key="user_id", match=MatchValue(value=self.role_id))]
                ),
                limit=self.limit,
                with_payload=True,
            )
            points = resp.points
        else:  # 旧版 client 兼容
            points = client.search(
                collection_name=self.collection,
                query_vector=vec,
                query_filter=Filter(
                    must=[FieldCondition(key="user_id", match=MatchValue(value=self.role_id))]
                ),
                limit=self.limit,
                with_payload=True,
            )
        # mem0 2.1.0 payload v3：事实文本在 data（v2 在 memory）；score_threshold 过滤低相关
        hits = []
        hit_ids = []
        for p in points:
            if p.score < self.score_threshold:
                continue
            hit_ids.append(str(p.id))
            pl = p.payload or {}
            memory = pl.get("data") or pl.get("memory") or ""
            if not memory:
                continue
            updated = str(pl.get("updated_at") or "")[:19].replace("T", " ")
            hits.append((p.score, updated, memory))
        hits.sort(key=lambda x: x[0], reverse=True)

        # 命中记账（衰减依据，P2-10）：异步 fire-and-forget 回写 last_hit_at，独立线程不占 0.3s 预算；
        # memory-core 天级任务对「超 DECAY_DAYS 天未被命中/更新」的记忆直接删除
        if hit_ids:
            threading.Thread(target=self._record_hits, args=(hit_ids,), daemon=True).start()

        # 注入预算硬上限（≤800 tok ≈ 1200 字符），超限截断
        lines, used = [], 0
        for _score, updated, memory in hits:
            line = f"- {memory}" + (f"（{updated}）" if updated else "")
            if lines and used + len(line) > self.budget_chars:
                break
            lines.append(line)
            used += len(line)
        result = "\n".join(lines)
        logger.bind(tag=TAG).debug(f"[mem0ai/oss] Query results: {result}")
        return result

    def _record_hits(self, point_ids):
        """检索命中回写 last_hit_at（fire-and-forget，独立线程）：衰减任务用
        「超 N 天未命中且未被会话更新」判定沉底。失败静默，不影响召回。"""
        try:
            from datetime import datetime, timezone

            self._get_qdrant().set_payload(
                collection_name=self.collection,
                payload={"last_hit_at": datetime.now(timezone.utc).isoformat()},
                points=point_ids,
            )
            logger.bind(tag=TAG).debug(f"[mem0ai/oss] 命中记账 {len(point_ids)} 条")
        except Exception as e:
            logger.bind(tag=TAG).debug(f"[mem0ai/oss] 命中记账失败（不影响召回）: {e}")

    def _embed(self, text: str):
        import httpx

        # 长连接 Client 优先（_init_oss 创建）；未初始化时退化为模块级 post
        client = getattr(self, "_embed_client", None) or httpx
        resp = client.post(
            self.embed_base_url,
            headers={
                "Authorization": f"Bearer {self.embed_api_key}",
                "Content-Type": "application/json",
            },
            json={"model": self.embed_model, "input": {"texts": [text.replace("\n", " ")]}},
            timeout=0.8,
        )
        resp.raise_for_status()
        embeddings = (resp.json().get("output") or {}).get("embeddings") or []
        return embeddings[0]["embedding"]

    async def query_memory(self, query: str) -> str:
        if self.mode == "saas":
            return await self._query_saas(query)
        if not getattr(self, "role_id", None) or not self.embed_api_key:
            return ""
        try:
            # 隐私级联（验收 #8）：chat_history_conf=0 → 不注入
            if getattr(self, "chat_history_conf", 1) == 0:
                return ""
            # 读路径红线：≤0.3s fail-open——embedding/Qdrant 抖动时本轮无记忆正常回答（方案 §四）
            search_query = self._unwrap_content(query)
            return await asyncio.wait_for(
                asyncio.to_thread(self._search_oss, search_query), timeout=0.3
            )
        except Exception as e:
            logger.bind(tag=TAG).warning(
                f"[mem0ai/oss] 检索 fail-open（本轮不带记忆）: {type(e).__name__}: {e}"
            )
            return ""
