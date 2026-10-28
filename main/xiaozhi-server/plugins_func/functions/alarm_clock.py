# -*- coding: utf-8 -*-
"""一句话设闹钟（语音设置闹钟，云端能力，2026-10-27）

方案：fyai-plan/YUECHAT_V11_PLAN_0919.md §3.7-b 补充；固件契约不变（SetAlarms 通道零改动）。

三个 function（模块名 alarm_clock，agent 配置 Intent.functions 里加 "alarm_clock" 即启用）：
  set_alarm    设置闹钟（周期=repeat_mask 位掩码 bit0=周一…bit6=周日；一次性=repeat_mask=0 且必带 date）
  cancel_alarm 取消闹钟（time / repeat_mask / date 任意组合匹配）
  list_alarms  查询当前设备全部闹钟

职责分工：
  本插件只做参数格式校验与转发（manager-api /server/device/{mac}/alarm，server 密钥鉴权）；
  云端是最终裁决者：真实响铃重叠冲突判定（拒绝不覆盖）、date 真实日历校验、数量上限、过期 GC、
  快照写 Redis + PUBLISH → 设备经既有 SetAlarms 通道秒级收到新配置。

返回语义：ActionResponse(Action.REQLLM) —— 把云端结构化结果（status/message/alarms）交回 LLM，
由 LLM 按当前角色人设润色播报（冲突时播报存量上下文："你已经有工作日早上七点的闹钟啦"）。
"""

import re
from typing import TYPE_CHECKING

from config.logger import setup_logging
from config.manage_api_client import alarm_command
from plugins_func.register import Action, ActionResponse, ToolType, register_function

if TYPE_CHECKING:
    from core.connection import ConnectionHandler

TAG = __name__
logger = setup_logging()

TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_REPEAT_HINT = (
    "repeat_mask 的位含义已定稿：bit0=周一、bit1=周二 … bit5=周六、bit6=周日；"
    "常用值：31=工作日(周一到周五)、127=每天、96=周末(周六+周日)、"
    "42=周一三五(2+8+32)、0=一次性(此时必须提供 date)。"
)

set_alarm_function_desc = {
    "type": "function",
    "function": {
        "name": "set_alarm",
        "description": (
            "设置闹钟。当用户想定闹钟/设提醒叫我起床等时调用。"
            "规则：① time 用 24 小时制 HH:mm（'早上七点'=07:00，'晚上八点半'=20:30）；"
            "② 周期闹钟传 repeat_mask，" + _REPEAT_HINT +
            "③ 一次性闹钟（如'明早七点'、'11月7号7点叫我'）repeat_mask=0 且必须提供 date，"
            "date 按对话上下文中的当前日期换算成 YYYY-MM-DD（'明早'=明天，'11月7号'=当年11月7日）；"
            "④ 若同一时刻已有会重复响铃的闹钟，云端会拒绝并在结果中说明，此时向用户转述即可，不要重试。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "time": {
                    "type": "string",
                    "description": "触发时刻，24小时制 HH:mm，如 07:00、20:30",
                },
                "repeat_mask": {
                    "type": "integer",
                    "description": "周期位掩码，bit0=周一…bit6=周日；31=工作日 127=每天 96=周末 0=一次性(必带date)。不传默认 0",
                },
                "date": {
                    "type": "string",
                    "description": "一次性闹钟的触发日期 YYYY-MM-DD（repeat_mask=0 时必填；周期闹钟不要传）",
                },
                "label": {
                    "type": "string",
                    "description": "可选，话术关键词备注（如 起床、吃药）",
                },
            },
            "required": ["time"],
        },
    },
}

cancel_alarm_function_desc = {
    "type": "function",
    "function": {
        "name": "cancel_alarm",
        "description": (
            "取消/删除闹钟。至少提供一个匹配条件（time / repeat_mask / date 任一），"
            "尽量带上用户提到的信息："
            "'取消明早的闹钟' → time+date（明天）；"
            "'取消工作日七点的闹钟' → time=07:00 + repeat_mask=31；"
            "'把闹钟都关了'不要调此工具逐条删，先调 list_alarms 查询后再引导。"
            "匹配到多条时云端会返回全部闹钟，请向用户逐条确认。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "time": {
                    "type": "string",
                    "description": "可选，触发时刻 HH:mm",
                },
                "repeat_mask": {
                    "type": "integer",
                    "description": "可选，周期位掩码，" + _REPEAT_HINT,
                },
                "date": {
                    "type": "string",
                    "description": "可选，一次性闹钟日期 YYYY-MM-DD",
                },
            },
            "required": [],
        },
    },
}

