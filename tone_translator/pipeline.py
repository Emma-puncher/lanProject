"""主流程：判斷語氣 → 依策略改寫 → 套用安全規則。

兩個入口：
- translate()：完整流程（判斷語氣 + 策略式改寫），網頁用這個，提示詞是 v2（strategies_v2.py）
- direct_rewrite()：直接要求改禮貌（對照組），提示詞是凍結的 v1（strategies.py）
"""
import re
from dataclasses import dataclass, field

from . import config, demo, llm, safety, strategies, strategies_v2


@dataclass
class Result:
    """一次翻譯的結果。"""

    text: str                              # 原句
    tone: int | None = None                # 語氣代號；直接式改寫沒有
    tone_name: str | None = None
    # {"gentle": {"text":..., "added_spans":[...]}, "formal": ..., "lively": ...}
    versions: dict = field(default_factory=dict)
    has_threat_or_abuse: bool = False      # 語氣判斷階段偵測到明確威脅或辱罵
    honorific_mode: bool | None = None     # 敬語模式（對象需要尊敬）；None = 這個階段還沒判斷
    honorific_source: str = ""             # "model"（模型判斷）／"override"（使用者手動指定）／"default"（沒填對象，預設關）
    target_type: str = ""                  # 偵測到的對象類型，例如「老師」
    lively_withheld: bool = False          # 生氣＋需要尊敬的對象：預設不產生活潑版（可按需產生）
    ignored_feedback: str = ""             # 重新生成時，模型說明「忽略了回饋的哪一部分」
    unchanged: bool = False                # 重新生成後文字仍與目前文字相同（重試一次也一樣）
    retried: bool = False                  # 重新生成時是否因為「文字相同」自動重試過
    filtered_spans: int = 0                # 被「規則過濾」丟掉的 added_spans 數量（原句／欄位內容、或只有客套詞）
    dropped_spans: int = 0                 # 模型標的 added_spans 中，不是 text 子字串而被丟棄的數量
    lively_reminder: str = ""              # 活潑版卡片上要附的一行提醒（生氣＋需尊敬對象，且活潑版真的產生時）
    relationship: str = "unspecified"      # 使用者選的關係三級（只在敬語模式開時改變規則）
    category: str | None = None            # 偵測類別：六類之一或 positive／chat／low／other
    rewritable: bool = True                # False = 不需要改寫（四個新類別，或自傷訊號）
    self_harm_signal: bool = False         # 自傷或痛苦訊號（Gemini 判斷與本機關鍵字取聯集）；為真時只顯示固定訊息
    safety_message: str = ""               # 自傷訊號時要顯示的固定訊息
    reply: str = ""                        # 不需改寫的類別：簡短回應
    reply_source: str = ""                 # "model"（Gemini）／"fixed"（固定備援句）
    prompt_version: str = "v2"
    notices: list = field(default_factory=list)   # 要顯示給使用者的提示
    demo: bool = False                     # True = 示範模式的假輸出


LIVELY_REMINDER = ("提醒：這是在「生氣＋需要尊敬的對象」的情境下，應你的要求才產生的活潑版。"
                   "語氣比較輕鬆，對長輩或上位者可能顯得不夠慎重，送出前請再想一想。")


LIVELY_CLOSE_REMINDER = "這是對需要尊敬的對象說的生氣訊息，建議送出前再確認語氣。"   # 關係「很熟」時直接產生活潑版，附這行


def _check_relationship(relationship: str) -> str:
    if relationship not in strategies_v2.RELATIONSHIPS:
        raise ValueError(f"不存在的關係：{relationship}")
    return relationship


def _relation_text(relation: str, relationship: str) -> str:
    """輸入給模型的「關係：…」那一行：舊腳本的自由文字優先；網頁只有三級，未指定就不放這一行。"""
    return relation.strip() or strategies_v2.RELATION_LABELS[relationship]


def _check_text(text: str) -> str:
    text = text.strip()
    if not text:
        raise ValueError("請輸入要翻譯的訊息")
    return text


