# -*- coding: utf-8 -*-
"""每日简报推送（协议契约 = 《YueChat_xiaozhi官方协议_云端实现对接清单_1015.md》五-B，2026-10-29 推送制定稿）

内容云端组装、设备薄渲染：城市（IP 定位）+ 天气（和风 API）+ 农历/节日（cnlunar 本地库）
组装当日快照，经官方 iot commands 通道下发：
  {"type":"iot","commands":[{"name":"SetBrief","method":"SetBrief","parameters":{
     "date":"2026-10-29","lunar":"九月十九","festival":"重阳节","city":"杭州",
     "weather":{"today":{"text":"晴","temp_min":15,"temp_max":24},
                "tomorrow":{"text":"多云","temp_min":14,"temp_max":22}}}}]}

两个推送时机（闹钟 SetAlarms 同构）：
  ① 建连推送：hello 交换后 push_brief(conn)——离线设备连上即补（无状态，每次建连都推当日快照）
  ② 每日更新推：daily_brief_loop() 每天 05:30 起 0~30 分钟错峰，对在线设备推送（date 变化才推）
     含启动补偿：进程在 05:30 后启动也会先补推当天一轮（date 幂等，重复推无害）

幂等：date 即幂等键（简报无用户写路径，无 version 字段）；本模块按连接去重
（同连接同 date 不重发），设备端"date 相同忽略"，建连推与每日推撞车天然去重。

数据源与缓存（全部复用既有能力，按城市+日缓存 → API 调用量 = 活跃城市数，与设备数无关）：
  - IP→城市：core.utils.util.get_ip_info（免费接口 + CacheType.IP_INFO 24h 缓存），
    私网 IP 自动回落查询服务器出口 IP；再兜底 plugins.get_weather.default_location
  - 天气：和风 geo/v2/city/lookup + v7/weather/3d（配置复用 plugins.get_weather 的
    api_host/api_key），城市 ID 缓存（CacheType.LOCATION 永久）、天气按 city_id+date
    缓存（CacheType.WEATHER，6h）
  - 农历/节日：cnlunar 本地计算（零 I/O，既有依赖，同 current_time.py/get_time.py 口径）

城市来源优先级（契约"定位口径"）：小程序设置的城市（预留，build_brief(city=) 参数已留）
> 设备公网 IP 定位 > 云端配置默认城市。
全部静默失败：简报推送永远不阻塞对话；天气失败按契约只推 date/lunar/festival（weather 缺省）。
"""

import asyncio
import json
import logging
import random
from datetime import datetime, timedelta

logger = logging.getLogger("brief_sync")

TAG = __name__

# 每日推送时刻与错峰窗口（契约：05:30 起 0~30 分钟随机错峰；仅云端内部配置，不进协议契约）
PUSH_HOUR = 5
PUSH_MINUTE = 30
JITTER_MAX_SECONDS = 30 * 60
# 天气快照缓存：同城市当天复用一次外呼；跨天由 date 换键天然失效
WEATHER_CACHE_TTL = 6 * 3600

_last_daily_date = None  # 本进程已完成的"每日推送"日期（启动补偿 + 定时推共用）


def _today_str():
    return datetime.now().strftime("%Y-%m-%d")


def _lunar_festival(dt=None):
    """农历日期（如「九月十九」）+ 节日（法定/其他/农历节日合并，可为空串）。本地计算零 I/O。"""
    import cnlunar

    lunar = cnlunar.Lunar(dt or datetime.now(), godType="8char")
    lunar_str = "%s%s" % (lunar.lunarMonthCn[:-1], lunar.lunarDayCn)

    def _flat(v):
        # cnlunar 各节日接口返回字符串或列表（版本差异），统一拍平为逗号串
        if not v:
            return ""
        if isinstance(v, (list, tuple)):
            return ",".join(str(x) for x in v if x)
        return str(v)

    festival = ",".join(
        p
        for p in (
            _flat(lunar.get_legalHolidays()),
            _flat(lunar.get_otherHolidays()),
            _flat(lunar.get_otherLunarHolidays()),
        )
        if p
    )
    return lunar_str, festival


