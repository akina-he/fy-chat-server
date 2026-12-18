# -*- coding: utf-8 -*-
"""设备预存 GIF 推送（厂商资源包：设备端预存 50 张图/动图）

分工约定：
- 20 张设备本地触发（电量低/我在听等设备状态图），不经云端；
- 30 张云端触发（天气/节日等场景图），聊天时由服务端经 WS 下发 gif_id。

协议（WS 下行文本消息）：
{"type":"gif","gif_id":"09_03","session_id":"..."}

触发链路（LLM 驱动）：
1. config.yaml `gif.catalog` 配置 gif_id → 场景描述（即设备预存的云端可触发资源清单）；
2. 服务端把目录注入系统提示词，要求 LLM 在回复中输出 [gif:09_03] 标记；
3. 流式回复经 GifStreamFilter 解析：标记剥离后送 TTS，gif_id 即时下发设备。

设备端对未知 gif_id 静默忽略，向前兼容。
"""

import json
import os
import re
import time
from typing import TYPE_CHECKING

import yaml

if TYPE_CHECKING:
    from core.connection import ConnectionHandler

TAG = __name__

# [gif:09_03] / [gif:06-01] 标记（gif_id 兼容 NN_MM 与 NN-MM 两种编号约定：
# 映射表《大美美_GIF编号映射表_1108.yaml》起改用连字符 NN-MM，字符类必须包含 "-"，
# 否则标记剥不干净会被 TTS 念出来，用户听到 "GIF" 谐音）
GIF_TAG_RE = re.compile(r"\[gif:([0-9A-Za-z_-]{1,16})\]")
# 未闭合的标记前缀（流式边界/异常残留），flush 时兜底剥离，防止念进 TTS
GIF_PARTIAL_RE = re.compile(r"\[gif:[0-9A-Za-z_-]{0,16}$")
# 系统提示词中的幂等标记，防止重复注入
GIF_PROMPT_MARKER = "[GIF_CATALOG]"
# 单个标记最长长度（含括号），流式缓冲区回退上限
_MAX_TAG_LEN = 24

_PROMPT_TEMPLATE = (
    "[GIF_CATALOG]\n"
    "设备支持随回复展示预存动图。可用动图清单（gif_id: 场景说明）：\n"
    "{catalog_lines}\n"
    "使用规则：\n"
    "1. 仅当回复内容与某个场景明确相关时，在回复开头输出对应标记，格式如 [gif:09_03]；\n"
    "2. 每轮回复最多输出 1 个标记，宁可不用也不要乱用；\n"
    "3. 标记必须严格遵守上述格式，不要向用户提及标记本身。"
)


def get_gif_config(conn: "ConnectionHandler") -> dict:
    """读取 gif 配置段（全局级）

    热加载：优先热读运行目录的 config.yaml（data/.config.yaml 同名键覆盖），
    带 TTL 缓存降低 IO；读不到时回退连接启动时的快照 conn.config。
    改完配置文件后约 GIF_CONF_TTL 秒内新对话生效，无需重启服务。
    """
    hot = _load_gif_config_from_file()
    if hot is not None:
        return hot
    gif_conf = conn.config.get("gif") or {}
    return gif_conf if isinstance(gif_conf, dict) else {}


# 热加载缓存（进程内共享）；TTL 内重复调用不触发磁盘 IO
_GIF_CONF_CACHE = {"data": None, "ts": 0.0}
GIF_CONF_TTL = 10  # 秒


def _get_project_dir():
    # core/utils/gif_utils.py -> 项目根目录
    return os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )


def _load_gif_config_from_file():
    """热读 config.yaml 与 data/.config.yaml 的 gif 段（后者优先覆盖）

    返回 None 表示文件里没有 gif 段（调用方回退启动时快照），
    解析异常也回 None（不阻断正常对话，fail-open）。
    """
    now = time.time()
    if _GIF_CONF_CACHE["data"] is not None and now - _GIF_CONF_CACHE["ts"] < GIF_CONF_TTL:
        return _GIF_CONF_CACHE["data"]
    merged = None
    try:
        import copy

        base_dir = _get_project_dir()
        for path in (
            os.path.join(base_dir, "config.yaml"),
            os.path.join(base_dir, "data", ".config.yaml"),
        ):
            if not os.path.exists(path):
                continue
            with open(path, "r", encoding="utf-8") as f:
                section = (yaml.safe_load(f) or {}).get("gif")
            if not isinstance(section, dict):
                continue
            if merged is None:
                merged = copy.deepcopy(section)
            else:
                # 深合并：catalog 按条目合并（运维可只覆盖单条描述，不必抄全量目录），
                # 其余顶层键（如 enabled）直接覆盖
                hot_cat = section.get("catalog")
                if isinstance(hot_cat, dict) and isinstance(merged.get("catalog"), dict):
                    merged["catalog"] = {**merged["catalog"], **hot_cat}
                    merged.update(
                        {k: v for k, v in section.items() if k != "catalog"}
                    )
                else:
                    merged.update(section)
    except Exception:
        merged = None
    _GIF_CONF_CACHE["data"] = merged
    _GIF_CONF_CACHE["ts"] = now
    return merged