def clean_spans(text: str, spans: list) -> tuple[list, int]:
    """只保留「是 text 子字串」的 added_spans；其餘丟棄並回傳丟棄數量。

    注意：added_spans 是模型自己的判斷，這裡只檢查「片段真的出現在文字裡」，
    不檢查模型有沒有漏標、錯標，所以不能當作可靠的新增內容偵測。
    """
    kept, dropped = [], 0
    for s in spans:
        if isinstance(s, str) and s and s in text:
            if s not in kept:
                kept.append(s)
        else:
            dropped += 1
    return kept, dropped


# ---- added_spans 的規則過濾（後處理，不改提示詞）----
# added_spans 是模型自評，常把「使用者自己填的內容」或「客套話」也標成新增。程式端再做兩條規則：
#   (a) 片段若是原句或使用者欄位內容的子字串 → 丟棄（那不是新增的）
#   (b) 片段去掉稱呼、致謝、致歉打擾、問候等客套詞後若沒有剩餘內容 → 丟棄
# 這只能擋掉上面兩種情況；模型漏標的新增內容，這裡完全抓不到。
_TITLES = "老師|教授|導師|助教|學長|學姐|主管|老闆|長官|前輩|專家|長輩|客戶|組員|同事|同學|主任|經理"
_COURTESY = [
    # 致謝（可帶對象與常見的致謝內容，例如「謝謝學長邀請」「感謝您的協助」）
    r"(?:非常|真的|十分|很)?(?:謝謝|感謝|多謝)(?:你們|大家|你|您|" + _TITLES + r")?(?:的)?"
    r"(?:邀請|邀約|幫忙|協助|回覆|指教|撥冗|配合|理解|耐心|時間|說明|費心)?",
    # 致歉打擾
    r"(?:非常|真的|很)?(?:不好意思|抱歉|對不起|打擾(?:您|你|了)?|叨擾|麻煩(?:您了|你了|您|你)?|勞煩|勞駕)",
    # 問候與稱呼
    r"(?:" + _TITLES + r")?(?:您好|你好)|(?:" + _TITLES + r")好|哈囉|嗨",
    r"(?:" + _TITLES + r")",
    # 標點、語助詞、表情符號
    r"[，。！？、：；~～…\s喔啦囉欸耶呢吧嗎了\U0001F300-\U0001FAFF\u2600-\u27BF]",
]


def _strip_courtesy(span: str) -> str:
    """去掉稱呼、致謝、致歉打擾、問候、標點與語助詞後剩下的字。"""
    for pat in _COURTESY:
        span = re.sub(pat, "", span)
    return span


def filter_spans(spans: list, context: list) -> tuple[list, int]:
    """規則過濾 added_spans，回傳（保留的片段, 被過濾的數量）。context = 原句與使用者欄位的內容。"""
    kept, filtered = [], 0
    for s in spans:
        if any(s in c for c in context if c):   # (a) 是原句或欄位內容的一部分
            filtered += 1
        elif not _strip_courtesy(s).strip():    # (b) 只有客套詞
            filtered += 1
        else:
            kept.append(s)
    return kept, filtered


def detect_tone(text: str) -> Result:
    """第一步：只判斷語氣（只看句子本身）。網頁拆成兩次請求時，這是第一次。"""
    text = _check_text(text)
    use_demo = config.is_demo_mode()
    result = Result(text=text, demo=use_demo)
    if use_demo:
        result.notices.append(f"目前是{demo.DEMO_LABEL}")
        detection = demo.detect(text)
    else:
        detection = llm.generate(strategies_v2.DETECT_SYSTEM, f"句子：{text}", llm.ToneDetection)
    if detection.tone not in strategies_v2.TONES:
        raise ValueError(f"模型回傳了不存在的語氣代號：{detection.tone}")
    result.tone = detection.tone
    result.tone_name = strategies_v2.TONES[detection.tone]
    result.has_threat_or_abuse = detection.has_threat_or_abuse
    if detection.has_threat_or_abuse:
        # 明確的威脅或辱罵：不改寫成客氣說法，直接提示
        result.notices.append("這句話含有明確的威脅或辱罵，不建議包裝成客氣的說法，請先冷靜或重新思考要說什麼。")
    return result


