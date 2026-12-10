"""後端 API ＋ 單頁網頁。

啟動：uvicorn app.main:app --reload
網頁：http://127.0.0.1:8000    API 文件：http://127.0.0.1:8000/docs
"""
import json
from dataclasses import asdict
from pathlib import Path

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
    relation: str = Field(default="", max_length=50)    # 關係親疏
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
    # 敬語模式的手動覆寫：None = 由模型根據「對象」判斷；True／False = 使用者指定
    honorific_override: bool | None = None


class LivelyRequest(TranslateRequest):
    """按需產生活潑版（生氣＋需要尊敬的對象時，使用者按下按鈕才呼叫）。"""

    tone: int
    honorific_mode: bool = False
    has_threat_or_abuse: bool = False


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
    return _run(pipeline.detect_tone, req.text)


@app.post("/api/rewrite")
def rewrite(req: RewriteRequest):
    """步驟 2：依語氣改寫成三個版本。"""
    return _run(pipeline.rewrite_text, req.text, req.tone, req.target, req.relation, req.situation, req.goal,
                req.has_threat_or_abuse, req.honorific_override)


@app.post("/api/lively")
def lively(req: LivelyRequest):
    """按需產生活潑版（結果附一行提醒）。"""
    return _run(pipeline.lively_text, req.text, req.tone, req.target, req.relation, req.situation, req.goal,
                req.honorific_mode, req.has_threat_or_abuse)


@app.post("/api/translate")
def translate(req: TranslateRequest):
    """一次做完兩步（API 用；網頁改用上面兩個端點）。"""
    return _run(pipeline.translate, req.text, req.target, req.relation, req.situation, req.goal)


@app.get("/api/fallback")
def fallback():
    """備案：網路或額度出問題時，網頁改顯示這份預先存好的輸出。"""
    return json.loads((APP_DIR / "fallback.json").read_text(encoding="utf-8"))
