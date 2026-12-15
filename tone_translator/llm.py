"""Gemini 呼叫層。

用的是 client.models.generate_content，結果從 response.text 取得。
（不用 interactions：實測它對 SDK 的 timeout 沒有反應，額度用完時也不回傳錯誤而是一直沒有回應。）
generate_content 不會把輸入存在伺服器端，所以不需要 store 參數。
這裡不設定 temperature / top_p / top_k。

呼叫規則（網頁與檢查腳本共用）：
- 兩次呼叫之間至少間隔 5 秒（每分鐘不超過 12 次）
- 每次呼叫有外層強制逾時 60 秒（獨立執行緒；SDK 自己的 timeout 不可靠）
- 429 額度錯誤不重試，丟出 QuotaExceeded（說明是哪個額度）
- 其他錯誤與格式解析失敗最多重試 1 次；逾時不重試
- 錯誤訊息裡若出現金鑰，會先遮掉
"""
import re
import threading
import time

from typing import Literal

from pydantic import BaseModel

from . import config

MIN_INTERVAL = 5     # 秒：兩次呼叫的最短間隔
CALL_DEADLINE = 60   # 秒：單次呼叫的強制逾時


# ---- 輸出格式（pydantic 會轉成 JSON schema 交給 Gemini）----

class ToneDetection(BaseModel):
    """語氣判斷的輸出格式。"""

    tone: int  # 0–5，對應 TONES
    has_threat_or_abuse: bool


class CategoryDetection(BaseModel):
    """網頁偵測的輸出格式：六類語氣＋四類不需改寫的類別，加上兩個安全布林欄位。"""

    category: Literal["neutral", "urging", "angry", "hurt", "complaint", "refusal", "positive", "chat", "low", "other"]
    has_threat_or_abuse: bool
    self_harm_signal: bool


class ReplyOut(BaseModel):
    """不需改寫的句子的簡短回應。"""

    text: str


class Rewrites(BaseModel):
    """v1 改寫格式（Part B 實驗用提示詞的格式；第三個欄位沿用舊名 humor）。"""

    gentle: str
    formal: str
    humor: str


class Version(BaseModel):
    """v2：一個版本 = 文字 + 模型自評的「新增內容」片段（未經驗證）。"""

    text: str
    added_spans: list[str]


class RewritesV2(BaseModel):
    """v2 改寫格式：溫和、正式、活潑三版。"""

    gentle: Version
    formal: Version
    lively: Version


class RewritesHonorific(RewritesV2):
    """v2（敬語模式版）：三個版本之外，加上模型判斷的敬語模式與對象類型。"""

    honorific_mode: bool   # 對象是否需要尊敬（模型根據「對象」欄位判斷；使用者可手動覆寫）
    target_type: str       # 偵測到的對象類型的短字串，例如「老師」；沒填或無法判斷為空字串


class RegenerateOut(Version):
    """重新生成一張卡片的輸出：文字、added_spans，以及「被忽略的回饋」說明（沒有就是空字串）。"""

    ignored_feedback: str


# ---- 錯誤類型 ----

class QuotaExceeded(Exception):
    """429：額度用完。不重試。message 說明是哪個額度。"""


class CallTimeout(Exception):
    """單次呼叫超過強制逾時。"""


def _mask(text: str) -> str:
    """遮掉訊息裡的金鑰（以防萬一）。"""
    key = config.get_api_key()
    return text.replace(key, "***") if key else text


def _quota_message(err_text: str) -> str:
    """從 429 訊息抓出「哪個額度」；抓不到就回傳通用說明。"""
    m = re.search(r"Quota exceeded for metric:\s*([^,\n]+)(?:,\s*limit:\s*(\d+))?", err_text)
    if m:
        limit = f"（上限 {m.group(2)}）" if m.group(2) else ""
        return f"Gemini 額度已用完：{m.group(1).strip()}{limit}"
    return "Gemini 額度已用完（429），請稍後再試"


# ---- 速率限制與逾時 ----

_lock = threading.Lock()
_last_call = 0.0


def _throttle():
    """距離上一次呼叫不到 MIN_INTERVAL 秒就先等（持鎖等待，所以同時進來的請求會排隊）。"""
    global _last_call
    with _lock:
        wait = MIN_INTERVAL - (time.monotonic() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.monotonic()


def _run_with_deadline(fn, seconds: int):
    """在獨立執行緒跑 fn，超過 seconds 秒就放棄等待並丟出 CallTimeout。"""
    box = {}

    def target():
        try:
            box["value"] = fn()
        except BaseException as e:  # noqa: BLE001  要把例外帶回主執行緒
            box["error"] = e

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        raise CallTimeout(f"Gemini 超過 {seconds} 秒沒有回應")
    if "error" in box:
        raise box["error"]
    return box["value"]


def _call_once(system_instruction: str, user_input: str, schema_model: type[BaseModel]) -> BaseModel:
    """實際呼叫一次 Gemini。"""
    # 延遲載入：沒有安裝或沒有金鑰時，其他功能仍然能用
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=config.get_api_key(), http_options=types.HttpOptions(timeout=CALL_DEADLINE * 1000))
    response = client.models.generate_content(
        model=config.get_model(),
        contents=user_input,
        config=types.GenerateContentConfig(
            system_instruction=system_instruction,
            response_mime_type="application/json",
            response_json_schema=schema_model.model_json_schema(),
        ),
    )
    return schema_model.model_validate_json(response.text)


def generate(system_instruction: str, user_input: str, schema_model: type[BaseModel]) -> BaseModel:
    """呼叫 Gemini，要求輸出符合 schema_model 的 JSON，回傳解析後的物件。

    只有「有金鑰」時才會被呼叫；示範模式由 pipeline 直接走 demo.py。
    例外：QuotaExceeded（429）、CallTimeout（逾時）、其他錯誤（重試 1 次後仍失敗）。
    """
    last_error = None
    for _attempt in range(2):  # 第 1 次 + 最多重試 1 次
        _throttle()
        try:
            return _run_with_deadline(lambda: _call_once(system_instruction, user_input, schema_model), CALL_DEADLINE)
        except CallTimeout:
            raise                                        # 逾時不重試
        except Exception as e:  # noqa: BLE001
            if getattr(e, "code", None) == 429 or "RESOURCE_EXHAUSTED" in str(e):
                raise QuotaExceeded(_quota_message(_mask(str(e)))) from None   # 額度錯誤不重試
            last_error = e
    raise RuntimeError(_mask(f"{type(last_error).__name__}: {last_error}")) from None