def _safety_stop(result: "Result", *texts: str, flag: bool = False) -> bool:
    """自傷訊號檢查（優先於所有流程）：旗標為真，或本機關鍵字命中，就只留固定訊息、不產生任何內容。"""
    if flag or any(safety.has_self_harm_keyword(t) for t in texts if t):
        result.self_harm_signal, result.rewritable = True, False
        result.safety_message = safety.SAFETY_MESSAGE
        result.versions, result.notices = {}, []
        return True
    return False


def detect_category(text: str) -> Result:
    """網頁用的第一步：偵測類別（六類＋positive／chat／low／other）與兩個安全旗標。只看句子本身。

    自傷訊號優先：本機關鍵字命中就直接結束，連 Gemini 也不呼叫；沒命中才呼叫 Gemini，
    它回傳 self_harm_signal 為真時同樣只顯示固定訊息（兩者取聯集）。
    """
    text = _check_text(text)
    use_demo = config.is_demo_mode()
    result = Result(text=text, demo=use_demo)
    if _safety_stop(result, text):
        result.category = "other"
        return result
    if use_demo:
        result.notices.append(f"目前是{demo.DEMO_LABEL}")
        d = demo.detect_category(text)
    else:
        d = llm.generate(strategies_v2.DETECT_CATEGORY_SYSTEM, f"句子：{text}", llm.CategoryDetection)
    result.category = d.category
    result.has_threat_or_abuse = d.has_threat_or_abuse
    if _safety_stop(result, flag=d.self_harm_signal):
        result.notices = []
        return result
    if d.category in strategies_v2.CATEGORY_TO_TONE:
        result.tone = strategies_v2.CATEGORY_TO_TONE[d.category]
        result.tone_name = strategies_v2.TONES[result.tone]
    else:
        result.rewritable = False
        result.tone_name = strategies_v2.CATEGORY_NAMES[d.category]
    if d.has_threat_or_abuse:
        result.notices.append("這句話含有明確的威脅或辱罵，不建議包裝成客氣的說法，請先冷靜或重新思考要說什麼。")
    return result


def reply_text(text: str, category: str, self_harm_signal: bool = False) -> Result:
    """不需要改寫的類別（positive／chat／low／other）：產生 1–2 句簡短回應。

    low 與 other 只用固定句、不呼叫 Gemini；positive、chat 呼叫 Gemini，失敗、429、逾時：改用固定句並附說明。
    """
    text = _check_text(text)
    if category not in strategies_v2.NON_REWRITE_CATEGORIES:
        raise ValueError(f"這個類別不產生回應：{category}")
    use_demo = config.is_demo_mode()
    result = Result(text=text, category=category, rewritable=False, demo=use_demo, tone_name=strategies_v2.CATEGORY_NAMES[category])
    if _safety_stop(result, text, flag=self_harm_signal):
        return result
    fixed = strategies_v2.FIXED_REPLIES[category]
    result.reply, result.reply_source = fixed, "fixed"
    if use_demo:
        result.notices.append(f"目前是{demo.DEMO_LABEL}（回應是固定句）")
        return result
    if category not in strategies_v2.GEMINI_REPLY_CATEGORIES:     # low、other：固定句
        return result
    try:
        out = llm.generate(strategies_v2.build_reply_system(category), strategies_v2.build_reply_user(text), llm.ReplyOut)
        if out.text.strip():
            result.reply, result.reply_source = out.text.strip(), "model"
    except llm.QuotaExceeded as e:
        result.notices.append(f"Gemini 的使用額度暫時用完了，先用固定回應。（{e}）")
    except llm.CallTimeout:
        result.notices.append("等了 60 秒 Gemini 還是沒有回應，先用固定回應。")
    except Exception as e:  # 連線、格式錯誤等
        result.notices.append(f"回應服務暫時出了問題（{type(e).__name__}），先用固定回應。")
    return result


