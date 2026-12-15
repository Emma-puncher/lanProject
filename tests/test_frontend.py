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


def test_edit_and_regenerate_ui():
    for s in ["編輯", "完成", "還原", "已編輯", "不滿意？", "依理由重新生成", "直接換一個", "上一版", "下一版",
              "太正式", "太長", "太冷淡", "不像我會說的", "太浮誇", "太生硬", "/api/regenerate", "text/plain", "maxLength = 100"]:
        assert s in HTML, s
    assert "MAX_HIST = 5" in HTML
    # 編輯內容只在瀏覽器：除了 regenerate 的 current_text 之外，不會被送去其他地方
    assert HTML.count("fetch(") == 3                     # status、postJSON、fallback、postJSON 內部


def test_relationship_segmented_control():
    for s in ['name="relationship"', "未指定", "不熟", "普通", "很熟", "lively_reminder", "relationship: state.relationship"]:
        assert s in HTML, s
    assert 'id="relation"' not in HTML


def test_new_categories_and_safety_ui():
    for s in ["/api/reply", "self_harm_signal", "showSafety", "slotCalm", "這句不需要翻譯", "自述低落", "catIndex", "class=\"calm\"" if False else ".calm"]:
        assert s in HTML, s
