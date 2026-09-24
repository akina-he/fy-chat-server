"""阈值过滤规则层（方案模块2：纯规则、零 LLM；语气词/寒暄/长度/敏感词红线）"""
import logging
import re
from typing import List, Tuple

log = logging.getLogger(__name__)

# 寒暄/语气词命中即视为无记忆价值（长度阈值兜底，双条件避免误杀）
CHATTER_WORDS = (
    "嗯", "哦", "噢", "啊", "好的", "好吧", "嗯嗯", "哦哦", "谢谢", "不客气",
    "你好", "您好", "再见", "拜拜", "哈哈", "嘿嘿", "嘻嘻", "嗯呐", "好耶",
    "是吗", "真的吗", "是的", "不是", "对", "不对", "ok", "OK", "嗯呢",
)

MIN_CONTENT_LEN = 4  # 有效消息最小长度（字符），低于且命中寒暄即丢弃

# 未成年人红线（方案建议1红线清单 + 6.5 合规）：命中即整条丢弃并告警
# 2026-09-23 实测调优：泛指放行、专名拦截（云上冒烟发现"上幼儿园中班""住在北京"被误杀）：
#   - 学校：只拦"具体校名"（第X/实验/附属/外国语等专名信号，或"XX学校叫XX"句式）；
#     泛指"上幼儿园中班/上小学"是年龄等价信息，放行
#   - 住址：只拦细粒度（小区/号楼/单元/街道/村巷等）；城市级"住在北京"是合法事实（所在地），放行
SENSITIVE_PATTERNS = [
    re.compile(r"1[3-9]\d{9}"),                    # 手机号
    re.compile(r"(身份证|护照号|银行卡)"),
    # 具体校名：专名信号 + 校型词（"实验二小/外国语学校/师范大学附属幼儿园"…）
    re.compile(r"(第\d{1,3}|实验|附属|附小|附中|外国语|双语|师范|中心|育才|育英|希望|蓝天)[\u4e00-\u9fa5]{0,4}(小学|中学|幼儿园|学校)"),
    # 点名校名句式："他在阳光小学读书"侧漏风险由 LLM 抽取层兜底，此处拦显式点名的"叫/名叫"
    re.compile(r"(学校|小学|中学|幼儿园)[^\s，。]{0,4}(叫|名叫|名字是)"),
    # 细粒度住址（城市级放行）
    re.compile(r"(住址|家庭住址|家庭地址|门牌|小区|村|巷|弄|街道|[\u4e00-\u9fa5]{1,8}路\d+号|\d+\s*号楼|\d+\s*号院|\d+\s*单元|\d+\s*栋)"),
]


def clean_messages(messages: List[dict]) -> Tuple[List[dict], List[str]]:
    """返回 (清洗后消息列表, 丢弃原因日志)。红线命中整条丢弃；寒暄+超短丢弃。"""
    kept, reasons = [], []
    for m in messages:
        role = m.get("role", "")
        content = (m.get("content") or "").strip()
        if not content:
            reasons.append(f"[空消息] role={role}")
            continue
        if any(p.search(content) for p in SENSITIVE_PATTERNS):
            reasons.append(f"[红线丢弃] role={role} content={content[:30]}…")
            log.warning("[红线过滤] 命中敏感词，整条不入库：%s…", content[:30])
            continue
        if len(content) < MIN_CONTENT_LEN and any(w in content for w in CHATTER_WORDS):
            reasons.append(f"[寒暄丢弃] {content[:20]}")
            continue
        kept.append({"role": role, "content": content})
    if reasons:
        log.info("[阈值过滤] %s 条入参，保留 %s 条；丢弃明细：%s",
                 len(messages), len(kept), "；".join(reasons[:10]))
    return kept, reasons