def rewrite_text(text: str, tone: int, target: str = "", relation: str = "", situation: str = "",
                 goal: str = "", has_threat_or_abuse: bool = False, honorific_override: bool | None = None,
                 relationship: str = "unspecified", self_harm_signal: bool = False) -> Result:
    """第二步：依（第一步判斷出的）語氣改寫。對象與情境只用在這一步。

    敬語模式：
    - 使用者手動指定（honorific_override）→ 照使用者的；
    - 沒填對象 → 預設關（不需要問模型）；
    - 其他情況 → 由模型根據「對象」欄位判斷，並回傳 honorific_mode 與 target_type。
    生氣＋敬語模式開：預設不產生活潑版（lively_withheld），要用 lively_text() 按需產生。
    """
    text = _check_text(text)
    relationship = _check_relationship(relationship)
    relation = _relation_text(relation, relationship)
    if tone not in strategies_v2.TONES:
        raise ValueError(f"不存在的語氣代號：{tone}")
    use_demo = config.is_demo_mode()
    result = Result(text=text, tone=tone, tone_name=strategies_v2.TONES[tone], demo=use_demo,
                    has_threat_or_abuse=has_threat_or_abuse, relationship=relationship)
    if use_demo:
        result.notices.append(f"目前是{demo.DEMO_LABEL}")
    if _safety_stop(result, text, target, situation, goal, flag=self_harm_signal):
        return result
    if has_threat_or_abuse:  # 伺服器端再擋一次，不依賴前端
        result.notices.append("這句話含有明確的威脅或辱罵，不建議包裝成客氣的說法，請先冷靜或重新思考要說什麼。")
        return result

    # 敬語模式：已確定（True／False）或交給模型（None）
    if honorific_override is not None:
        known, source = honorific_override, "override"
    elif not target.strip():
        known, source = False, "default"
    else:
        known, source = None, "model"
    # 生氣＋需尊敬對象：預設不產生活潑版；關係「很熟」例外，直接產生並附提醒
    hide_lively = tone == 2 and relationship != "close"
    include_lively = not (hide_lively and known is True)   # 已確定要擋活潑版就不用請模型產生

    if use_demo:
        if known is None:
            known, target_type = demo.classify_target(target)
            include_lively = not (hide_lively and known)
        else:
            target_type = demo.classify_target(target)[1] if target.strip() else ""
        rewrites = demo.rewrite(text, include_lively, known, target_type)
    else:
        system = strategies_v2.build_rewrite_system(tone, include_lively, known, relationship)
        user_input = strategies_v2.build_user_input(text, target, relation, situation, goal)
        rewrites = llm.generate(system, user_input, llm.RewritesHonorific)

    honorific = known if known is not None else rewrites.honorific_mode
    result.honorific_mode, result.honorific_source = honorific, source
    result.target_type = rewrites.target_type.strip() if target.strip() else ""
    # 生氣＋需要尊敬的對象：不顯示活潑版（即使模型產生了也丟掉），只提示原因
    if tone == 2 and honorific and relationship != "close":
        include_lively = False
        result.lively_withheld = True
        who = f"（{result.target_type}）" if result.target_type else ""
        result.notices.append(f"語氣是生氣、對象是需要尊敬的人{who}，所以預設不提供活潑版。")
    elif tone == 2 and honorific:                        # 關係很熟：直接產生活潑版，卡片附提醒
        result.lively_reminder = LIVELY_CLOSE_REMINDER
    stats = {"filtered": 0}
    result.versions, result.dropped_spans = _to_versions(rewrites, include_lively, [text, target, relation, situation, goal], stats)
    result.filtered_spans = stats["filtered"]
    return result


