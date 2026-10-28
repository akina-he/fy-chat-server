"""设备用量计数器（v1.1 用量风控，方案：fyai-plan/YUECHAT_QUOTA_PLAN_0926.md）

- 双维度 Redis 计数：日 `usage:tts:d:{device}:{yyyymmdd}`(TTL 48h) + 月 `usage:tts:m:{device}:{yyyymm}`(TTL 35d)，
  多实例共享、重启不丢
- 降级矩阵（红线）：Redis 不可用/未配置 → 自动回退进程内存计数（仅日维度，=v1.0 行为）；
  计数故障绝不阻塞对话（与记忆链路 fail-open 同哲学）
- 对外签名与 v1.0 完全兼容（tts/base.py 计数点零改动）：
    add_device_output / get_device_output / check_device_output_limit
- 新增（v1.1）：get_device_monthly_output / check_device_monthly_output_limit /
    get_quota_reminder（80% 柔性提醒）/ report_quota_event（熔断事件上报）
"""
import datetime
import json
import logging
import os
import threading
import time as _time
from typing import Dict, Tuple

logger = logging.getLogger("usage_counter")

# ── 进程内存计数（降级兜底，仅日维度）──
_device_daily_output: Dict[Tuple[str, datetime.date], int] = {}
_last_check_date: datetime.date = None

# ── Redis（惰性连接 + 失败退避：30s 内不重试，避免每句话打无效连接）──
_redis = None
_redis_last_fail = 0.0
_RETRY_INTERVAL = 30
_redis_lock = threading.Lock()


def _get_redis():
    global _redis, _redis_last_fail
    if _redis is not None:
        return _redis
    if _time.monotonic() - _redis_last_fail < _RETRY_INTERVAL:
        return None
    with _redis_lock:
        if _redis is not None:
            return _redis
        if _time.monotonic() - _redis_last_fail < _RETRY_INTERVAL:
            return None
        try:
            import redis as redis_lib

            url = os.getenv("USAGE_REDIS_URL") or os.getenv("MEM0_REDIS_URL") or ""
            if not url:
                logger.warning(
                    "[usage_counter] 未配置 USAGE_REDIS_URL/MEM0_REDIS_URL，回退进程内存计数（仅日维度）"
                )
                _redis_last_fail = _time.monotonic()
                return None
            r = redis_lib.from_url(
                url, decode_responses=True, socket_connect_timeout=1, socket_timeout=1
            )
            r.ping()
            _redis = r
            logger.info("[usage_counter] Redis 计数就绪（日/月双维度）")
            return _redis
        except Exception as e:
            _redis_last_fail = _time.monotonic()
            logger.warning(f"[usage_counter] Redis 不可用（{_RETRY_INTERVAL}s 后重试），回退内存计数: {e}")
            return None


def _day_key(device_id: str, d: datetime.date) -> str:
    return f"usage:tts:d:{device_id}:{d:%Y%m%d}"


def _month_key(device_id: str, d: datetime.date) -> str:
    return f"usage:tts:m:{device_id}:{d:%Y%m}"


def _bump_memory_date():
    global _last_check_date
    current_date = datetime.datetime.now().date()
    if _last_check_date is None or _last_check_date != current_date:
        _device_daily_output.clear()
        _last_check_date = current_date


# ── 计数写入（TTS 出字处调用，每句一次）──


def reset_device_output():
    """重置内存兜底计数（兼容旧测试/旧调度入口）。Redis 日/月 key 靠 TTL 自动过期清理。"""
    _device_daily_output.clear()


def add_device_output(device_id: str, char_count: int):
    """增加设备的输出字数：内存（兜底）+ Redis 日/月双 key（INCRBY + 自动过期）。"""
    if not device_id or not char_count or char_count <= 0:
        return
    current_date = datetime.datetime.now().date()
    _bump_memory_date()
    _device_daily_output[(device_id, current_date)] = (
        _device_daily_output.get((device_id, current_date), 0) + char_count
    )
    r = _get_redis()
    if r is None:
        return
    try:
        p = r.pipeline(transaction=False)
        dk, mk = _day_key(device_id, current_date), _month_key(device_id, current_date)
        p.incrby(dk, char_count)
        p.expire(dk, 48 * 3600)
        p.incrby(mk, char_count)
        p.expire(mk, 35 * 24 * 3600)
        p.execute()
    except Exception as e:
        logger.warning(f"[usage_counter] Redis 计数失败（内存兜底已记）: {e}")


