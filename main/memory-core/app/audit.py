"""合规审计留痕（删除权 + 衰减治理共用）：JSONL 追加到持久卷（/data，与 mem0 history 同卷），
容器日志轮转不影响留痕；写失败只告警不阻塞业务。"""
import json
import logging
import os
from datetime import datetime

from . import config

log = logging.getLogger(__name__)

# 兜底：未配置时落 /tmp，避免编排层漏挂卷时审计直接不可用
AUDIT_PATH = config.AUDIT_LOG_PATH


def audit(action: str, detail: dict):
    record = {"ts": datetime.now().isoformat(timespec="seconds"), "action": action, **detail}
    try:
        os.makedirs(os.path.dirname(AUDIT_PATH) or ".", exist_ok=True)
        with open(AUDIT_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        log.exception("[审计] 写入失败（不影响业务）：%s", record)