def lively_text(text: str, tone: int, target: str = "", relation: str = "", situation: str = "", goal: str = "",
                honorific_mode: bool = False, has_threat_or_abuse: bool = False, relationship: str = "unspecified",
                self_harm_signal: bool = False) -> Result:
    """按需產生「只有活潑版」：使用者按下按鈕才會呼叫。結果附一行提醒。威脅或辱罵一樣不改寫。"""
    text = _check_text(text)
    relationship = _check_relationship(relationship)
    relation = _relation_text(relation, relationship)
    if tone not in strategies_v2.TONES:
        raise ValueError(f"不存在的語氣代號：{tone}")
    use_demo = config.is_demo_mode()
    result = Result(text=text, tone=tone, tone_name=strategies_v2.TONES[tone], demo=use_demo,
                    has_threat_or_abuse=has_threat_or_abuse, honorific_mode=honorific_mode, relationship=relationship)
    if _safety_stop(result, text, target, situation, goal, flag=self_harm_signal):
        return result
    if use_demo:
        result.notices.append(f"目前是{demo.DEMO_LABEL}")
    if has_threat_or_abuse:
        result.notices.append("這句話含有明確的威脅或辱罵，不建議包裝成客氣的說法，請先冷靜或重新思考要說什麼。")
        return result
    if use_demo:
        v = demo.lively(text)
    else:
        system = strategies_v2.build_lively_system(tone, honorific_mode, relationship)
        v = llm.generate(system, strategies_v2.build_user_input(text, target, relation, situation, goal), llm.Version)
    spans, dropped = clean_spans(v.text, v.added_spans)
    spans, result.filtered_spans = filter_spans(spans, [text, target, relation, situation, goal])
    result.versions = {"lively": {"text": v.text, "added_spans": spans}}
    result.dropped_spans = dropped
    result.notices.append(LIVELY_REMINDER)
    return result


def translate(text: str, target: str = "", relation: str = "", situation: str = "", goal: str = "",
              honorific_override: bool | None = None, relationship: str = "unspecified") -> Result:
    """完整流程（一次做完兩步）。語氣只看句子本身；對象與情境只用在改寫階段。"""
    detected = detect_category(text)
    if detected.has_threat_or_abuse or not detected.rewritable:     # 威脅／辱罵、不需改寫的類別、自傷訊號：不改寫
        return detected
    rewritten = rewrite_text(text, detected.tone, target, relation, situation, goal, honorific_override=honorific_override,
                             relationship=relationship)
    # 合併提示：判斷階段的提示在前；示範提示只留一則
    rewritten.notices = detected.notices + [n for n in rewritten.notices if n not in detected.notices]
    return rewritten


def direct_rewrite(text: str, target: str = "", relation: str = "", situation: str = "", goal: str = "") -> Result:
    """對照組：不判斷語氣，直接要求改禮貌（同模型、同輸入，只差提示詞）。用凍結的 v1 提示詞。"""
    text = _check_text(text)
    use_demo = config.is_demo_mode()
    result = Result(text=text, demo=use_demo, prompt_version="v1")
    if use_demo:
        result.notices.append(f"目前是{demo.DEMO_LABEL}")
        rewrites = demo.rewrite(text, False)
        result.versions, result.dropped_spans = _to_versions(rewrites, False)
        return result
    system = strategies.build_direct_system(include_humor=False)
    v1 = llm.generate(system, strategies.build_user_input(text, target, relation, situation, goal), llm.Rewrites)
    # v1 沒有 added_spans，統一成同樣的結構
    result.versions = {"gentle": {"text": v1.gentle, "added_spans": []}, "formal": {"text": v1.formal, "added_spans": []}}
    return result


def _to_versions(rewrites: llm.RewritesV2, include_lively: bool, context: list | None = None,
                 stats: dict | None = None) -> tuple[dict, int]:
    """整理成 {版本: {"text", "added_spans"}}，並丟棄不是 text 子字串的 added_spans。

    有給 context（原句與使用者欄位）時，再用 filter_spans 做規則過濾，過濾數量加到 stats["filtered"]。
    """
    versions, dropped_total = {}, 0
    for key in ("gentle", "formal", "lively"):
        if key == "lively" and not include_lively:
            continue
        v = getattr(rewrites, key)
        spans, dropped = clean_spans(v.text, v.added_spans)
        if context is not None:
            spans, filtered = filter_spans(spans, context)
            if stats is not None:
                stats["filtered"] = stats.get("filtered", 0) + filtered
        versions[key] = {"text": v.text, "added_spans": spans}
        dropped_total += dropped
    return versions, dropped_total


