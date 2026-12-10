"""讀取設定：API 金鑰與模型名稱都從環境變數（或 .env）來，不寫死在程式裡。"""
import os

from dotenv import load_dotenv

# 讀專案根目錄的 .env（沒有這個檔案也沒關係）
load_dotenv()


def get_api_key() -> str:
    """回傳 Gemini API 金鑰；沒設定就回傳空字串。"""
    return os.environ.get("GEMINI_API_KEY", "").strip()


def get_model() -> str:
    """回傳要用的模型名稱；換模型只需要改 .env 的 GEMINI_MODEL。"""
    return os.environ.get("GEMINI_MODEL", "gemini-3.6-flash").strip()


def is_demo_mode() -> bool:
    """沒有金鑰就進入示範模式（用簡單規則產生假輸出，不呼叫 Gemini）。"""
    return get_api_key() == ""