def _resolve_city(weather_config, client_ip):
    """城市来源链（同步函数，调用方放线程池）：IP 定位（带缓存）→ 云端默认城市。"""
    from core.utils.cache.manager import cache_manager, CacheType
    from core.utils.util import get_ip_info

    city = None
    if client_ip:
        info = cache_manager.get(CacheType.IP_INFO, client_ip)
        if info is None:
            try:
                info = get_ip_info(client_ip, logger)  # 私网 IP 内部自动回落出口 IP
                if info:
                    cache_manager.set(CacheType.IP_INFO, client_ip, info)
            except Exception as e:
                logger.warning(f"[brief_sync] IP 定位失败 ip={client_ip}: {e}")
        city = (info or {}).get("city") or None
    return city or weather_config.get("default_location", "广州")


def _day_weather(d):
    def _int(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    return {
        "text": d.get("textDay") or d.get("text") or "",
        "temp_min": _int(d.get("tempMin")),
        "temp_max": _int(d.get("tempMax")),
    }


async def _fetch_weather(city_name, weather_config):
    """和风 3 天预报 → {"today":{text,temp_min,temp_max},"tomorrow":{...}}；失败抛异常由上层降级。"""
    import httpx
    from core.utils.cache.manager import cache_manager, CacheType

    api_host = weather_config.get("api_host", "")
    api_key = weather_config.get("api_key", "")
    if not api_host or not api_key:
        logger.warning("[brief_sync] 未配置和风 api_host/api_key，简报无天气（降级口径）")
        return None

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/92.0.4521.0 Safari/537.36"
    }
    timeout = httpx.Timeout(5.0, connect=3.0)

    # 城市 → LocationID（城市 ID 稳定，永久缓存）
    city_id = cache_manager.get(CacheType.LOCATION, f"city_id_{city_name}")
    if not city_id:
        url = (
            f"https://{api_host}/geo/v2/city/lookup"
            f"?key={api_key}&location={city_name}&lang=zh"
        )
        async with httpx.AsyncClient(timeout=timeout, headers=headers) as client:
            resp = await client.get(url)
        locs = (resp.json() or {}).get("location") or []
        if not locs:
            logger.warning(f"[brief_sync] 和风城市查询无结果 city={city_name}")
            return None
        city_id = locs[0]["id"]
        cache_manager.set(CacheType.LOCATION, f"city_id_{city_name}", city_id)

    # 3 天预报（按 city_id+date 缓存：同城市当天只外呼一次）
    date = _today_str()
    cache_key = f"brief_{city_id}_{date}"
    cached = cache_manager.get(CacheType.WEATHER, cache_key)
    if cached:
        return cached

    url = f"https://{api_host}/v7/weather/3d?location={city_id}&key={api_key}&lang=zh"
    async with httpx.AsyncClient(timeout=timeout, headers=headers) as client:
        resp = await client.get(url)
    daily = (resp.json() or {}).get("daily") or []
    if not daily:
        logger.warning(f"[brief_sync] 和风天气预报为空 city={city_name}")
        return None

    weather = {"today": _day_weather(daily[0])}
    if len(daily) > 1:
        weather["tomorrow"] = _day_weather(daily[1])
    cache_manager.set(
        CacheType.WEATHER, cache_key, weather, ttl=WEATHER_CACHE_TTL
    )
    return weather


async def build_brief(conn, city=None):
    """组装当日简报快照（五-B 契约 parameters）。

    城市来源优先级：显式 city（预留：小程序设置城市）> IP 定位 > 默认城市。
    天气失败时按契约降级：weather 字段缺省（date/lunar/festival 照常下发）。
    """
    weather_config = (conn.config or {}).get("plugins", {}).get("get_weather", {})
    params = {"date": _today_str()}
    try:
        params["lunar"], params["festival"] = _lunar_festival()
    except Exception as e:
        logger.warning(f"[brief_sync] 农历计算失败: {e}")
        params["lunar"], params["festival"] = "", ""

    resolved_city = city or await asyncio.to_thread(
        _resolve_city, weather_config, getattr(conn, "client_ip", None)
    )
    if resolved_city:
        params["city"] = resolved_city

    try:
        weather = await _fetch_weather(resolved_city, weather_config)
        if weather:
            params["weather"] = weather
    except Exception as e:
        logger.warning(f"[brief_sync] 天气获取失败 city={resolved_city}: {e}")
    return params


