"""fy-memory-core 全局配置（全部走环境变量，禁止写死——方案第四节配置口径）"""
import os


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, str(default)))


# Redis（队列 + 幂等 + 画像）
REDIS_URL = os.getenv("REDIS_URL", "redis://xiaozhi-esp32-server-redis:6379/0")
STREAM_KEY = os.getenv("MEMORY_STREAM_KEY", "fyai:mem:stream")
CONSUMER_GROUP = os.getenv("MEMORY_CONSUMER_GROUP", "mem-worker")
STREAM_MAXLEN = _int("MEMORY_STREAM_MAXLEN", 10000)  # 队列只做缓冲（消费秒~分钟级）；1万条×~5KB≈50MB，防挤爆 Redis 512mb

# MySQL（仅 scripts/reconcile.py 补录对账用；服务主链路不依赖 MySQL）
MYSQL_HOST = os.getenv("RDS_HOST", "")
MYSQL_PORT = _int("RDS_PORT", 3306)
MYSQL_USER = os.getenv("RDS_USER", "")
MYSQL_PASSWORD = os.getenv("RDS_PASSWORD", "")
MYSQL_DB = os.getenv("RDS_DB", "xiaozhi_esp32_server")

# Redis key 口径（方案 §7.3）
KEY_DEDUP = "mem:dedup:{session_id}"      # 入队幂等标记（TTL 24h）
KEY_DONE = "mem:done:{session_id}"        # 块级幂等集合（TTL 48h）
KEY_PROFILE = "mem:profile:{user_id}"     # 画像缓存
KEY_PROFILE_USERS = "mem:profile:users"   # 画像刷新候选注册表

TTL_DEDUP = 24 * 3600
TTL_DONE = 48 * 3600
PENDING_CLAIM_MIN_IDLE_MS = 5 * 60 * 1000  # 僵死消息认领阈值（5min）

# Qdrant（方案 §7.2）
QDRANT_URL = os.getenv("QDRANT_URL", "http://qdrant:6333")
QDRANT_COLLECTION = os.getenv("QDRANT_COLLECTION", "fyai_memory")
VECTOR_SIZE = _int("QDRANT_VECTOR_SIZE", 1024)

# Mem0 编排 LLM / Embedder（2026-09-22 切换：千问 MaaS）
# LLM 走 OpenAI 兼容 compatible-mode；embedding 协议由 EMBED_PROTOCOL 切换：
#   openai    = compatible-mode /embeddings（若网关支持，零自定义代码）
#   dashscope = 原生协议 /api/v1/services/embeddings/text-embedding/text-embedding（自定义 embedder）
LLM_BASE_URL = os.getenv("MEM0_LLM_BASE_URL", "https://maas.qianwenaiapi.com/compatible-mode/v1")
LLM_API_KEY = os.getenv("MEM0_LLM_API_KEY", "")
LLM_MODEL = os.getenv("MEM0_LLM_MODEL", "qwen-flash")
EMBED_PROTOCOL = os.getenv("MEM0_EMBED_PROTOCOL", "dashscope")
EMBED_BASE_URL = os.getenv(
    "MEM0_EMBED_BASE_URL",
    "https://maas.qianwenaiapi.com/api/v1/services/embeddings/text-embedding/text-embedding")
EMBED_API_KEY = os.getenv("MEM0_EMBED_API_KEY", os.getenv("MEM0_LLM_API_KEY", ""))
EMBED_MODEL = os.getenv("MEM0_EMBED_MODEL", "qwen3.7-text-embedding-flash")
# 向量维度：0 = 启动时用一条样本自动探测（模型维度未知时必须为 0）
EMBED_DIMS = _int("MEM0_EMBED_DIMS", 0)
HISTORY_DB_PATH = os.getenv("MEM0_HISTORY_DB_PATH", "/data/mem0_history.db")

# 分块抽取（方案风险⑧）
CHUNK_ROUNDS = _int("MEMORY_EXTRACT_CHUNK_ROUNDS", 20)
CHUNK_MAX_CHARS = _int("MEMORY_EXTRACT_CHUNK_MAX_CHARS", 3000)

# 画像层（方案建议1 / 6.7 决策①②）
PROFILE_CRON_HOUR = _int("MEMORY_PROFILE_REFRESH_HOUR", 4)
PROFILE_BUDGET_TOK = _int("MEMORY_PROFILE_BUDGET", 200)
PROFILE_MAX_MEMORIES = _int("MEMORY_PROFILE_MAX_MEMORIES", 100)

# 衰减（P2-10，2026-09-26）：天级任务 04:30 与画像 04:00 错峰；冷却删除（非归档标记）
# 三时间戳（last_hit_at/updated_at/created_at）最新值超 DECAY_DAYS 未被使用 → 物理删除（审计留原文）
DECAY_ENABLED = os.getenv("MEMORY_DECAY_ENABLED", "1") == "1"
DECAY_HOUR = _int("MEMORY_DECAY_HOUR", 4)
DECAY_MINUTE = _int("MEMORY_DECAY_MINUTE", 30)
DECAY_DAYS = _int("MEMORY_DECAY_DAYS", 30)

# 服务
SERVICE_PORT = _int("SERVICE_PORT", 8090)
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")

# API 面（§7.4）：MEMORY_API_TOKEN 非空时启用 X-API-Token 鉴权（/healthz 豁免）；
# 删除权审计 JSONL 落 /data 持久卷（与 mem0 history 同卷）
API_TOKEN = os.getenv("MEMORY_API_TOKEN", "")
AUDIT_LOG_PATH = os.getenv("MEMORY_AUDIT_LOG_PATH", "/data/audit.log")

