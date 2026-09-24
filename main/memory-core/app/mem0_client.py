"""mem0 客户端封装（隔离层，方案风险②：锁 mem0ai==2.1.0，provider 细节收敛在此）

配置口径（2026-09-23 切换千问 MaaS，与 deploy/docker-compose.yml 同源）：
- 抽取/仲裁 LLM：qwen-flash（OpenAI 兼容 compatible-mode 协议）
- Embedder：qwen3.7-text-embedding-flash（DashScope 原生协议，自定义注入 app/embedder.py）
- 向量库 Qdrant（方案 §7.2：collection=fyai_memory，1024 维 Cosine，探测自动定维）
- 中文存储：custom_instructions 注入（⚠️ 2.x 已废弃 custom_fact_extraction_prompt 等旧键名）
- 已知架构行为（方案风险⑥）：2.1.0 ADD-only + linked_memory_ids 链接，取代由写侧仲裁承担
"""
import logging
from datetime import datetime, timezone

from mem0 import Memory

from . import config

log = logging.getLogger(__name__)

# 向量维度解析（带缓存）：EMBED_DIMS>0 用配置值；否则发一条样本自动探测。
# 探测结果同时供 vector_store 建库与 qdrant_init 建 collection 使用——两者必须一致。
_dims_cache: int = 0


def resolve_dims() -> int:
    global _dims_cache
    if _dims_cache:
        return _dims_cache
    if config.EMBED_DIMS > 0:
        _dims_cache = config.EMBED_DIMS
        return _dims_cache
    if config.EMBED_PROTOCOL == "openai":
        from openai import OpenAI
        client = OpenAI(api_key=config.EMBED_API_KEY, base_url=config.EMBED_BASE_URL)
        vec = client.embeddings.create(
            input=["dims probe"], model=config.EMBED_MODEL,
            encoding_format="float").data[0].embedding
        _dims_cache = len(vec)
    else:
        from .embedder import probe_dims
        _dims_cache = probe_dims()
    if _dims_cache != config.VECTOR_SIZE:
        log.warning("[维度] 探测 %s 维 ≠ QDRANT_VECTOR_SIZE=%s——以探测值为准建库；"
                    "线上已有 collection 时换模型必须全量重嵌（方案 §7.2）",
                    _dims_cache, config.VECTOR_SIZE)
    return _dims_cache

CUSTOM_INSTRUCTIONS = """语言与内容要求（最高优先级）：
1. 所有提取出的记忆条目必须用简体中文陈述，禁止英文输出（专有名词除外）。
2. 只提取关于用户的客观事实（姓名/昵称、家庭关系、年龄、喜好、所在地、互动习惯等），忽略寒暄与助手客套话。
3. 每条事实简洁、自包含、第三人称，长度不超过 40 字。只记核心事实本身，禁止堆砌细节、修饰语和推测性从句（「可能是」「也许是」等一律不要）。例：「儿子小明今年6岁，上幼儿园中班」。
4. 当新信息与已有记忆描述同一属性的新值（如年龄、年级、住址）时，仍需提取新记忆并链接旧记忆。
5. 未成年人红线（绝对禁止提取）：真实全名、学校/班级名称、家庭住址、家长手机号/联系方式、家庭负面细节、医疗或身体细节。
6. 一次性、无记忆价值的对话（瞬时情绪、无关闲聊）不要提取。
7. 归属红线（只记用户确认过的事实）：对话中区分「用户说的」和「AI 助理说的」。AI 助理的提问、建议、推测、举例、想象中出现的细节（如人物、地点、物品、事件），除非用户在后续消息中明确回应确认，否则一律不得写入记忆，也不得标记为 attributed_to=user。拿不准是否被用户确认时，宁可不提取。
8. 禁止时敏表述：记忆条目中不得出现具体日期、时间、「当前」「最近」「目前」等时间状语（时间本身会随记忆老化失真）。"""


