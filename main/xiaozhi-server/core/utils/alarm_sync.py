# -*- coding: utf-8 -*-
"""闹钟配置同步（下发链路 b-③，协议契约 = 《YueChat_xiaozhi官方协议_云端实现对接清单_1015.md》五-A）

数据面（manager-api 负责）：闹钟 CRUD/解绑后，把全量快照写
    key   = fyai:alarm:snapshot:{mac}        值 = {"version": N, "alarms": [...]}（纯 JSON 字符串）
    并 PUBLISH fyai:alarm:changed {mac}

控制面（本模块负责，两个同步时机，均复用官方 iot commands 通道、消息集零新增）：
  ① 建连全量推送：hello 交换后调 push_alarms(conn) 读快照下发（断线重连自动补齐，最终一致）
  ② 变更实时推送：常驻线程订阅 fyai:alarm:changed → 按 mac 找到在线连接 → 拉快照下发

消息外壳（五-A ①，S→C）：
  {"type":"iot","commands":[{"name":"SetAlarms","method":"SetAlarms",
    "parameters":{"version":7,"alarms":[{"id":..,"time":"HH:mm","repeat":31,
    "enabled":true,"bell":{"index":2,"volume":80}}]}}]}

设备端幂等规则：version 比本地大才整体替换并写 Flash，否则丢弃——建连推送与变更推送
共用同一版本号，天然防乱序/防重复；本模块也按版本号去重（同连接同版本不重发）。

Redis 连接：惰性建连 + 失败退避（30s），URL 取 ALARM_REDIS_URL → MEM0_REDIS_URL
（deploy compose 已给 xiaozhi-server 注入 MEM0_REDIS_URL=redis://...@redis:6379/0，
 与 manager-api 同实例同 db，无需新增部署配置）。全部静默失败：闹钟同步永远不阻塞对话。
"""

import asyncio
import json
import logging
import os
import threading
import time

logger = logging.getLogger("alarm_sync")

TAG = __name__

SNAPSHOT_KEY_PREFIX = "fyai:alarm:snapshot:"
CHANGED_CHANNEL = "fyai:alarm:changed"

# ── Redis（惰性连接 + 失败退避，与 output_counter 同风格） ──────────────────
_redis = None
_redis_last_fail = 0.0
_RETRY_INTERVAL = 30
_redis_lock = threading.Lock()


def _get_redis():
    global _redis, _redis_last_fail
    if _redis is not None:
        return _redis
    if time.monotonic() - _redis_last_fail < _RETRY_INTERVAL:
        return None
    with _redis_lock:
        if _redis is not None:
            return _redis
        if time.monotonic() - _redis_last_fail < _RETRY_INTERVAL:
            return None
        try:
            import redis as redis_lib

            url = (
                os.getenv("ALARM_REDIS_URL")
                or os.getenv("MEM0_REDIS_URL")
                or os.getenv("USAGE_REDIS_URL")
                or ""
            )
            if not url:
                logger.warning(
                    "[alarm_sync] 未配置 ALARM_REDIS_URL/MEM0_REDIS_URL，闹钟同步不可用"
                )
                _redis_last_fail = time.monotonic()
                return None
            r = redis_lib.from_url(
                url, decode_responses=True, socket_connect_timeout=1, socket_timeout=1
            )
            r.ping()
            _redis = r
            logger.info("[alarm_sync] Redis 就绪，闹钟同步链路可用")
            return _redis
        except Exception as e:
            _redis_last_fail = time.monotonic()
            logger.warning(
                f"[alarm_sync] Redis 不可用（{_RETRY_INTERVAL}s 后重试）: {e}"
            )
            return None


def get_snapshot(mac):
    """读设备闹钟全量快照；MAC 大小写宽容（header 口径与产线预置可能不一致）。

    返回 dict（{"version":N,"alarms":[...]}）或 None（无快照/不可用）。
    """
    r = _get_redis()
    if not r or not mac:
        return None
    candidates = [mac]
    lower, upper = mac.lower(), mac.upper()
    for v in (lower, upper):
        if v not in candidates:
            candidates.append(v)
    for m in candidates:
        try:
            raw = r.get(SNAPSHOT_KEY_PREFIX + m)
            if raw:
                return json.loads(raw)
        except Exception as e:
            logger.warning(f"[alarm_sync] 快照读取失败 mac={m}: {e}")
    return None


def build_set_alarms_message(snapshot):
    """按五-A 契约组官方 iot commands 外壳（parameters 原样透传快照）。"""
    return {
        "type": "iot",
        "commands": [
            {
                "name": "SetAlarms",
                "method": "SetAlarms",
                "parameters": {
                    "version": snapshot.get("version", 0),
                    "alarms": snapshot.get("alarms") or [],
                },
            }
        ],
    }