def build_gif_prompt_section(conn: "ConnectionHandler"):
    """按目录构造注入系统提示词的指令段；未启用/目录为空返回 None"""
    gif_conf = get_gif_config(conn)
    if not gif_conf.get("enabled", False):
        return None
    catalog = gif_conf.get("catalog") or {}
    if not isinstance(catalog, dict) or not catalog:
        return None
    catalog_lines = "\n".join(
        f"- {gif_id}: {desc}" for gif_id, desc in catalog.items()
    )
    return _PROMPT_TEMPLATE.format(catalog_lines=catalog_lines)


def get_gif_ids(text: str):
    """提取文本中的全部 gif_id（去重保序）"""
    if not text:
        return []
    return list(dict.fromkeys(GIF_TAG_RE.findall(text)))


def inject_gif_prompt(prompt: str, section: str) -> str:
    """把 gif 指令段注入系统提示词的"稳定前缀区"

    前缀缓存原理：LLM 服务商按最长公共前缀命中缓存，静态内容必须排在动态内容之前。
    agent-base-prompt.txt 中 <context> 块（日期/天气/定位）是动态内容且位于末段，
    因此 gif 目录插在 <context> 之前，可使「模板+人设+规则+gif目录」整段跨连接稳定，
    每次仅尾部 <context> 短段破坏缓存。无 <context> 标记时退化为末尾追加。
    """
    if not prompt:
        return section
    idx = prompt.find("<context>")
    if idx > 0:
        return f"{prompt[:idx].rstrip()}\n\n{section}\n\n{prompt[idx:]}"
    return f"{prompt}\n\n{section}"


async def send_gif_message(conn: "ConnectionHandler", gif_id: str):
    """下发 gif 展示消息（协议：{"type":"gif","gif_id":...}）"""
    if not gif_id:
        return
    try:
        message = {
            "type": "gif",
            "gif_id": gif_id,
            "session_id": conn.session_id,
        }
        await conn.websocket.send(json.dumps(message))
        conn.logger.bind(tag=TAG).info(f"已下发gif消息 gif_id={gif_id}")
    except Exception as e:
        conn.logger.bind(tag=TAG).warning(f"发送gif消息失败 gif_id={gif_id}: {e}")


def _partial_tag_len(buf: str) -> int:
    """计算缓冲区尾部可能是未完整标记前缀的长度（需回退持有，等后续分片拼齐）"""
    last = buf.rfind("[")
    if last < 0:
        return 0
    candidate = buf[last:]
    # 超长或已含 ']' 仍不构成完整标记 → 不会是合法标记，放行
    if len(candidate) > _MAX_TAG_LEN or "]" in candidate:
        return 0
    # 形如 "[", "[g", "[gi", "[gif", "[gif:", "[gif:09", "[gif:06-" 的前缀都持有等待
    if re.fullmatch(r"\[(g(i(f(:[0-9A-Za-z_-]*)?)?)?)?", candidate):
        return len(candidate)
    return 0


class GifStreamFilter:
    """LLM 流式回复的 gif 标记解析器：剥离标记、收集 gif_id、处理分片边界

    用法：每个 LLM 回复流新建一个实例，逐 chunk 调 feed() 得到可送 TTS 的文本，
    流结束时调 flush() 取出残留文本。
    """

    def __init__(self):
        self._buf = ""
        self.gif_ids = []  # 本轮回复已出现的 gif_id（去重保序）

    def feed(self, text) -> str:
        """输入流式分片，返回剥离 gif 标记后可送 TTS 的文本"""
        if not text:
            return ""
        self._buf += text
        visible = []
        while True:
            m = GIF_TAG_RE.search(self._buf)
            if m:
                visible.append(self._buf[: m.start()])
                gif_id = m.group(1)
                if gif_id not in self.gif_ids:
                    self.gif_ids.append(gif_id)
                self._buf = self._buf[m.end() :]
                continue
            hold = _partial_tag_len(self._buf)
            if hold:
                visible.append(self._buf[: -hold])
                self._buf = self._buf[-hold:]
            else:
                visible.append(self._buf)
                self._buf = ""
            break
        return "".join(visible)

    def flush(self) -> str:
        """流结束，取出缓冲区残留（含未闭合标记的兜底剥离）"""
        rest = self._buf
        self._buf = ""
        return GIF_PARTIAL_RE.sub("", rest)