class MemoryClient:
    """进程级单例：mem0 Memory + 429 退避重试（方案风险⑦）"""

    _instance: "MemoryClient" = None

    def __init__(self):
        self._mem0 = None

    @classmethod
    def instance(cls) -> "MemoryClient":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @property
    def mem0(self) -> Memory:
        if self._mem0 is None:
            dims = resolve_dims()
            if config.EMBED_PROTOCOL == "dashscope":
                # 自定义 embedder 注入（方案风险②隔离层）：provider 名保持 "openai" 过白名单，
                # 实现类替换为 DashScope 原生协议适配（app/embedder.py）
                from mem0.utils.factory import EmbedderFactory
                EmbedderFactory.provider_to_class["openai"] = "app.embedder.DashscopeEmbedder"
                log.info("[embedder] 注入 DashscopeEmbedder（原生协议，%s 维）", dims)
            cfg = {
                "llm": {
                    "provider": "openai",
                    "config": {
                        "model": config.LLM_MODEL,
                        "api_key": config.LLM_API_KEY,
                        "openai_base_url": config.LLM_BASE_URL,
                        "temperature": 0.1,
                    },
                },
                "embedder": {
                    "provider": "openai",
                    "config": {
                        "model": config.EMBED_MODEL,
                        "api_key": config.EMBED_API_KEY,
                        "embedding_dims": dims,
                        **({} if config.EMBED_PROTOCOL != "dashscope"
                           else {"openai_base_url": config.EMBED_BASE_URL}),
                    },
                },
                "vector_store": {
                    "provider": "qdrant",
                    "config": {
                        "collection_name": config.QDRANT_COLLECTION,
                        "embedding_model_dims": dims,
                        "url": config.QDRANT_URL,
                        "on_disk": True,
                    },
                },
                "history_db_path": config.HISTORY_DB_PATH,
                "custom_instructions": CUSTOM_INSTRUCTIONS,
            }
            self._mem0 = Memory.from_config(cfg)
            log.info("mem0 Memory 初始化完成（qdrant=%s collection=%s dim=%s llm=%s embed=%s/%s）",
                     config.QDRANT_URL, config.QDRANT_COLLECTION, dims,
                     config.LLM_MODEL, config.EMBED_PROTOCOL, config.EMBED_MODEL)
        return self._mem0

    # ── 底层调用统一带 429/网络退避（方案风险⑦：指数退避 + 抖动）──────────

    def _retry(self, fn, *args, **kwargs):
        import random
        import time
        last_exc = None
        for attempt in range(6):
            try:
                return fn(*args, **kwargs)
            except Exception as e:  # RateLimitError/网络抖动统一退避；持续失败由上层决定重回队列
                last_exc = e
                wait = min(300, int(8 * (2 ** attempt) + random.uniform(0, 5)))
                log.warning("[mem0 调用失败] 第 %s/6 次退避 %ss：%s", attempt + 1, wait, e)
                time.sleep(wait)
        raise last_exc

    # ── 业务方法（签名防御：mem0 2.1.0 user_id=/filters= 两种形参并存）────

    def add(self, messages, user_id: str, metadata: dict) -> dict:
        return self._retry(self.mem0.add, messages, user_id=user_id, metadata=metadata)

    def search(self, query: str, user_id: str, limit: int = 5):
        try:
            return self._retry(self.mem0.search, query, filters={"user_id": user_id}, limit=limit)
        except TypeError:
            return self._retry(self.mem0.search, query, user_id=user_id, limit=limit)

    def get_all(self, user_id: str):
        try:
            return self._retry(self.mem0.get_all, filters={"user_id": user_id})
        except TypeError:
            return self._retry(self.mem0.get_all, user_id=user_id)

    def get(self, memory_id: str):
        return self._retry(self.mem0.get, memory_id)

    def delete(self, memory_id: str):
        return self._retry(self.mem0.delete, memory_id)

    def history(self, memory_id: str):
        return self._retry(self.mem0.history, memory_id)

    # ── 工具 ──────────────────────────────────────────────────────────

    @staticmethod
    def unwrap(result):
        """mem0 返回统一剥壳：{'results': [...]} / [...]"""
        if isinstance(result, dict):
            return result.get("results", [])
        return result if isinstance(result, list) else []

    @staticmethod
    def parse_ts(val) -> datetime:
        """mem0 时间戳解析（字符串 ISO / 已是 datetime），失败返回 epoch"""
        if isinstance(val, datetime):
            return val
        for fmt in ("%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(str(val), fmt)
            except (ValueError, TypeError):
                continue
        return datetime(1970, 1, 1, tzinfo=timezone.utc)

