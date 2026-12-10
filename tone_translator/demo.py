"""示範模式：沒有 API 金鑰時，用簡單規則產生「假輸出」。

⚠ 這不是模型的輸出，只是為了讓網頁和流程在沒有金鑰時也能開發。
   示範輸出不得拿來當作報告結果。
"""
from . import strategies_v2
from .llm import RewritesHonorific, ToneDetection, Version

DEMO_LABEL = "示範，非模型輸出"

# 關鍵字規則：依序檢查，先符合的先用（順序很粗糙，只求能跑）
_KEYWORDS = [
    (5, ["沒辦法", "不行", "抱歉", "無法參加", "不能去", "下次吧"]),
    (1, ["快點", "趕快", "盡快", "什麼時候", "好了沒", "快回"]),
    (2, ["夠了", "你到底", "你根本", "為什麼老是", "太過分"]),
    (3, ["都不理我", "沒人在乎", "好像只有我", "都不回", "被忽略"]),
    (4, ["好煩", "受不了", "怎麼又", "爛透", "很爛"]),
]

# 明確的威脅或辱罵用字（示範用，只列幾個）
_ABUSE_WORDS = ["去死", "殺了", "打死", "白痴", "廢物", "滾開"]


def detect(text: str) -> ToneDetection:
    """用關鍵字猜語氣；都沒中就當中性。"""
    abuse = any(w in text for w in _ABUSE_WORDS)
    for tone, words in _KEYWORDS:
        if any(w in text for w in words):
            return ToneDetection(tone=tone, has_threat_or_abuse=abuse)
    return ToneDetection(tone=0, has_threat_or_abuse=abuse)


def classify_target(target: str) -> tuple[bool, str]:
    """示範用：用關鍵字猜「對象」是不是需要尊敬的人（有金鑰時是模型判斷，不用這個）。"""
    for k in strategies_v2.RESPECT_KEYWORDS:
        if k in target:
            return True, k
    return False, target.strip()[:10]


def rewrite(text: str, include_lively: bool, honorific: bool = False, target_type: str = "") -> RewritesHonorific:
    """不真的改寫，只在原句前後加上固定文字，並標明是示範。added_spans 一律為空。"""
    return RewritesHonorific(
        gentle=Version(text=f"【示範】不好意思，想跟你說：{text}", added_spans=[]),
        formal=Version(text=f"【示範】您好，關於此事：{text}", added_spans=[]),
        lively=Version(text=f"【示範】小小提醒～{text}" if include_lively else "", added_spans=[]),
        honorific_mode=honorific,
        target_type=target_type,
    )


def lively(text: str) -> Version:
    """示範用：按需產生的活潑版。"""
    return Version(text=f"【示範】小小提醒～{text}", added_spans=[])
