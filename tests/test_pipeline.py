"""流程測試：不連網、不需要金鑰。

- 示範模式：把金鑰清空，走 demo.py
- 有金鑰模式：把 llm.generate 換成假的函式，驗證流程與安全規則
"""
import pytest

from tone_translator import config, llm, pipeline, strategies, strategies_v2


@pytest.fixture
def demo_mode(monkeypatch):
    monkeypatch.setattr(config, "get_api_key", lambda: "")


@pytest.fixture
def fake_key(monkeypatch):
    monkeypatch.setattr(config, "get_api_key", lambda: "fake-key")


def make_fake_generate(tone=1, abuse=False, calls=None, honorific=False, target_type=""):
    """做一個假的 llm.generate：判斷階段回傳指定語氣，改寫階段回傳固定句子。"""

    def fake(system, user_input, schema_model):
        if calls is not None:
            calls.append((system, user_input, schema_model))
        if schema_model is llm.ToneDetection:
            return llm.ToneDetection(tone=tone, has_threat_or_abuse=abuse)
        if schema_model is llm.CategoryDetection:        # 網頁／translate() 用的新偵測
            cat = {v: k for k, v in strategies_v2.CATEGORY_TO_TONE.items()}[tone]
            return llm.CategoryDetection(category=cat, has_threat_or_abuse=abuse, self_harm_signal=False)
        if schema_model is llm.RewritesHonorific:
            return llm.RewritesHonorific(gentle=llm.Version(text="G", added_spans=[]),
                                         formal=llm.Version(text="F", added_spans=[]),
                                         lively=llm.Version(text="L", added_spans=[]),
                                         honorific_mode=honorific, target_type=target_type)
        if schema_model is llm.Version:
            return llm.Version(text="LIVELY", added_spans=[])
        return llm.Rewrites(gentle="G", formal="F", humor="")

    return fake


def test_demo_mode_is_labeled(demo_mode):
    r = pipeline.translate("可以快點回我嗎")
    assert r.demo is True
    assert any("示範，非模型輸出" in n for n in r.notices)
    assert r.tone == 1 and r.tone_name == "催促"
    assert set(r.versions) == {"gentle", "formal", "lively"}


def test_empty_text_rejected(demo_mode):
    with pytest.raises(ValueError):
        pipeline.translate("   ")


def test_abuse_is_not_rewritten(demo_mode):
    r = pipeline.translate("你這個白痴")
    assert r.versions == {}
    assert any("威脅或辱罵" in n for n in r.notices)


def test_real_mode_flow(fake_key, monkeypatch):
    monkeypatch.setattr(llm, "generate", make_fake_generate(tone=5))
    r = pipeline.translate("這週末我沒辦法去")
    assert r.demo is False
    assert r.tone_name == "拒絕"
    assert {k: v["text"] for k, v in r.versions.items()} == {"gentle": "G", "formal": "F", "lively": "L"}
    assert r.prompt_version == "v2"


def test_tone_detection_sees_only_the_sentence(fake_key, monkeypatch):
    """語氣判斷只看句子本身，對象與情境不能傳給判斷階段。"""
    calls = []
    monkeypatch.setattr(llm, "generate", make_fake_generate(tone=1, calls=calls))
    pipeline.translate("快點回我", target="同學", situation="分組報告")
    detect_input = calls[0][1]
    assert "同學" not in detect_input and "分組報告" not in detect_input
    # 改寫階段才會帶入情境
    assert "分組報告" in calls[1][1]


def test_angry_at_teacher_has_no_lively(fake_key, monkeypatch):
    # 對象需要尊敬由「模型」判斷（這裡的假模型回傳 honorific_mode=True）
    monkeypatch.setattr(llm, "generate", make_fake_generate(tone=2, honorific=True, target_type="老師"))
    r = pipeline.translate("你根本沒看我的作業", target="老師")
    assert "lively" not in r.versions and r.lively_withheld and r.honorific_mode and r.target_type == "老師"
    assert any("活潑版" in n for n in r.notices)


def test_angry_at_friend_keeps_lively(fake_key, monkeypatch):
    monkeypatch.setattr(llm, "generate", make_fake_generate(tone=2))
    r = pipeline.translate("你根本沒看我的訊息", target="朋友")
    assert "lively" in r.versions


def test_abuse_flag_skips_rewrite(fake_key, monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "generate", make_fake_generate(tone=2, abuse=True, calls=calls))
    r = pipeline.translate("我要殺了你")
    assert r.versions == {}
    assert len(calls) == 1  # 只做了判斷，沒有進改寫


