"""Gemini 呼叫層測試：用假的 _call_once，不連網。"""
import time

import pytest

from tone_translator import llm


class FakeErr(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(llm, "MIN_INTERVAL", 0)


def test_429_is_not_retried_and_names_quota(monkeypatch):
    calls = []

    def fake(*a):
        calls.append(1)
        raise FakeErr(429, "Quota exceeded for metric: generate_content_free_tier_requests, limit: 20, model: m")

    monkeypatch.setattr(llm, "_call_once", fake)
    with pytest.raises(llm.QuotaExceeded) as e:
        llm.generate("s", "u", llm.ToneDetection)
    assert len(calls) == 1 and "generate_content_free_tier_requests" in str(e.value) and "20" in str(e.value)


def test_other_error_retried_once(monkeypatch):
    calls = []

    def fake(*a):
        calls.append(1)
        raise FakeErr(503, "unavailable")

    monkeypatch.setattr(llm, "_call_once", fake)
    with pytest.raises(RuntimeError):
        llm.generate("s", "u", llm.ToneDetection)
    assert len(calls) == 2


def test_timeout_not_retried(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "CALL_DEADLINE", 0.2)
    monkeypatch.setattr(llm, "_call_once", lambda *a: (calls.append(1), time.sleep(2))[1])
    with pytest.raises(llm.CallTimeout):
        llm.generate("s", "u", llm.ToneDetection)
    assert len(calls) == 1


def test_throttle_spaces_calls(monkeypatch):
    monkeypatch.setattr(llm, "MIN_INTERVAL", 0.3)
    monkeypatch.setattr(llm, "_last_call", 0.0)
    monkeypatch.setattr(llm, "_call_once", lambda *a: "ok")
    llm.generate("s", "u", llm.ToneDetection)
    t = time.monotonic()
    llm.generate("s", "u", llm.ToneDetection)
    assert time.monotonic() - t >= 0.25


def test_error_text_masks_key(monkeypatch):
    from tone_translator import config

    monkeypatch.setattr(config, "get_api_key", lambda: "SECRET123")
    monkeypatch.setattr(llm, "_call_once", lambda *a: (_ for _ in ()).throw(FakeErr(500, "bad key SECRET123")))
    with pytest.raises(RuntimeError) as e:
        llm.generate("s", "u", llm.ToneDetection)
    assert "SECRET123" not in str(e.value)
