"""語氣類別、改寫策略與提示詞。

注意：「每種語氣用什麼策略」是我們的設計假設，不是已證實的結論，
報告裡要用「策略式 vs 直接式」的並排比較來檢視它。
"""

# 6 類互斥語氣（代號 9「無法判斷」只用在標註，不參與模型判斷）
TONES = {
    0: "中性",
    1: "催促",
    2: "生氣",
    3: "委屈",
    4: "抱怨",
    5: "拒絕",
}

# 每種語氣的改寫策略（CLAUDE.md 第 2 節）
STRATEGIES = {
    0: "只微調措辭，不要過度改寫。",
    1: "說明為什麼需要，給明確的時間點（只能用原句或使用者提供的時間），把質問改成請求。",
    2: "先降溫，說明具體事件與期望，不攻擊對方的人。",
    3: "用「我」說出感受，再具體說出期待。",
    4: "把對象從人轉到事情，並加上可行的建議。",
    5: "先感謝，清楚說不，必要時給替代方案。",
}

# 對象若包含這些字，視為老師或主管（生氣 + 這類對象時不產生幽默版）
AUTHORITY_KEYWORDS = ["老師", "教授", "助教", "主管", "老闆", "上司", "經理", "長官", "主任"]

# ---- 提示詞 ----

# 所有改寫共用的規則（CLAUDE.md 第 3 節）
COMMON_RULES = """規則：
1. 必須保留原句的訴求與立場：拒絕不能變成含糊的答應，催促不能消失。
2. 不得新增原句與使用者資料裡沒有的人名、時間、數字或理由。
3. 每個版本一到兩句，使用繁體中文。
4. 只輸出 JSON，不要任何解釋。"""

DETECT_SYSTEM = """你是語氣分類器。只根據「句子本身」判斷語氣，不要推測情境。
語氣只能選一類：
0 中性：陳述或詢問，沒有明顯情緒或要求
1 催促：希望對方加快或盡快回應
2 生氣：明確的憤怒或指責
3 委屈：覺得被忽略，帶失落
4 抱怨：對事情或狀況不滿，不一定針對某人
5 拒絕：想推掉邀約或請求
另外判斷 has_threat_or_abuse：句子是否含有明確的威脅或辱罵（true/false）。
只輸出 JSON。"""


def build_rewrite_system(tone: int, include_humor: bool) -> str:
    """策略式改寫：依語氣帶入對應策略。"""
    humor = (
        "humor（幽默版）：輕鬆有點幽默，但不能嘲諷對方，也不能改變訴求。"
        if include_humor
        else "humor 請輸出空字串。"
    )
    return f"""你是訊息改寫助手。原句語氣被判斷為「{TONES[tone]}」。
改寫策略：{STRATEGIES[tone]}
請產生三個版本：
gentle（溫和版）：語氣柔和、體貼。
formal（正式版）：用語正式、有禮。
{humor}

{COMMON_RULES}"""


def build_direct_system(include_humor: bool = True) -> str:
    """直接式改寫（對照組）：只要求改禮貌，不判斷語氣、不帶策略。"""
    # 幽默版的說明與策略式相同，這樣兩種方法「只差有沒有語氣與策略」
    humor = (
        "humor（幽默版）：輕鬆有點幽默，但不能嘲諷對方，也不能改變訴求。"
        if include_humor
        else "humor 請輸出空字串。"
    )
    return f"""你是訊息改寫助手。請把使用者的訊息改寫成禮貌、溫和的說法。
請產生三個版本：
gentle（溫和版）：語氣柔和、體貼。
formal（正式版）：用語正式、有禮。
{humor}

{COMMON_RULES}"""


def build_user_input(text: str, target: str, relation: str, situation: str, goal: str) -> str:
    """把原句與使用者填的情境組成給模型的輸入（空欄位不放進去）。"""
    lines = [f"原句：{text}"]
    for label, value in [("對象", target), ("關係", relation), ("情境", situation), ("想達成的目標", goal)]:
        if value.strip():
            lines.append(f"{label}：{value.strip()}")
    return "\n".join(lines)
