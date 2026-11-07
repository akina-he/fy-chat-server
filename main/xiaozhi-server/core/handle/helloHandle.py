import asyncio
import json
import random
import re
import time
import uuid
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.connection import ConnectionHandler
from core.utils.dialogue import Message
from core.utils.util import audio_to_data
from core.providers.tts.dto.dto import SentenceType
from core.utils.wakeup_word import WakeupWordsConfig
from core.handle.sendAudioHandle import sendAudioMessage, send_tts_message
from core.utils.util import remove_punctuation_and_length, opus_datas_to_wav_bytes
from core.providers.tools.device_mcp import MCPClient, send_mcp_initialize_message
from core.utils.alarm_sync import push_alarms, register_conn
from core.utils.brief_sync import push_brief

TAG = __name__

WAKEUP_CONFIG = {
    "refresh_time": 10,
    "responses": [
        "我一直都在呢，您请说。",
        "在的呢，请随时吩咐我。",
        "来啦来啦，请告诉我吧。",
        "您请说，我正听着。",
        "请您讲话，我准备好了。",
        "请您说出指令吧。",
        "我认真听着呢，请讲。",
        "请问您需要什么帮助？",
        "我在这里，等候您的指令。",
    ],
}

# 创建全局的唤醒词配置管理器
wakeup_words_config = WakeupWordsConfig()

# 用于防止并发调用wakeupWordsResponse的锁
_wakeup_response_lock = asyncio.Lock()


# ── v1.1 角色化唤醒（方案 YUECHAT_V11_PLAN_0919.md §3.4）──────────────────────
# 文案优先级：角色手填池(conn.config["wakeup_responses"]) > 已持久化缓存池(含 LLM 自动生成)
# > 全局默认池；生成/读取失败全部回退全局池（fail-open，不阻塞唤醒）。
# 缓存 key = agent_id+音色，同音色不同角色不串文案。

def _wakeup_agent_id(conn: "ConnectionHandler") -> str:
    """当前连接归属角色（OTA 握手头 agent-id；本地直连无角色时为空串）"""
    return conn.headers.get("agent-id", "") if conn.headers else ""


def _wakeup_voice(conn: "ConnectionHandler") -> str:
    voice = getattr(conn.tts, "voice", "default")
    return voice or "default"


async def _generate_persona_pool(conn: "ConnectionHandler") -> list:
    """按角色人设用 LLM 生成一批唤醒应答（一次调用产一批，摊薄成本）；失败返回 []。"""
    persona_prompt = conn.config.get("prompt")
    if not persona_prompt or not conn.llm:
        return []
    system_prompt = (
        "你负责为一个语音角色生成「唤醒应答」短句池。角色设定如下：\n"
        f"{persona_prompt}\n"
        "要求：生成9条唤醒应答，每条不超过20个字，含义都是「我在听，请说」；\n"
        "语气必须符合角色人设；不要表情符号、不要引号、不要编号，一行一条。"
    )
    try:
        text = await asyncio.to_thread(
            conn.llm.response_no_stream,
            system_prompt,
            "请直接输出9条唤醒应答，一行一条。",
        )
    except Exception as e:
        conn.logger.bind(tag=TAG).warning(f"生成角色唤醒应答失败，回退全局池: {e}")
        return []
    pool = []
    for raw in (text or "").splitlines():
        line = re.sub(r"^[\d\.\-、\s]+", "", raw.strip())   # 去编号/列表符
        line = line.strip("\"'「」『』“”‘’。").strip()
        if 2 <= len(line) <= 30 and line not in pool:
            pool.append(line)
        if len(pool) >= 9:
            break
    return pool


async def handleHelloMessage(conn: "ConnectionHandler", msg_json):
    """处理hello消息"""
    audio_params = msg_json.get("audio_params")
    if audio_params:
        format = audio_params.get("format")
        conn.logger.bind(tag=TAG).debug(f"客户端音频格式: {format}")
        conn.audio_format = format
        conn.welcome_msg["audio_params"] = audio_params
    features = msg_json.get("features")
    if features:
        conn.logger.bind(tag=TAG).debug(f"客户端特性: {features}")
        conn.features = features
        if features.get("mcp"):
            conn.logger.bind(tag=TAG).debug("客户端支持MCP")
            conn.mcp_client = MCPClient()
        if features.get("aec"):
            conn.logger.bind(tag=TAG).debug("客户端启用了服务端AEC")
            conn.client_aec = True

    await conn.websocket.send(json.dumps(conn.welcome_msg))

    # 闹钟建连全量推送（五-A 同步时机①）：hello 交换后即下发全量 SetAlarms，
    # 断线重连自动补齐；同时注册连接供变更实时推送（时机②）使用。静默失败，不阻塞对话。
    register_conn(conn)
    asyncio.create_task(push_alarms(conn))

    # 简报建连推送（五-B 同步时机①）：hello 交换后推当日快照，date 幂等去重；
    # 离线设备连上即补，静默失败，不阻塞对话。
    asyncio.create_task(push_brief(conn))

    # The device waits for the server hello before processing MCP messages.
    if features and features.get("mcp"):
        asyncio.create_task(send_mcp_initialize_message(conn))


