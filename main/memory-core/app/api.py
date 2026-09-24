"""HTTP API 面（方案 §7.4：智控台/运营不直连存储，统一走本服务）
GET    /healthz                     健康检查
GET    /memories?user_id=           按设备（user_id=scope 映射值）列记忆
GET    /memories?device_id=         跨 scope 按设备维度查（Qdrant payload filter）
DELETE /memories/{memory_id}        单条删除（history 留痕）
DELETE /memories?device_id=         整设备删除（6.5 删除权链路）→ 联动画像重建
GET    /history/{memory_id}         单条记忆变更史（审计"为什么记得这个"）
GET    /profile?user_id=            读画像缓存
POST   /profile/refresh             手动触发画像重刷（删除权后例外触发②）
"""
import json
import logging
from typing import Optional

import redis as redis_lib
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from qdrant_client import QdrantClient
from qdrant_client.models import FieldCondition, Filter, MatchValue

from . import config
from .mem0_client import MemoryClient
from .profile import refresh_profile

log = logging.getLogger(__name__)

app = FastAPI(title="fy-memory-core", version="1.1.0")


class ProfileRefreshReq(BaseModel):
    user_id: str


def _redis():
    return redis_lib.from_url(config.REDIS_URL, decode_responses=True)


def _rows(result) -> list:
    return MemoryClient.unwrap(result)


def _list_by_device(device_id: str) -> list:
    """跨 scope 按设备维度查：走 Qdrant payload filter（方案 §7.2）。

    mem0 2.1.0 payload 存在两种 schema（进程重启时会自动跑 mem0migrations 迁移）：
      v2: 事实在 payload["memory"]，业务元数据嵌套在 payload["metadata"]
      v3: 事实在 payload["data"]，元数据已扁平化（device_id/session_id 在顶层）+ text_lemmatized
    此处统一适配，对外始终输出 {"memory": ...} 契约。
    """
    qc = QdrantClient(url=config.QDRANT_URL)
    points, _ = qc.scroll(
        collection_name=config.QDRANT_COLLECTION,
        scroll_filter=Filter(must=[FieldCondition(
            key="device_id", match=MatchValue(value=device_id))]),
        limit=1000, with_payload=True, with_vectors=False,
    )
    rows = []
    for p in points:
        pl = p.payload or {}
        meta = pl.get("metadata") or {}   # v2 嵌套；v3 已扁平化，此键不存在
        memory = pl.get("data") or pl.get("memory") or meta.get("memory")
        rows.append({
            "id": str(p.id),
            "memory": memory,
            "user_id": pl.get("user_id"),
            "device_id": pl.get("device_id") or meta.get("device_id"),
            "session_id": pl.get("session_id") or meta.get("session_id"),
            "attributed_to": pl.get("attributed_to"),
            "created_at": pl.get("created_at"),
            "updated_at": pl.get("updated_at"),
        })
    return rows


@app.get("/healthz")
def healthz():
    return {"status": "ok", "service": "fy-memory-core"}


@app.get("/memories")
def list_memories(user_id: Optional[str] = None, device_id: Optional[str] = None):
    if user_id:
        return JSONResponse(_rows(MemoryClient.instance().get_all(user_id)))
    if device_id:
        return JSONResponse(_list_by_device(device_id))
    raise HTTPException(400, "user_id 或 device_id 至少传一个")


@app.delete("/memories/{memory_id}")
def delete_memory(memory_id: str):
    MemoryClient.instance().delete(memory_id)
    log.warning("[删除权] 单条删除 %s（mem0 history 自动留痕）", memory_id)
    return {"deleted": memory_id}


@app.delete("/memories")
def delete_by_device(device_id: str, with_profile: bool = True):
    """整设备删除（6.5 删除权链路）→ 默认联动画像重建（例外触发②）。"""
    mc = MemoryClient.instance()
    rows = _list_by_device(device_id)
    deleted = 0
    for row in rows:
        try:
            mc.delete(str(row["id"]))
            deleted += 1
        except Exception:
            log.exception("[删除权] delete %s 失败", row.get("id"))
    log.warning("[删除权] 设备 %s 整体删除 %s/%s 条", device_id, deleted, len(rows))
    result = {"device_id": device_id, "deleted": deleted, "total": len(rows)}
    if with_profile and deleted:
        result["profile"] = refresh_profile(_redis(), device_id)
    return result


@app.get("/history/{memory_id}")
def memory_history(memory_id: str):
    return JSONResponse(MemoryClient.instance().history(memory_id))


@app.get("/profile")
def get_profile(user_id: str):
    raw = _redis().get(config.KEY_PROFILE.format(user_id=user_id))
    if not raw:
        raise HTTPException(404, "画像不存在（可 POST /profile/refresh 生成）")
    return JSONResponse(json.loads(raw))


@app.post("/profile/refresh")
def trigger_profile_refresh(req: ProfileRefreshReq):
    r = _redis()
    r.sadd(config.KEY_PROFILE_USERS, req.user_id)
    return refresh_profile(r, req.user_id)

