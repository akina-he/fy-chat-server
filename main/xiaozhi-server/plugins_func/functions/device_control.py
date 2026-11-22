# -*- coding: utf-8 -*-
"""设备指令直执行（语音调音量/控制播放，云端能力，2026-10-28）

方案：fyai-plan/YUECHAT_V11_PLAN_0919.md §2.1（高优）；固件契约 =
《YueChat_xiaozhi官方协议_云端实现对接清单_1015.md》#29 / 五-C 附录。

三个 function（模块名 device_control，agent 配置 Intent.functions 里加 "device_control" 即启用）：
  set_volume     绝对音量（0~100）
  change_volume  相对音量（调大/调低，步长可省略）——设备端本地换算，云端无音量影子依赖
  music_control  播放控制（暂停/继续/下一首/上一首）

职责分工：
  本插件只做参数校验并直接经官方 iot commands 通道（#22）下发，设备本地即时生效；
  与闹钟（SetAlarms）同通道，无新增消息类型；不落库、不经 manager-api（无状态指令）。

返回语义：Action.RESPONSE —— 固定短确认语直接 TTS 播报，不经 LLM 润色
（指令类意图走最短路径，省掉"生成回答"的延迟与 token；业界通用做法）。
"""

import json
from typing import TYPE_CHECKING

from config.logger import setup_logging
from plugins_func.register import Action, ActionResponse, ToolType, register_function

if TYPE_CHECKING:
    from core.connection import ConnectionHandler

TAG = __name__
logger = setup_logging()

MIN_VOLUME = 0
MAX_VOLUME = 100
DEFAULT_STEP = 10

MUSIC_ACTIONS = {
    "pause": "已暂停",
    "continue": "继续播放",
    "next": "换下一首",
    "previous": "切回上一首",
}

set_volume_function_desc = {
    "type": "function",
    "function": {
        "name": "set_volume",
        "description": (
            "把设备音量设置为指定值。当用户说出明确音量数值时调用"
            "（如'音量调到 60'、'声音大一点，调到 80'）。"
            "volume 取值 0~100 的整数，0 为静音。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "volume": {
                    "type": "integer",
                    "description": "目标音量，0~100 整数，0=静音",
                },
            },
            "required": ["volume"],
        },
    },
}

change_volume_function_desc = {
    "type": "function",
    "function": {
        "name": "change_volume",
        "description": (
            "相对调整设备音量（设备端在当前音量基础上增减）。当用户未给出具体数值、"
            "只说调大/调小时调用（如'大点声'、'声音太小了'、'小声点'）。"
            "不要与 set_volume 混用：有具体数值用 set_volume，没有才用本工具。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "direction": {
                    "type": "string",
                    "description": "调节方向：up=调大，down=调低",
                    "enum": ["up", "down"],
                },
                "step": {
                    "type": "integer",
                    "description": "可选，调节幅度（绝对值，默认 10），如'大声一点点'可传 5",
                },
            },
            "required": ["direction"],
        },
    },
}

music_control_function_desc = {
    "type": "function",
    "function": {
        "name": "music_control",
        "description": (
            "控制设备播放（暂停/继续/切歌）。当用户说'暂停'、'继续播放'、"
            "'下一首'、'上一首'等播放控制指令时调用；"
            "用户要求播放具体歌曲时不要调用本工具，走 play_music。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "播放控制动作",
                    "enum": ["pause", "continue", "next", "previous"],
                },
            },
            "required": ["action"],
        },
    },
}


def _clamp(v: int) -> int:
    return max(MIN_VOLUME, min(MAX_VOLUME, v))


async def _send_command(conn: "ConnectionHandler", command: dict, confirm: str):
    """经官方 iot commands 通道下发并返回固定短确认（不经 LLM）。"""
    if not getattr(conn, "websocket", None):
        return ActionResponse(Action.ERROR, "设备未连接", "设备连接已断开，请稍后再试")
    try:
        message = json.dumps(
            {"type": "iot", "commands": [command]}, ensure_ascii=False
        )
        await conn.websocket.send(message)
    except Exception as e:
        logger.bind(tag=TAG).warning(f"iot command send failed: {e}")
        return ActionResponse(Action.ERROR, str(e), "操作失败，请再试一次")
    logger.bind(tag=TAG).info(
        f"device_control mac={getattr(conn, 'device_id', '?')} "
        f"{command.get('name')} {command.get('parameters')}"
    )
    return ActionResponse(Action.RESPONSE, result="指令已下发", response=confirm)


@register_function("set_volume", set_volume_function_desc, ToolType.SYSTEM_CTL)
async def set_volume(conn: "ConnectionHandler", volume: int):
    """绝对音量：设备端直接应用，云端无状态"""
    if volume is None:
        return ActionResponse(Action.RESPONSE, result="缺少 volume", response="想调到多少呢？")
    try:
        v = _clamp(int(volume))
    except (TypeError, ValueError):
        return ActionResponse(Action.RESPONSE, result="参数有误", response="音量数值好像不太对，再说一次？")
    return await _send_command(
        conn,
        {"name": "SetVolume", "method": "SetVolume", "parameters": {"volume": v}},
        f"音量已调到{v}" if v > 0 else "好，已静音",
    )


@register_function("change_volume", change_volume_function_desc, ToolType.SYSTEM_CTL)
async def change_volume(
    conn: "ConnectionHandler", direction: str, step: int | None = None
):
    """相对音量：delta 由设备端在当前音量上换算，云端不依赖音量影子状态"""
    if direction not in ("up", "down"):
        return ActionResponse(
            Action.RESPONSE, result="方向参数有误", response="是想调大还是调小呢？"
        )
    try:
        s = _clamp(int(step)) if step is not None else DEFAULT_STEP
    except (TypeError, ValueError):
        s = DEFAULT_STEP
    delta = s if direction == "up" else -s
    confirm = "好，已调大音量" if direction == "up" else "好，已调低音量"
    return await _send_command(
        conn,
        {
            "name": "SetVolume",
            "method": "SetVolume",
            "parameters": {"delta": delta},
        },
        confirm,
    )


@register_function("music_control", music_control_function_desc, ToolType.SYSTEM_CTL)
async def music_control(conn: "ConnectionHandler", action: str):
    """播放控制：暂停/继续走设备端 iot 指令（本地媒体栈执行）；

    下一首/上一首必须云端执行——音乐由云端 FILE 流式下发，
    设备端无本地歌单，仅下发 MusicControl 指令设备无歌可切
    （2026-11-16 厂商反馈"换一首"只回复不播放的根因）。
    """
    if action not in MUSIC_ACTIONS:
        return ActionResponse(Action.ERROR, f"未知播放动作：{action}", "这个操作我还不会，抱歉")
    if action in ("next", "previous"):
        # 延迟导入避免模块加载顺序问题；切歌提示由播放路径自行播报（《歌名》）
        from plugins_func.functions.play_music import switch_music

        switched = await switch_music(conn, action)
        if not switched:
            return ActionResponse(
                Action.ERROR, "没有可切换的歌曲", "歌单里没有找到可以播放的歌曲哦"
            )
        # Action.NONE 且不携带任何文本：避免 intentHandler 重复播报确认语
        return ActionResponse(Action.NONE)
    return await _send_command(
        conn,
        {
            "name": "MusicControl",
            "method": "MusicControl",
            "parameters": {"action": action},
        },
        MUSIC_ACTIONS[action],
    )