list_alarms_function_desc = {
    "type": "function",
    "function": {
        "name": "list_alarms",
        "description": (
            "查询本设备当前全部闹钟。当用户问'我有哪些闹钟/闹钟是什么'时调用，"
            "把返回的闹钟列表用口语播报（带上重复规则：工作日/每天/周几/一次性日期）。"
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


def _format_alarms(alarms) -> str:
    """把云端返回的闹钟列表拼成紧凑文本（repeat 位序与五-A 定稿一致：bit0=周一）"""
    if not alarms:
        return "（当前没有闹钟）"
    names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    lines = []
    for a in alarms:
        repeat = a.get("repeatMask") or 0
        time_str = a.get("time")
        if repeat == 0:
            date = a.get("alarmDate")
            desc = f"{date}（一次性）" if date else "一次性（未指定日期）"
        elif repeat == 127:
            desc = "每天"
        elif repeat == 31:
            desc = "工作日"
        else:
            desc = "、".join(names[i] for i in range(7) if (repeat >> i) & 1)
        state = "" if (a.get("enabled") or 0) == 1 else "（已停用）"
        lines.append(f"- {desc} {time_str}{state}")
    return "\n".join(lines)


def _validate_time(time, action: str):
    if time is None:
        if action == "set":
            raise ValueError("闹钟时间不能为空")
        return None
    if not TIME_RE.match(str(time)):
        raise ValueError(f"time 格式应为 24 小时制 HH:mm，收到：{time}")
    return str(time)


def _validate_date(date, repeat_mask):
    if date is None:
        return None
    if not DATE_RE.match(str(date)):
        raise ValueError(f"date 格式应为 YYYY-MM-DD，收到：{date}")
    return str(date)


async def _call_cloud(conn, payload: dict) -> ActionResponse:
    """转发云端并转译结果；REQLLM 让 LLM 按角色口吻播报"""
    mac = getattr(conn, "device_id", None)
    if not mac:
        return ActionResponse(Action.REQLLM, "设备信息缺失，无法操作闹钟", None)
    try:
        data = await alarm_command(mac, payload)
    except Exception as e:
        # 业务错误（参数非法/设备不存在等）：交给 LLM 组织话术，工具链不断
        logger.bind(tag=TAG).warning(f"alarm_command failed mac={mac}: {e}")
        return ActionResponse(Action.REQLLM, f"闹钟操作失败：{e}", None)

    if not data:
        return ActionResponse(Action.REQLLM, "闹钟服务暂不可用，请稍后再试", None)

    status = data.get("status")
    message = data.get("message") or ""
    alarm_text = _format_alarms(data.get("alarms"))

    result = f"闹钟操作结果[{status}]：{message}\n当前闹钟列表：\n{alarm_text}\n" \
             "请用符合当前角色口吻的中文向用户播报；若为 conflict/ambiguous/not_found，" \
             "请说明原因并按列表引导用户（不要擅自重试或改参数）。"
    logger.bind(tag=TAG).info(f"alarm_command mac={mac} action={payload.get('action')} status={status}")
    return ActionResponse(Action.REQLLM, result, None)


@register_function("set_alarm", set_alarm_function_desc, ToolType.SYSTEM_CTL)
async def set_alarm(
    conn: "ConnectionHandler",
    time: str | None = None,
    repeat_mask: int | None = None,
    date: str | None = None,
    label: str | None = None,
):
    """设置闹钟：周期闹钟（repeat_mask>0）或一次性闹钟（repeat_mask=0 + date）"""
    try:
        t = _validate_time(time, "set")
        repeat = 0 if repeat_mask is None else int(repeat_mask)
        if repeat < 0 or repeat > 127:
            raise ValueError("repeat_mask 取值范围 0~127")
        d = _validate_date(date, repeat)
        payload = {"action": "set", "time": t, "repeatMask": repeat}
        if repeat == 0:
            if d is None:
                # 一次性闹钟缺日期：明确要求补参，而不是让云端兜底猜
                return ActionResponse(
                    Action.REQLLM,
                    "缺少 date 参数：一次性闹钟必须按对话上下文中的当前日期换算出具体日期（YYYY-MM-DD）"
                    "后重新调用 set_alarm，不要向用户追问日期（用户说的是相对时间，由你换算）",
                    None,
                )
            payload["alarmDate"] = d
        if label:
            payload["label"] = str(label)[:64]
        return await _call_cloud(conn, payload)
    except ValueError as e:
        return ActionResponse(Action.REQLLM, f"闹钟参数有误：{e}", None)


@register_function("cancel_alarm", cancel_alarm_function_desc, ToolType.SYSTEM_CTL)
async def cancel_alarm(
    conn: "ConnectionHandler",
    time: str | None = None,
    repeat_mask: int | None = None,
    date: str | None = None,
):
    """取消闹钟：time/repeat_mask/date 任意组合匹配，唯一命中才删除"""
    try:
        t = _validate_time(time, "cancel")
        d = _validate_date(date, None)
        payload = {"action": "cancel"}
        if t:
            payload["time"] = t
        if repeat_mask is not None:
            payload["repeatMask"] = int(repeat_mask)
        if d:
            payload["alarmDate"] = d
        if "time" not in payload and "repeatMask" not in payload and "alarmDate" not in payload:
            raise ValueError("至少提供 time / repeat_mask / date 之一")
        return await _call_cloud(conn, payload)
    except ValueError as e:
        return ActionResponse(Action.REQLLM, f"闹钟参数有误：{e}", None)


@register_function("list_alarms", list_alarms_function_desc, ToolType.SYSTEM_CTL)
async def list_alarms(conn: "ConnectionHandler"):
    """查询当前设备全部闹钟"""
    return await _call_cloud(conn, {"action": "list"})