async def push_alarms(conn):
    """建连全量推送 / 变更推送共用入口：读快照 → 版本去重 → 下发。静默失败。"""
    try:
        if not conn.device_id or not conn.websocket:
            return
        snapshot = get_snapshot(conn.device_id)
        if not snapshot:
            return  # 无闹钟配置的设备静默跳过（含云端异常降级）
        version = int(snapshot.get("version") or 0)
        if getattr(conn, "alarm_pushed_version", None) == version:
            return  # 同连接同版本不重发（建连推 + 变更推可能撞车）
        conn.alarm_pushed_version = version
        await conn.websocket.send(
            json.dumps(build_set_alarms_message(snapshot), ensure_ascii=False)
        )
        conn.logger.bind(tag=TAG).info(
            f"[alarm_sync] 已下发全量闹钟 version={version} "
            f"count={len(snapshot.get('alarms') or [])}"
        )
    except Exception as e:
        logger.warning(f"[alarm_sync] 闹钟下发失败: {e}")


# ── 在线连接注册表 + 变更订阅（单实例部署足够；多实例时各实例各自订阅，天然全广播） ──
_conns = {}  # mac(lower) → set(ConnectionHandler)
_conns_lock = threading.Lock()
_listener_started = False


def register_conn(conn):
    """hello 交换后注册；首次注册时懒启动订阅线程。"""
    if not conn.device_id:
        return
    with _conns_lock:
        _conns.setdefault(conn.device_id.lower(), set()).add(conn)
    _ensure_listener()


def unregister_conn(conn):
    """连接关闭时注销，防止 pubsub 派发到死连接。"""
    if not conn.device_id:
        return
    with _conns_lock:
        conns = _conns.get(conn.device_id.lower())
        if conns:
            conns.discard(conn)
            if not conns:
                _conns.pop(conn.device_id.lower(), None)


def get_online_conns():
    """当前全部在线连接（简报每日推送遍历用；单实例部署语义，多实例各推各自连接）。"""
    with _conns_lock:
        return [c for conns in _conns.values() for c in list(conns)]


def _ensure_listener():
    global _listener_started
    with _redis_lock:
        if _listener_started:
            return
        _listener_started = True
    threading.Thread(
        target=_listen_loop, daemon=True, name="alarm-sync-listener"
    ).start()


def _listen_loop():
    """常驻订阅变更通道；断线自动重订阅，静默退避。

    ⚠️ 必须独立建连：_get_redis() 的 socket_timeout=1 是给快照短读用的，
    pubsub 是长阻塞读，1s 无消息即 TimeoutError 断连、订阅保持不住（2026-10-24 实测踩坑）。
    专用连接无 socket_timeout + health_check_interval 心跳保活。
    """
    while True:
        try:
            import redis as redis_lib

            url = (
                os.getenv("ALARM_REDIS_URL")
                or os.getenv("MEM0_REDIS_URL")
                or os.getenv("USAGE_REDIS_URL")
                or ""
            )
            if not url:
                logger.warning(
                    "[alarm_sync] 未配置 ALARM_REDIS_URL/MEM0_REDIS_URL，变更推送不可用"
                )
                time.sleep(_RETRY_INTERVAL)
                continue
            r = redis_lib.from_url(
                url,
                decode_responses=True,
                socket_connect_timeout=5,
                health_check_interval=30,
            )
            ps = r.pubsub(ignore_subscribe_messages=True)
            ps.subscribe(CHANGED_CHANNEL)
            logger.info(f"[alarm_sync] 已订阅变更通道 {CHANGED_CHANNEL}")
            for msg in ps.listen():
                if msg.get("type") != "message":
                    continue
                data = msg.get("data")
                mac = (
                    data.decode("utf-8", "ignore")
                    if isinstance(data, bytes)
                    else data
                )
                if mac:
                    _dispatch(mac)
        except Exception as e:
            logger.warning(f"[alarm_sync] 订阅中断，5s 后重订阅: {e}")
            time.sleep(5)


def _dispatch(mac):
    """变更 → 找该 mac 的在线连接 → 在各自事件循环里拉快照下发。"""
    with _conns_lock:
        conns = list(_conns.get(str(mac).lower(), ()))
    if not conns:
        logger.debug(f"[alarm_sync] 变更但设备不在线，跳过 mac={mac}（建连推送兜底）")
        return
    for conn in conns:
        try:
            loop = getattr(conn, "loop", None)
            if loop and loop.is_running():
                asyncio.run_coroutine_threadsafe(push_alarms(conn), loop)
        except Exception as e:
            logger.warning(f"[alarm_sync] 派发变更失败 mac={mac}: {e}")