def build_set_brief_message(params):
    """按五-B 契约组官方 iot commands 外壳。"""
    return {
        "type": "iot",
        "commands": [
            {"name": "SetBrief", "method": "SetBrief", "parameters": params}
        ],
    }


async def push_brief(conn):
    """建连推送（时机①）/ 每日推送（时机②）共用入口：组装 → date 去重 → 下发。静默失败。"""
    try:
        if not getattr(conn, "device_id", None) or not getattr(conn, "websocket", None):
            return
        params = await build_brief(conn)
        date = params.get("date")
        if not date or getattr(conn, "brief_pushed_date", None) == date:
            return  # 同连接同日期不重发（建连推与每日推可能撞车；设备端同样按 date 幂等）
        await conn.websocket.send(
            json.dumps(build_set_brief_message(params), ensure_ascii=False)
        )
        conn.brief_pushed_date = date  # 发送成功后才标记，失败可由下次时机重试
        conn.logger.bind(tag=TAG).info(
            f"[brief_sync] 已下发每日简报 date={date} city={params.get('city')} "
            f"weather={'有' if 'weather' in params else '缺省(降级)'}"
        )
    except Exception as e:
        logger.warning(f"[brief_sync] 简报下发失败: {e}")


async def _push_round():
    """对当前全部在线连接错峰推一轮（每连接独立 0~30min 随机延迟）。"""
    from core.utils.alarm_sync import get_online_conns

    conns = get_online_conns()
    logger.info(f"[brief_sync] 推送一轮：在线连接 {len(conns)} 个（0~30min 错峰）")
    if not conns:
        return
    tasks = [asyncio.create_task(_push_with_jitter(c)) for c in conns]
    await asyncio.gather(*tasks, return_exceptions=True)


async def _push_with_jitter(conn):
    try:
        await asyncio.sleep(random.uniform(0, JITTER_MAX_SECONDS))
        await push_brief(conn)
    except Exception as e:
        logger.warning(f"[brief_sync] 每日推送失败: {e}")


async def daily_brief_loop():
    """每日更新推（时机②）常驻循环，永不退出。

    - 启动补偿：进程在 05:30 后启动时，先对在线设备补推当天一轮（date 幂等，重复无害）；
    - 每天 05:30 触发一轮（循环级 + 连接级双重错峰）；
    - 断网/离线设备无需处理——下次建连由时机①兜底。
    """
    global _last_daily_date
    logger.info(
        f"[brief_sync] 每日简报推送循环已启动（每日 {PUSH_HOUR:02d}:{PUSH_MINUTE:02d} ±30min 错峰）"
    )
    while True:
        try:
            now = datetime.now()
            today = _today_str()
            past_push_time = now.hour > PUSH_HOUR or (
                now.hour == PUSH_HOUR and now.minute >= PUSH_MINUTE
            )
            if _last_daily_date != today and past_push_time:
                await _push_round()  # 启动补偿：当天还没推过且已过推送时刻
                _last_daily_date = today

            target = now.replace(
                hour=PUSH_HOUR, minute=PUSH_MINUTE, second=0, microsecond=0
            )
            if target <= now:
                target += timedelta(days=1)
            delay = (target - now).total_seconds() + random.uniform(
                0, JITTER_MAX_SECONDS
            )
            logger.info(f"[brief_sync] 距下次每日推送 {delay / 3600:.1f} 小时")
            await asyncio.sleep(delay)
            await _push_round()
            _last_daily_date = _today_str()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning(f"[brief_sync] 每日推送循环异常，60s 后继续: {e}")
            await asyncio.sleep(60)