def _same_text(a: str, b: str) -> bool:
    """去除標點、空白、表情符號後比較兩段文字是否相同。"""
    norm = lambda t: re.sub(r"[\W_]+", "", t)  # noqa: E731
    return norm(a) == norm(b)


def regenerate_text(text: str, tone: int, version: str, current_text: str, target: str = "", relation: str = "",
                    situation: str = "", goal: str = "", honorific_mode: bool = False, feedback_options: list | None = None,
                    feedback_text: str = "", previous_texts: list | None = None, has_threat_or_abuse: bool = False,
                    relationship: str = "unspecified", self_harm_signal: bool = False) -> Result:
    """只重新生成一張卡片（一個版本）。不重新判斷語氣，語氣與敬語模式沿用畫面上的狀態。

    - 使用者的回饋只放進提示詞的「回饋區塊」當風格偏好，不能放寬任何安全與「不新增資訊」規則。
    - 新文字和目前文字相同（去除標點空白後）→ 自動重試一次並加強指示；仍然相同就標 unchanged。
    - 只保留最近 5 個「已出現過的版本」交給模型避免重複；後端不儲存任何內容。
    """
    text = _check_text(text)
    relationship = _check_relationship(relationship)
    relation = _relation_text(relation, relationship)
    if tone not in strategies_v2.TONES:
        raise ValueError(f"不存在的語氣代號：{tone}")
    if version not in strategies_v2.VERSION_KEYS:
        raise ValueError(f"不存在的版本：{version}")
    options = [o for o in (feedback_options or []) if o in strategies_v2.FEEDBACK_OPTIONS]   # 只接受固定選項
    feedback_text = (feedback_text or "").strip()[:100]
    previous = [t for t in (previous_texts or []) if isinstance(t, str) and t.strip()][-5:]
    use_demo = config.is_demo_mode()
    result = Result(text=text, tone=tone, tone_name=strategies_v2.TONES[tone], demo=use_demo,
                    has_threat_or_abuse=has_threat_or_abuse, honorific_mode=honorific_mode, relationship=relationship)
    if _safety_stop(result, text, current_text, feedback_text, target, situation, goal, flag=self_harm_signal):
        return result
    if use_demo:
        result.notices.append(f"目前是{demo.DEMO_LABEL}")
    if has_threat_or_abuse:
        result.notices.append("這句話含有明確的威脅或辱罵，不建議包裝成客氣的說法，請先冷靜或重新思考要說什麼。")
        return result

    user_input = strategies_v2.build_regenerate_user(text, target, relation, situation, goal, current_text, previous,
                                                     options, feedback_text)

    def once(stronger: bool) -> llm.RegenerateOut:
        if use_demo:
            return demo.regenerate(text, current_text, feedback_text)
        system = strategies_v2.build_regenerate_system(tone, version, honorific_mode, stronger, relationship)
        out = llm.generate(system, user_input, llm.RegenerateOut)
        if not out.text.strip():
            raise RuntimeError("模型沒有回傳文字")
        return out

    out = once(False)
    if _same_text(out.text, current_text):          # 沒換說法：加強指示再試一次
        result.retried = True
        out = once(True)
        if _same_text(out.text, current_text):
            result.unchanged = True
            result.notices.append("這次沒有產生新的說法，可以再按一次或換個理由。")
    spans, result.dropped_spans = clean_spans(out.text, out.added_spans)
    spans, result.filtered_spans = filter_spans(spans, [text, target, relation, situation, goal])
    result.versions = {version: {"text": out.text, "added_spans": spans}}
    result.ignored_feedback = out.ignored_feedback.strip()
    if version == "lively" and tone == 2 and honorific_mode:
        if relationship == "close":                  # 很熟：和第一次產生時一樣附這行
            result.lively_reminder = LIVELY_CLOSE_REMINDER
        else:
            result.notices.append(LIVELY_REMINDER)       # 生氣＋需尊敬對象的活潑版（按需產生）重新生成時，同樣附提醒
    return result