async def checkWakeupWords(conn: "ConnectionHandler", text):
    enable_wakeup_words_response_cache = conn.config[
        "enable_wakeup_words_response_cache"
    ]

    # 等待tts初始化，最多等待3秒
    start_time = time.time()
    while time.time() - start_time < 3:
        if conn.tts:
            break
        await asyncio.sleep(0.1)
    else:
        return False

    if not enable_wakeup_words_response_cache:
        return False

    _, filtered_text = remove_punctuation_and_length(text)
    if filtered_text not in conn.config.get("wakeup_words"):
        return False

    conn.just_woken_up = True
    await send_tts_message(conn, "start")

    # 获取当前音色与角色（缓存 key = agent_id+音色，同音色不同角色不串文案）
    voice = _wakeup_voice(conn)
    agent_id = _wakeup_agent_id(conn)

    # 获取唤醒词回复配置
    response = wakeup_words_config.get_wakeup_response(agent_id, voice)
    if not response or not response.get("file_path"):
        response = {
            "voice": "default",
            "file_path": "config/assets/wakeup_words_short.wav",
            "time": 0,
            "text": "我在这里哦！",
        }

    # 获取音频数据
    opus_packets = await audio_to_data(response.get("file_path"), use_cache=False)
    # 播放唤醒词回复
    conn.client_abort = False

    # 将唤醒词回复视为新会话，生成新的 sentence_id，确保流控器重置
    conn.sentence_id = str(uuid.uuid4().hex)

    conn.logger.bind(tag=TAG).info(f"播放唤醒词回复: {response.get('text')}")
    await sendAudioMessage(conn, SentenceType.FIRST, opus_packets, response.get("text"))
    await sendAudioMessage(conn, SentenceType.LAST, [], None)

    # 补充对话
    conn.dialogue.put(Message(role="assistant", content=response.get("text")))

    # 检查是否需要更新唤醒词回复
    if time.time() - response.get("time", 0) > WAKEUP_CONFIG["refresh_time"]:
        if not _wakeup_response_lock.locked():
            asyncio.create_task(wakeupWordsResponse(conn))
    return True


async def wakeupWordsResponse(conn: "ConnectionHandler"):
    if not conn.tts:
        return

    try:
        # 尝试获取锁，如果获取不到就返回
        if not await _wakeup_response_lock.acquire():
            return

        agent_id = _wakeup_agent_id(conn)
        voice = _wakeup_voice(conn)

        # 文案池优先级：角色手填池 > 已持久化缓存池（含 LLM 自动生成）> 现场生成 > 全局默认池
        entry = wakeup_words_config.get_wakeup_response(agent_id, voice)
        manual_pool = [
            line.strip()
            for line in (conn.config.get("wakeup_responses") or [])
            if line and line.strip()
        ]
        pool = manual_pool
        if not pool:
            pool = (entry or {}).get("pool") or []
        if not pool:
            pool = await _generate_persona_pool(conn)
        if not pool:
            pool = WAKEUP_CONFIG["responses"]     # 兜底：全局默认池（fail-open）

        # 从文案池随机选择一条回复
        result = random.choice(pool)
        if not result or len(result) == 0:
            return

        # 生成TTS音频
        tts_result = await asyncio.to_thread(conn.tts.to_tts, result)
        if not tts_result:
            return

        # 使用链接的sample_rate
        wav_bytes = opus_datas_to_wav_bytes(tts_result, sample_rate=conn.sample_rate)
        file_path = wakeup_words_config.generate_file_path(agent_id, voice)
        with open(file_path, "wb") as f:
            f.write(wav_bytes)
        # 更新配置（池随条目持久化，后续刷新不再重复调 LLM）
        wakeup_words_config.update_wakeup_response(
            agent_id, voice, file_path, result, pool
        )
    finally:
        # 确保在任何情况下都释放锁
        if _wakeup_response_lock.locked():
            _wakeup_response_lock.release()