def test_invalid_tone_code_raises(fake_key, monkeypatch):
    monkeypatch.setattr(llm, "generate", make_fake_generate(tone=9))
    with pytest.raises(ValueError):                       # 舊的語氣偵測（detect_tone）：模型回傳不存在的代號就報錯
        pipeline.detect_tone("隨便一句")


def test_direct_rewrite_has_no_tone(fake_key, monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "generate", make_fake_generate(calls=calls))
    r = pipeline.direct_rewrite("快點回我")
    assert r.tone is None
    assert len(calls) == 1
    assert "改寫策略" not in calls[0][0]  # 直接式不帶語氣策略
    assert r.prompt_version == "v1" and set(r.versions) == {"gentle", "formal"}


def test_v2_prompt_contents():
    system = strategies_v2.build_rewrite_system(5, include_lively=True)
    assert "拒絕" in system and "沒填就不要提任何替代方案" in system
    assert "added_spans" in system and "示範 1" in system and "活潑版" in system
    assert "幽默" not in system
    assert '"text":""' in strategies_v2.build_rewrite_system(2, include_lively=False)


def test_fewshot_examples_not_from_labeled_csv():
    """示範句不可取自 data/labeled.csv。"""
    import re
    from pathlib import Path

    import pandas as pd

    labeled = pd.read_csv(Path(__file__).parent.parent / "data" / "labeled.csv", encoding="utf-8-sig")["text"].tolist()
    for sent in re.findall(r"原句：(.+)", strategies_v2._EXAMPLES):
        assert sent.strip() not in labeled


def test_clean_spans_drops_non_substrings():
    kept, dropped = pipeline.clean_spans("下次再約喔", ["下次再約", "不在裡面", "", "下次再約"])
    assert kept == ["下次再約"] and dropped == 2


def test_dropped_spans_counted_in_result(fake_key, monkeypatch):
    def fake(system, user_input, schema_model):
        if schema_model is llm.ToneDetection:
            return llm.ToneDetection(tone=5, has_threat_or_abuse=False)
        if schema_model is llm.CategoryDetection:
            return llm.CategoryDetection(category="refusal", has_threat_or_abuse=False, self_harm_signal=False)
        return llm.RewritesHonorific(gentle=llm.Version(text="這週不行，下次再約", added_spans=["下次再約", "編出來的"]),
                                     formal=llm.Version(text="F", added_spans=[]),
                                     lively=llm.Version(text="L", added_spans=[]),
                                     honorific_mode=False, target_type="")

    monkeypatch.setattr(llm, "generate", fake)
    r = pipeline.translate("這週不行")
    assert r.versions["gentle"]["added_spans"] == ["下次再約"] and r.dropped_spans == 1


# ---- 敬語模式（第二輪）----

def test_no_target_means_honorific_off_without_asking_model(fake_key, monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "generate", make_fake_generate(tone=1, calls=calls, honorific=True))  # 模型就算說 true 也不採用
    r = pipeline.translate("快點回我")
    assert r.honorific_mode is False and r.honorific_source == "default" and r.target_type == ""
    assert "敬語模式：關（已確定" in calls[1][0]


def test_model_decides_honorific_when_target_given(fake_key, monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "generate", make_fake_generate(tone=5, calls=calls, honorific=True, target_type="教授"))
    r = pipeline.translate("我明天沒辦法去", target="教授")
    assert r.honorific_mode is True and r.honorific_source == "model" and r.target_type == "教授"
    assert "請先根據使用者填的「對象」欄位判斷" in calls[1][0]
    assert len(r.versions) == 3          # 不是生氣，活潑版照常


def test_user_override_wins_over_model(fake_key, monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "generate", make_fake_generate(tone=1, calls=calls, honorific=False, target_type="同學"))
    r = pipeline.rewrite_text("快點回我", 1, target="同學", honorific_override=True)
    assert r.honorific_mode is True and r.honorific_source == "override"
    assert "敬語模式：開（已確定" in calls[0][0]
    r2 = pipeline.rewrite_text("快點回我", 1, target="老師", honorific_override=False)
    assert r2.honorific_mode is False and "敬語模式：關（已確定" in calls[1][0]


def test_angry_with_override_on_skips_lively_in_prompt(fake_key, monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "generate", make_fake_generate(tone=2, calls=calls))
    r = pipeline.rewrite_text("你根本沒看", 2, target="同學", honorific_override=True)
    assert r.lively_withheld and "lively" not in r.versions
    assert 'lively 請輸出 {"text":"","added_spans":[]}' in calls[0][0]


def test_angry_with_override_off_keeps_lively(fake_key, monkeypatch):
    monkeypatch.setattr(llm, "generate", make_fake_generate(tone=2))
    r = pipeline.rewrite_text("你根本沒看", 2, target="老師", honorific_override=False)
    assert not r.lively_withheld and "lively" in r.versions


