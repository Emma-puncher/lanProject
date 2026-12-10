"""前端靜態檢查：不啟動瀏覽器，只檢查 index.html 的幾個承諾。"""
import re
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).parent.parent
HTML = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")


def test_no_external_resources():
    """斷網也要能運作：不能有外部 CDN、字型、圖片。"""
    assert not re.search(r'(src|href)\s*=\s*["\']https?://', HTML)
    assert "@import" not in HTML and "googleapis" not in HTML


def test_examples_cover_six_tones_and_not_from_labeled():
    examples = re.findall(r'data-text="([^"]+)"', HTML)
    assert len(examples) >= 6
    labeled = set(pd.read_csv(ROOT / "data" / "labeled.csv", encoding="utf-8-sig")["text"])
    assert not (set(examples) & labeled)
    assert "反諷" in HTML and "委屈" in HTML


def test_no_user_input_logging_or_storage():
    assert "localStorage" not in HTML and "sessionStorage" not in HTML and "console.log" not in HTML and "document.cookie" not in HTML


def test_product_uses_lively_not_humor():
    assert "活潑版" in HTML and "幽默" not in HTML and "humor" not in HTML


def test_legend_text_and_two_requests():
    assert "AI 自評的新增內容，僅供參考，可能漏標或誤標" in HTML
    assert "/api/detect" in HTML and "/api/rewrite" in HTML and "prefers-reduced-motion" in HTML


def test_product_name_dark_theme_and_honorific_ui():
    assert "What do you mean?" in HTML and "訊息語氣翻譯機" in HTML
    assert "<title>What do you mean?" in HTML
    assert "敬語模式" in HTML and "honorific_override" in HTML and "/api/lively" in HTML
    assert "我知道風險，仍想看活潑版" in HTML and "裝飾" in HTML and "不代表真實進度" in HTML
    assert "transform: scale(" in HTML and "prefers-reduced-motion" in HTML
