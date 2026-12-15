"""API 測試：用 FastAPI 的 TestClient，不連網、不需要金鑰。"""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from tone_translator import config, pipeline

client = TestClient(app)


@pytest.fixture(autouse=True)
def demo_mode(monkeypatch):
    monkeypatch.setattr(config, "get_api_key", lambda: "")


def test_index_page():
    r = client.get("/")
    assert r.status_code == 200 and "訊息語氣翻譯機" in r.text


def test_status_never_returns_key(monkeypatch):
    assert client.get("/api/status").json() == {"demo": True, "model": None}
    monkeypatch.setattr(config, "get_api_key", lambda: "secret-key")
    s = client.get("/api/status").json()
    assert s["demo"] is False and "secret-key" not in str(s)


def test_translate_demo():
    r = client.post("/api/translate", json={"text": "你可以快點回我嗎", "target": "同學"})
    body = r.json()
    assert r.status_code == 200
    assert body["demo"] is True and body["tone_name"] == "催促"
    assert any("示範，非模型輸出" in n for n in body["notices"])


def test_empty_text_is_400():
    assert client.post("/api/translate", json={"text": "  "}).status_code == 400


def test_too_long_text_is_422():
    assert client.post("/api/translate", json={"text": "好" * 501}).status_code == 422


def test_backend_error_is_502(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("quota")

    monkeypatch.setattr(pipeline, "translate", boom)
    r = client.post("/api/translate", json={"text": "你好"})
    assert r.status_code == 502 and "RuntimeError" in r.json()["detail"]


def test_fallback_is_labeled_demo():
    body = client.get("/api/fallback").json()
    assert body["demo"] is True and set(body["versions"]) == {"gentle", "formal", "lively"}


def test_quota_error_is_429_with_message(monkeypatch):
    from tone_translator import llm

    def boom(*a, **k):
        raise llm.QuotaExceeded("Gemini 額度已用完：fake_metric（上限 20）")

    monkeypatch.setattr(pipeline, "translate", boom)
    r = client.post("/api/translate", json={"text": "你好"})
    assert r.status_code == 429 and "fake_metric" in r.json()["detail"]


def test_timeout_is_504(monkeypatch):
    from tone_translator import llm

    def boom(*a, **k):
        raise llm.CallTimeout("x")

    monkeypatch.setattr(pipeline, "translate", boom)
    assert client.post("/api/translate", json={"text": "你好"}).status_code == 504


def test_detect_then_rewrite_demo():
    """網頁的兩次請求：先 /api/detect 取得語氣，再 /api/rewrite 取得三個版本。"""
    d = client.post("/api/detect", json={"text": "你可以快點回我嗎"}).json()
    assert d["tone_name"] == "催促" and d["versions"] == {} and d["has_threat_or_abuse"] is False
    r = client.post("/api/rewrite", json={"text": "你可以快點回我嗎", "tone": d["tone"], "target": "同學"}).json()
    assert set(r["versions"]) == {"gentle", "formal", "lively"}
    assert all("added_spans" in v for v in r["versions"].values())


def test_rewrite_blocks_abuse_server_side():
    r = client.post("/api/rewrite", json={"text": "你這個白痴", "tone": 2, "has_threat_or_abuse": True}).json()
    assert r["versions"] == {} and any("威脅或辱罵" in n for n in r["notices"])


def test_rewrite_rejects_bad_tone():
    assert client.post("/api/rewrite", json={"text": "你好", "tone": 9}).status_code == 400


def test_rewrite_angry_at_teacher_has_no_lively():
    r = client.post("/api/rewrite", json={"text": "你根本沒看", "tone": 2, "target": "老師"}).json()
    assert "lively" not in r["versions"] and any("活潑版" in n for n in r["notices"])


def test_detect_endpoint_errors(monkeypatch):
    from tone_translator import llm

    monkeypatch.setattr(pipeline, "detect_category", lambda *a: (_ for _ in ()).throw(llm.QuotaExceeded("額度 X")))
    r = client.post("/api/detect", json={"text": "你好"})
    assert r.status_code == 429 and "額度 X" in r.json()["detail"]


def test_rewrite_returns_honorific_fields_demo():
    r = client.post("/api/rewrite", json={"text": "我想請假", "tone": 0, "target": "教授"}).json()
    assert r["honorific_mode"] is True and r["target_type"] == "教授" and r["honorific_source"] == "model"
    r2 = client.post("/api/rewrite", json={"text": "我想請假", "tone": 0}).json()
    assert r2["honorific_mode"] is False and r2["honorific_source"] == "default"


def test_rewrite_override_param_accepted():
    r = client.post("/api/rewrite", json={"text": "我想請假", "tone": 0, "target": "同學", "honorific_override": True}).json()
    assert r["honorific_mode"] is True and r["honorific_source"] == "override"


def test_angry_at_respected_target_withholds_lively_then_on_demand():
    r = client.post("/api/rewrite", json={"text": "你根本沒看", "tone": 2, "target": "老師"}).json()
    assert r["lively_withheld"] is True and "lively" not in r["versions"]
    d = client.post("/api/lively", json={"text": "你根本沒看", "tone": 2, "target": "老師", "honorific_mode": True}).json()
    assert set(d["versions"]) == {"lively"} and any("提醒" in n for n in d["notices"])


def test_lively_endpoint_refuses_abuse():
    d = client.post("/api/lively", json={"text": "你這個白痴", "tone": 2, "has_threat_or_abuse": True}).json()
    assert d["versions"] == {}