# ── 读数（Redis 为准——多实例共享；异常回退内存）──


def get_device_output(device_id: str) -> int:
    """获取设备当日输出字数（Redis 优先，异常回退内存）。"""
    if not device_id:
        return 0
    current_date = datetime.datetime.now().date()
    r = _get_redis()
    if r is not None:
        try:
            return int(r.get(_day_key(device_id, current_date)) or 0)
        except Exception as e:
            logger.warning(f"[usage_counter] Redis 读日计数失败（回退内存）: {e}")
    _bump_memory_date()
    return _device_daily_output.get((device_id, current_date), 0)


def get_device_monthly_output(device_id: str) -> int:
    """获取设备当月累计输出字数（无 Redis / 异常时返回 0——月维度无内存兜底，宁可少判不误杀）。"""
    if not device_id:
        return 0
    r = _get_redis()
    if r is None:
        return 0
    try:
        return int(r.get(_month_key(device_id, datetime.datetime.now().date())) or 0)
    except Exception as e:
        logger.warning(f"[usage_counter] Redis 读月计数失败: {e}")
        return 0


def check_device_output_limit(device_id: str, max_output_size: int) -> bool:
    """日维度熔断判定：True=已超限。"""
    if not device_id or not max_output_size or max_output_size <= 0:
        return False
    return get_device_output(device_id) >= max_output_size


def check_device_monthly_output_limit(device_id: str, monthly_limit: int) -> bool:
    """月维度熔断判定：True=已超限。"""
    if not device_id or not monthly_limit or monthly_limit <= 0:
        return False
    return get_device_monthly_output(device_id) >= monthly_limit


# ── 80% 柔性提醒（方案 §3.3）：本轮 system 注入，不落对话历史 ──

_QUOTA_REMINDER_TMPL = (
    "[系统提示] 设备{label}的对话额度即将用完。请在本条回复的结尾，用符合角色人设的口吻自然地带一句"
    "「{label}的聊天时间快用完啦，明天再聊哦」之类的话。不要生硬，不要出现『额度』『系统』等字眼。"
)


def get_quota_reminder(device_id: str, daily_limit: int, monthly_limit: int) -> str:
    """任一维度用量 ≥80% 时返回提醒注入文案（否则空串）。命中即原子去重：
    日提醒每设备每天一次、月提醒每设备每月一次（Redis SETNX）。
    无 Redis 时直接返回空——无法可靠去重，宁可漏提醒不可刷屏。"""
    if not device_id:
        return ""
    r = _get_redis()
    if r is None:
        return ""
    now = datetime.datetime.now()
    checks = (
        ("今天", daily_limit, f"usage:reminded:d:{device_id}:{now:%Y%m%d}", 48 * 3600,
         get_device_output(device_id)),
        ("这个月", monthly_limit, f"usage:reminded:m:{device_id}:{now:%Y%m}", 35 * 24 * 3600,
         get_device_monthly_output(device_id)),
    )
    for label, limit, rkey, ttl, used in checks:
        if not limit or limit <= 0 or used < limit * 0.8:
            continue
        try:
            if not r.set(rkey, 1, nx=True, ex=ttl):
                continue  # 本周期已提醒过
        except Exception as e:
            logger.warning(f"[usage_counter] 提醒去重标记失败: {e}")
            continue
        return _QUOTA_REMINDER_TMPL.format(label=label)
    return ""


# ── 熔断事件上报（方案 §3.4：XADD fyai:alarm:stream，fire-and-forget）──


def report_quota_event(device_id: str, dimension: str, used: int, limit: int, agent_id: str = ""):
    """熔断触发事件（告警源）。失败只告警，不影响熔断流程。"""
    r = _get_redis()
    if r is None:
        return
    try:
        payload = {
            "type": "quota_exceeded",
            "device_id": device_id,
            "agent_id": agent_id or "",
            "dimension": dimension,
            "used": used,
            "limit": limit,
            "ts": datetime.datetime.now().isoformat(timespec="seconds"),
        }
        r.xadd(
            os.getenv("USAGE_ALARM_STREAM", "fyai:alarm:stream"),
            {"payload": json.dumps(payload, ensure_ascii=False)},
            maxlen=1000,
            approximate=True,
        )
    except Exception as e:
        logger.warning(f"[usage_counter] 熔断事件上报失败（不影响熔断）: {e}")
