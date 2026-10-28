"""Qdrant collection 引导（方案 §7.2）：
mem0 只建 collection 不建 payload index——无索引则 user_id 过滤退化为全表扫描，必须手工补建：
user_id(keyword) / metadata.device_id(keyword) / created_at(datetime)
"""
import logging

from qdrant_client import QdrantClient
from qdrant_client.models import (Distance, PayloadSchemaType, VectorParams)

from . import config

log = logging.getLogger(__name__)


def ensure_collection() -> bool:
    """确保 collection + payload index 就绪。返回是否新建了 collection。"""
    from .mem0_client import resolve_dims  # 延迟导入：维度与 mem0 建库同源（探测值）
    dims = resolve_dims()
    client = QdrantClient(url=config.QDRANT_URL)
    existing = {c.name for c in client.get_collections().collections}
    created = False
    if config.QDRANT_COLLECTION not in existing:
        client.create_collection(
            collection_name=config.QDRANT_COLLECTION,
            vectors_config=VectorParams(size=dims, distance=Distance.COSINE,
                                        on_disk=True),
        )
        created = True
        log.info("[Qdrant] collection %s 已创建（%s 维 Cosine on_disk）",
                 config.QDRANT_COLLECTION, dims)

    indexes = {
        "user_id": PayloadSchemaType.KEYWORD,          # 租户隔离主过滤字段
        "device_id": PayloadSchemaType.KEYWORD,        # v3 扁平化顶层设备字段（api.py 设备过滤/删除用，缺索引会全表扫描）
        "metadata.device_id": PayloadSchemaType.KEYWORD,  # v2 嵌套 schema 兼容
        "created_at": PayloadSchemaType.DATETIME,      # P2 时间衰减
    }
    info = client.get_collection(config.QDRANT_COLLECTION)
    have = set(info.payload_schema or {})
    for field, schema in indexes.items():
        if field not in have:
            client.create_payload_index(config.QDRANT_COLLECTION, field, field_schema=schema)
            log.info("[Qdrant] payload index 已建：%s(%s)", field, schema)
    return created

