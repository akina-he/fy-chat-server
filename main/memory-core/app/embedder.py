"""DashScope 原生协议 embedder（mem0 无此内置 provider，隔离层自定义注入）。

接入方式（mem0 2.1.0，方案风险②隔离层内完成，不改动 mem0 源码）：
  EmbedderFactory.provider_to_class["openai"] 指向本类（provider 名仍为 "openai"，
  通过 pydantic 白名单校验）；factory 以 BaseEmbedderConfig(**config) 构造实例。

协议（千问 MaaS 原生）：
  POST {EMBED_BASE_URL}
  Authorization: Bearer <key>
  {"model": "...", "input": {"texts": ["..."]}}
  → resp["output"]["embeddings"][i]["embedding"]
"""
import logging
from typing import List, Literal, Optional

import httpx
from mem0.embeddings.base import EmbeddingBase

from . import config as app_config

log = logging.getLogger(__name__)

_PROBE_TEXT = "记忆系统维度探测样本"


class DashscopeEmbedder(EmbeddingBase):
    """mem0 embedder 接口实现：单条 embed() + 原生批量 embed_batch()。"""

    def __init__(self, config=None):
        super().__init__(config)
        # mem0 工厂传入 BaseEmbedderConfig（字段：model/api_key/embedding_dims/openai_base_url）；
        # probe_dims 传入的简易对象同字段。缺省时回落 app 全局配置（app_config）。
        self._url = getattr(config, "openai_base_url", None) or app_config.EMBED_BASE_URL
        self._key = getattr(config, "api_key", None) or app_config.EMBED_API_KEY
        self._model = getattr(config, "model", None) or app_config.EMBED_MODEL
        self._dims = getattr(config, "embedding_dims", 0) or 0

    def _call(self, texts: List[str]) -> List[List[float]]:
        resp = httpx.post(
            self._url,
            headers={"Authorization": f"Bearer {self._key}",
                     "Content-Type": "application/json"},
            json={"model": self._model, "input": {"texts": texts}},
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        embeddings = (data.get("output") or {}).get("embeddings") or []
        # 按 text_index 归位（服务端实测该字段可能缺省为 null，缺省时保持原始顺序）
        indexed = list(enumerate(embeddings))
        indexed.sort(key=lambda p: p[1]["text_index"]
                     if isinstance(p[1].get("text_index"), int) else p[0])
        return [e["embedding"] for _, e in indexed]

    def embed(self, text, memory_action: Optional[Literal["add", "search", "update"]] = None):
        vec = self._call([str(text).replace("\n", " ")])[0]
        if self._dims and len(vec) != self._dims:
            raise ValueError(
                f"[维度不匹配] embedding 返回 {len(vec)} 维，配置/建库为 {self._dims} 维"
                "——换 embedding 模型必须全量重嵌并重建 collection（方案 §7.2）")
        return vec

    def embed_batch(self, texts, memory_action: str = "add"):
        return self._call([str(t).replace("\n", " ") for t in texts])


def probe_dims() -> int:
    """启动时探测向量维度（模型维度未知/换模型时用；结果缓存于调用方）。"""
    tmp_cfg = type("C", (), {"openai_base_url": app_config.EMBED_BASE_URL,
                             "api_key": app_config.EMBED_API_KEY,
                             "model": app_config.EMBED_MODEL,
                             "embedding_dims": 0})()
    vec = DashscopeEmbedder(tmp_cfg).embed(_PROBE_TEXT)
    log.info("[embedder 探测] 模型 %s 返回 %s 维", app_config.EMBED_MODEL, len(vec))
    return len(vec)

