"""關係三級（未指定／不熟／普通／很熟）：提示詞組裝與活潑版隱藏邏輯。假客戶端，不連網。"""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from tone_translator import config, llm, pipeline, strategies_v2 as S

client = TestClient(app)
REL_MARK = "關係「"      # 只有普通、很熟才會出現的規則標記


@pytest.fixture
def fake_key(monkeypatch):
    monkeypatch.setattr(config, "get_api_key", lambda: "fake-key")


def v(t):
    return llm.Version(text=t, added_spans=[])


def fake_rewrite(calls, honorific=True):
    def fake(system, user, schema):
        calls.append((system, user, schema))
        if schema is llm.RewritesHonorific:
            return llm.RewritesHonorific(gentle=v("老師好，想請老師再看一下，謝謝老師"), formal=v("老師您好，想請您再確認一下。"),
                                         lively=v("老師好～想請老師再看一下喔"), honorific_mode=honorific, target_type="老師")
        return v("老師好～再看一下喔")
    return fake


@pytest.mark.parametrize("rel", ["unspecified", "distant"])
@pytest.mark.parametrize("honorific", [None, True, False])
def test_unspecified_and_distant_prompts_unchanged(rel, honorific):
    assert S.build_rewrite_system(2, True, honorific, rel) == S.build_rewrite_system(2, True, honorific)
    assert REL_MARK not in S.build_rewrite_system(2, True, honorific, rel)
    assert S.build_regenerate_system(1, "formal", True, False, rel) == S.build_regenerate_system(1, "formal", True)
    assert S.build_lively_system(2, True, rel) == S.build_lively_system(2, True)


def test_normal_rules_only_when_honorific_on_or_model_decides():
    on = S.build_rewrite_system(1, True, True, "normal")
    assert "不堆疊敬語" in on and "正式版不要使用「撥冗」「煩請」" in on and "不必每次都寫「謝謝老師」" in on
    assert REL_MARK in S.build_rewrite_system(1, True, None, "normal")     # 由模型判斷時也帶規則（只在敬語模式開時套用）
    assert REL_MARK not in S.build_rewrite_system(1, True, False, "normal")  # 敬語模式關：關係不改規則


def test_close_rules():
    on = S.build_rewrite_system(1, True, True, "close")
    assert "不要用「您」" in on and "撥冗」「煩請」「敬請" in on and "自然親近" in on
    assert REL_MARK not in S.build_rewrite_system(1, True, False, "close")
    assert "不要用「您」" in S.build_lively_system(2, True, "close")
    assert "不要用「您」" in S.build_regenerate_system(2, "lively", True, False, "close")
    assert REL_MARK not in S.build_regenerate_system(2, "lively", False, False, "close")


def test_user_input_has_relation_line_only_when_specified(fake_key, monkeypatch):
    seen = {}
    for rel, label in [("unspecified", None), ("distant", "關係：不熟"), ("normal", "關係：普通"), ("close", "關係：很熟")]:
        calls = []
        monkeypatch.setattr(llm, "generate", fake_rewrite(calls))
        r = client.post("/api/rewrite", json={"text": "你根本沒認真看", "tone": 2, "target": "老師", "relationship": rel})
        assert r.status_code == 200 and r.json()["relationship"] == rel
        user = calls[0][1]
        assert (label in user) if label else ("關係" not in user)
        seen[rel] = r.json()


@pytest.mark.parametrize("rel,withheld", [("unspecified", True), ("distant", True), ("normal", True), ("close", False)])
def test_angry_honorific_lively_hidden_except_close(fake_key, monkeypatch, rel, withheld):
    monkeypatch.setattr(llm, "generate", fake_rewrite([]))
    r = client.post("/api/rewrite", json={"text": "你根本沒認真看", "tone": 2, "target": "老師", "relationship": rel}).json()
    assert r["lively_withheld"] is withheld
    assert ("lively" not in r["versions"]) is withheld
    assert (r["lively_reminder"] == pipeline.LIVELY_CLOSE_REMINDER) is (rel == "close")


def test_close_angry_prompt_asks_for_lively_and_others_do_not(fake_key, monkeypatch):
    for rel, asks_empty in [("close", False), ("normal", True)]:
        calls = []
        monkeypatch.setattr(llm, "generate", fake_rewrite(calls))
        client.post("/api/rewrite", json={"text": "你根本沒認真看", "tone": 2, "target": "老師", "relationship": rel})
        assert ("不要產生活潑版" in calls[0][0]) is asks_empty


def test_close_but_not_honorific_target_changes_nothing(fake_key, monkeypatch):
    monkeypatch.setattr(llm, "generate", fake_rewrite([], honorific=False))
    r = client.post("/api/rewrite", json={"text": "你根本沒認真看", "tone": 2, "target": "同學", "relationship": "close"}).json()
    assert r["honorific_mode"] is False and not r["lively_withheld"] and r["lively_reminder"] == ""


def test_close_angry_tone_not_angry_has_no_reminder(fake_key, monkeypatch):
    monkeypatch.setattr(llm, "generate", fake_rewrite([]))
    r = client.post("/api/rewrite", json={"text": "請問報價單什麼時候好", "tone": 1, "target": "客戶", "relationship": "close"}).json()
    assert r["lively_reminder"] == ""


def test_lively_endpoint_and_regenerate_reuse_relationship(fake_key, monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "generate", fake_rewrite(calls))
    client.post("/api/lively", json={"text": "你根本沒認真看", "tone": 2, "target": "老師", "honorific_mode": True, "relationship": "normal"})
    assert "不堆疊敬語" in calls[0][0]
    calls.clear()

    def regen(system, user, schema):
        calls.append((system, user))
        return llm.RegenerateOut(text="老師好～想請老師再看一下喔", added_spans=[], ignored_feedback="")
    monkeypatch.setattr(llm, "generate", regen)
    r = client.post("/api/regenerate", json={"text": "你根本沒認真看", "tone": 2, "target": "老師", "honorific_mode": True, "version": "lively",
                                             "current_text": "x", "relationship": "close"}).json()
    assert "不要用「您」" in calls[0][0] and "關係：很熟" in calls[0][1]
    assert r["lively_reminder"] == pipeline.LIVELY_CLOSE_REMINDER and r["relationship"] == "close"
    r = client.post("/api/regenerate", json={"text": "你根本沒認真看", "tone": 2, "target": "老師", "honorific_mode": True, "version": "lively",
                                             "current_text": "x", "relationship": "normal"}).json()
    assert r["lively_reminder"] == "" and any("提醒" in n for n in r["notices"])


def test_invalid_relationship_rejected(fake_key):
    assert client.post("/api/rewrite", json={"text": "a", "tone": 0, "relationship": "best-friend"}).status_code == 422
    assert client.post("/api/translate", json={"text": "a", "relationship": "x"}).status_code == 422


def test_demo_mode_close_angry_honorific_shows_lively(monkeypatch):
    monkeypatch.setattr(config, "get_api_key", lambda: "")
    r = client.post("/api/rewrite", json={"text": "你根本沒認真看", "tone": 2, "target": "老師", "relationship": "close"}).json()
    assert r["demo"] and "lively" in r["versions"] and r["lively_reminder"]
    r = client.post("/api/rewrite", json={"text": "你根本沒認真看", "tone": 2, "target": "老師", "relationship": "normal"}).json()
    assert r["lively_withheld"]