def test_model_lively_is_dropped_when_withheld(fake_key, monkeypatch):
    """模型自己判斷對象需要尊敬、卻還是產生了活潑版：程式一律丟掉。"""
    monkeypatch.setattr(llm, "generate", make_fake_generate(tone=2, honorific=True, target_type="主管"))
    r = pipeline.rewrite_text("你根本沒看", 2, target="主管")
    assert "lively" not in r.versions and r.lively_withheld


def test_lively_on_demand_has_reminder(fake_key, monkeypatch):
    monkeypatch.setattr(llm, "generate", make_fake_generate(tone=2))
    r = pipeline.lively_text("你根本沒看", 2, target="老師", honorific_mode=True)
    assert r.versions["lively"]["text"] == "LIVELY" and any("提醒" in n for n in r.notices)


def test_lively_on_demand_respects_abuse(fake_key, monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "generate", make_fake_generate(calls=calls))
    r = pipeline.lively_text("我要殺了你", 2, has_threat_or_abuse=True)
    assert r.versions == {} and calls == []


def test_honorific_prompt_rules():
    on = strategies_v2.build_rewrite_system(1, True, True)
    off = strategies_v2.build_rewrite_system(1, True, False)
    assert "撥冗、煩請" in on and "稱呼與致謝" in on and "不要放進 added_spans" in on and "我會準時繳交" in on
    assert "不用書面詞" in off and "稱呼與致謝" not in off      # 關：維持口語、不用書面詞
    auto = strategies_v2.build_rewrite_system(2, True, None)
    assert "老師、教授、導師、主管、老闆、長官、客戶、前輩" in auto and "同學、朋友、組員、家人不算" in auto
    assert "沒填或無法判斷就是「關」" in auto and "不要產生活潑版" in auto   # 生氣＋自動判斷：對象需要尊敬時不產生活潑版


def test_honorific_example_added_and_not_from_labeled():
    from pathlib import Path

    import pandas as pd

    assert "示範 6" in strategies_v2._EXAMPLES and '"honorific_mode":true' in strategies_v2._EXAMPLES
    labeled = set(pd.read_csv(Path(__file__).parent.parent / "data" / "labeled.csv", encoding="utf-8-sig")["text"])
    assert "我這週五的報告沒辦法準時交" not in labeled


def test_lively_system_prompt():
    on = strategies_v2.build_lively_system(2, True)
    assert "稱呼與基本敬語" in on and "只輸出 JSON" in on and "活潑版" in on


# ---- added_spans 規則過濾（第三輪）----

CTX = ["你那部分到底好了沒", "組員", "普通朋友", "明天下午就要報告", "今晚十點前收到他的部分"]


def test_filter_drops_substrings_of_original_and_fields():
    kept, n = pipeline.filter_spans(["今晚十點前", "組員", "我週五前補給你"], CTX)
    assert kept == ["我週五前補給你"] and n == 2


def test_filter_drops_courtesy_only_spans():
    spans = ["謝謝學長邀請", "感謝您的邀請", "老師您好，不好意思打擾您", "麻煩您了", "學長好", "謝謝老師 🙏"]
    assert pipeline.filter_spans(spans, CTX) == ([], len(spans))


def test_filter_keeps_real_additions():
    spans = ["我週五前補給你", "下次有聚餐我還想參加", "我會準時繳交", "不好意思提醒一下"]  # 最後一個還剩「提醒一下」
    kept, n = pipeline.filter_spans(spans, CTX)
    assert kept == spans and n == 0


def test_rewrite_text_filters_spans_and_counts(fake_key, monkeypatch):
    def fake(system, user_input, schema_model):
        return llm.RewritesHonorific(
            gentle=llm.Version(text="學長好，這週六我沒辦法去，謝謝學長邀請，我下次一定去", added_spans=["謝謝學長邀請", "我下次一定去", "這週六我沒辦法去"]),
            formal=llm.Version(text="F", added_spans=[]), lively=llm.Version(text="L", added_spans=[]),
            honorific_mode=True, target_type="學長")

    monkeypatch.setattr(llm, "generate", fake)
    r = pipeline.rewrite_text("這週六我沒辦法去", 5, target="學長")
    assert r.versions["gentle"]["added_spans"] == ["我下次一定去"] and r.filtered_spans == 2 and r.dropped_spans == 0


def test_title_rule_in_prompt():
    on = strategies_v2.build_rewrite_system(1, True, True)
    assert "職稱＋好" in on and "泛稱（客戶、組員、同事）" in on and "不要寫「客戶您好」「組員好」" in on
    assert "職稱＋好" in strategies_v2.build_lively_system(2, True)
