"""後端 API ＋ 單頁網頁。

啟動：uvicorn app.main:app --reload
網頁：http://127.0.0.1:8000    API 文件：http://127.0.0.1:8000/docs
"""
import json
from dataclasses import asdict
from pathlib import Path

from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from tone_translator import config, llm, pipeline

APP_DIR = Path(__file__).parent

app = FastAPI(title="訊息語氣翻譯機")


class TranslateRequest(BaseModel):
    """網頁送來的資料。只有 text 必填，其他是選填的情境。"""

    text: str = Field(max_length=500)
    target: str = Field(default="", max_length=50)      # 對象
    # 關係三級（只在敬語模式開時改變口吻規則）；舊的自由文字欄位已移除
    relationship: Literal["unspecified", "distant", "normal", "close"] = "unspecified"
    situation: str = Field(default="", max_length=200)  # 情境
    goal: str = Field(default="", max_length=100)       # 想達成的目標


@app.get("/")
def index():
    """單頁網頁。"""
    return FileResponse(APP_DIR / "static" / "index.html")


@app.get("/api/status")
def status():
    """網頁用來顯示目前是不是示範模式。不回傳金鑰。"""
    demo = config.is_demo_mode()
    return {"demo": demo, "model": None if demo else config.get_model()}


class DetectRequest(BaseModel):
    """第一次請求：只送句子（語氣判斷只看句子本身）。"""

    text: str = Field(max_length=500)


class RewriteRequest(TranslateRequest):
    """第二次請求：句子＋第一次得到的語氣＋選填的情境。"""

    tone: int
    has_threat_or_abuse: bool = False
    self_harm_signal: bool = False                      # 偵測階段的自傷旗標（後端另外還會用關鍵字再檢查一次）
    # 敬語模式的手動覆寫：None = 由模型根據「對象」判斷；True／False = 使用者指定
    honorific_override: bool | None = None


class LivelyRequest(TranslateRequest):
    """按需產生活潑版（生氣＋需要尊敬的對象時，使用者按下按鈕才呼叫）。"""

    tone: int
    honorific_mode: bool = False
    has_threat_or_abuse: bool = False
    self_harm_signal: bool = False


class RegenerateRequest(TranslateRequest):
    """重新生成一張卡片。語氣與敬語模式沿用畫面上的狀態（不重新判斷）；後端不儲存任何內容。"""

    tone: int
    honorific_mode: bool = False
    version: Literal["gentle", "formal", "lively"]
    current_text: str = Field(max_length=500)                 # 目前顯示的文字（使用者編輯過就是編輯後的）
    previous_texts: list[str] = Field(default_factory=list, max_length=5)   # 這張卡片已出現過的版本（避免重複）
    feedback_options: list[str] = Field(default_factory=list, max_length=6)
    feedback_text: str = Field(default="", max_length=100)
    has_threat_or_abuse: bool = False
    self_harm_signal: bool = False


class ReplyRequest(BaseModel):
    """不需要改寫的類別（positive／chat／low／other）：只送句子與類別。"""

    text: str = Field(max_length=500)
    category: Literal["positive", "chat", "low", "other"]
    self_harm_signal: bool = False


def _run(fn, *args):
    """呼叫 pipeline，並把錯誤轉成清楚的 HTTP 狀態（不記錄使用者輸入，也不回傳金鑰）。"""
    try:
        return asdict(fn(*args))
    except ValueError as e:  # 例如沒輸入文字
        raise HTTPException(status_code=400, detail=str(e))
    except llm.QuotaExceeded as e:  # 429：額度用完（不重試），訊息已說明是哪個額度
        raise HTTPException(status_code=429, detail=str(e))
    except llm.CallTimeout:
        raise HTTPException(status_code=504, detail="Gemini 超過 60 秒沒有回應，請稍後再試")
    except Exception as e:  # Gemini 連線、格式錯誤等
        raise HTTPException(status_code=502, detail=f"改寫服務發生錯誤：{type(e).__name__}")


@app.post("/api/detect")
def detect(req: DetectRequest):
    """步驟 1：判斷語氣（網頁先呼叫這個，語氣標籤先出現）。"""
    return _run(pipeline.detect_category, req.text)


@app.post("/api/rewrite")
def rewrite(req: RewriteRequest):
    """步驟 2：依語氣改寫成三個版本。"""
    return _run(pipeline.rewrite_text, req.text, req.tone, req.target, "", req.situation, req.goal,
                req.has_threat_or_abuse, req.honorific_override, req.relationship, req.self_harm_signal)


@app.post("/api/lively")
def lively(req: LivelyRequest):
    """按需產生活潑版（結果附一行提醒）。"""
    return _run(pipeline.lively_text, req.text, req.tone, req.target, "", req.situation, req.goal,
                req.honorific_mode, req.has_threat_or_abuse, req.relationship, req.self_harm_signal)


@app.post("/api/regenerate")
def regenerate(req: RegenerateRequest):
    """不滿意時只重新生成一張卡片（可帶回饋；回饋只當風格偏好，不能放寬規則）。"""
    return _run(pipeline.regenerate_text, req.text, req.tone, req.version, req.current_text, req.target, "",
                req.situation, req.goal, req.honorific_mode, req.feedback_options, req.feedback_text,
                req.previous_texts, req.has_threat_or_abuse, req.relationship, req.self_harm_signal)


@app.post("/api/reply")
def reply(req: ReplyRequest):
    """不需要改寫的句子：1–2 句簡短回應（other 與失敗時用固定句；自傷訊號只回固定訊息）。"""
    return _run(pipeline.reply_text, req.text, req.category, req.self_harm_signal)


@app.post("/api/translate")
def translate(req: TranslateRequest):
    """一次做完兩步（API 用；網頁改用上面兩個端點）。"""
    return _run(pipeline.translate, req.text, req.target, "", req.situation, req.goal, None, req.relationship)


@app.get("/api/fallback")
def fallback():
    """備案：網路或額度出問題時，網頁改顯示這份預先存好的輸出。"""
    return json.loads((APP_DIR / "fallback.json").read_text(encoding="utf-8"))
