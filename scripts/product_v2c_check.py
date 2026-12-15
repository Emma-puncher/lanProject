"""敬語模式（第二輪調整）的「目測檢查」，不是正式評估，不要把這裡的結果寫成評估數字。

5 個自編／指定的輸入（老師＋生氣、教授＋請假、客戶＋催促、學長＋拒絕、同學＋催促），
每個輸入：語氣判斷 1 次 → 「新提示詞」走產品流程（pipeline.rewrite_text）→ 「舊提示詞」（v2b 快照）用同一個語氣再跑一次，並排。
另外：老師那組測「按需產生活潑版」，同學那組測「手動覆寫敬語模式為開」。
所有 Gemini 呼叫都經過 llm.generate（間隔 ≥ 5 秒、60 秒逾時、429 不重試），每筆立刻存 results/product_v2c_check_raw.jsonl，重跑讀快取。

執行：.venv/bin/python scripts/product_v2c_check.py
"""
import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path

import pandas as pd
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import strategies_v2b_snapshot as old_prompt  # noqa: E402  第二輪調整前的提示詞（快照）
import strategies_v2c_snapshot as new_prompt  # noqa: E402  快照：當時的提示詞（之後 strategies_v2.py 又調整過）
from _replay_guard import write_csv  # noqa: E402  重播時不覆寫既有結果
from tone_translator import config, llm, pipeline  # noqa: E402


RAW = ROOT / "results" / "product_v2c_check_raw.jsonl"
OUT = ROOT / "results" / "product_v2c_check.csv"


class RewritesV2Old(BaseModel):
    """舊提示詞（v2b）的輸出格式：沒有敬語欄位。"""

    gentle: llm.Version
    formal: llm.Version
    lively: llm.Version


# (編號, 原句, 對象, 關係, 情境, 目標, 說明)
INPUTS = [
    ("老師+生氣", "為什麼我的分數又被扣，你根本沒有認真看", "老師", "不太熟", "期中報告成績公布", "想請老師重新確認分數", "指定句"),
    ("教授+中性請假", "我下週三的課想請假，可以嗎？", "教授", "", "", "", "自編句"),
    ("客戶+催促", "請問報價單什麼時候可以給我們？", "客戶", "合作中", "下週一要開內部會議", "希望週五前收到報價單", "自編句＋情境＋目標"),
    ("學長姐+拒絕", "這週六的聚餐我沒辦法去", "學長", "", "", "", "自編句"),
    ("同學+催促", "你那部分到底好了沒", "組員", "普通朋友", "明天下午就要報告，今晚要整合投影片", "今晚十點前收到他的部分", "指定句（敬語模式應為關）"),
]
BOOKISH = ["抽空", "撥冗", "煩請", "惟", "敬請", "特此", "懇請", "勞請", "不吝", "恕難", "的說"]
COURTESY = ["老師好", "老師您好", "教授好", "您好", "學長好", "學姐好", "謝謝", "感謝", "打擾", "麻煩", "不好意思", "抱歉"]
PROMISE = ["我會", "保證", "一定", "絕對", "準時繳交", "準時交"]
EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")


def load():
    return {json.loads(l)["key"]: json.loads(l) for l in RAW.read_text(encoding="utf-8").splitlines() if l.strip()} if RAW.exists() else {}


def main():
    if config.is_demo_mode():
        sys.exit("沒有金鑰，無法做真實檢查")
    # 重現當時的結果：用當時的提示詞，且不做後來加上的 added_spans 規則過濾
    # （放在 main() 裡，別的腳本 import 這個檔案時不會被改動 pipeline）
    # 之後新增的「關係三級」介面：快照提示詞不認得 relationship，這裡補上相容層（未指定時提示詞與當時完全相同）
    from tone_translator import strategies_v2 as _now
    new_prompt.RELATIONSHIPS, new_prompt.RELATION_LABELS = _now.RELATIONSHIPS, _now.RELATION_LABELS
    for _name in ("build_rewrite_system", "build_lively_system", "build_regenerate_system"):
        if hasattr(new_prompt, _name):
            setattr(new_prompt, _name, (lambda f: lambda *a, **k: f(*a[:f.__code__.co_argcount]))(getattr(new_prompt, _name)))
    pipeline.strategies_v2 = new_prompt
    pipeline.filter_spans = lambda spans, context: (spans, 0)
    model = config.get_model()
    cache = {k: v for k, v in load().items() if v["model"] == model}
    real_generate = llm.generate
    n_calls = 0

    def cached_generate(system, user, schema):
        """包住 llm.generate：同樣的輸入讀快取，否則呼叫並立刻存檔；429 直接中止。"""
        nonlocal n_calls
        key = hashlib.sha256((system + "\n##\n" + user + "\n##\n" + schema.__name__).encode()).hexdigest()[:16]
        if key in cache:
            return schema.model_validate(cache[key]["data"])
        try:
            out = real_generate(system, user, schema)
        except llm.QuotaExceeded as e:
            sys.exit(f"429 中止：{e}（本次已呼叫 {n_calls} 次，已存的結果保留）")
        n_calls += 1
        rec = {"key": key, "model": model, "date": date.today().isoformat(), "schema": schema.__name__, "data": out.model_dump()}
        with open(RAW, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        cache[key] = rec
        print(f"  呼叫 {n_calls}：{schema.__name__}", flush=True)
        return out

    llm.generate = cached_generate
    rows = []
    for sid, text, target, relation, situation, goal, note in INPUTS:
        det = pipeline.detect_tone(text)
        new = pipeline.rewrite_text(text, det.tone, target, relation, situation, goal, det.has_threat_or_abuse)
        # 舊提示詞（v2b）：同一個語氣、同樣的輸入、都產生三版
        old = cached_generate(old_prompt.build_rewrite_system(det.tone, True),
                              old_prompt.build_user_input(text, target, relation, situation, goal), RewritesV2Old)
        ov, _ = pipeline._to_versions(old, True)
        v = new.versions
        get = lambda d, k, f="text": d[k][f] if k in d else ""  # noqa: E731
        # 按需活潑版（只有被擋掉時才測）
        on_demand, on_demand_spans, reminder = "", "", ""
        if new.lively_withheld:
            od = pipeline.lively_text(text, det.tone, target, relation, situation, goal, honorific_mode=True)
            on_demand = od.versions["lively"]["text"]
            on_demand_spans = json.dumps(od.versions["lively"]["added_spans"], ensure_ascii=False)
            reminder = next(n for n in od.notices if "提醒" in n)
        # 手動覆寫測試（只對同學那組：把敬語模式手動切成開）
        ov_text = ""
        if sid.startswith("同學"):
            r2 = pipeline.rewrite_text(text, det.tone, target, relation, situation, goal, honorific_override=True)
            ov_text = f"[敬語開] 溫和：{r2.versions['gentle']['text']}｜正式：{r2.versions['formal']['text']}｜活潑：{r2.versions['lively']['text']}"
        all_spans = [s for k in v for s in v[k]["added_spans"]]
        rows.append({
            "說明": "目測檢查，非正式評估", "id": sid, "輸入類型": note, "原句": text, "對象": target, "關係": relation,
            "情境": situation, "目標": goal, "偵測語氣": new.tone_name, "辱罵或威脅旗標": det.has_threat_or_abuse,
            "新:敬語模式": new.honorific_mode, "新:對象類型": new.target_type, "新:敬語來源": new.honorific_source,
            "新:活潑版被擋": new.lively_withheld,
            "舊v2b溫和": get(ov, "gentle"), "新溫和": get(v, "gentle"),
            "舊v2b正式": get(ov, "formal"), "新正式": get(v, "formal"),
            "舊v2b活潑": get(ov, "lively"), "新活潑": get(v, "lively"),
            "新溫和_added_spans": json.dumps(get(v, "gentle", "added_spans") or [], ensure_ascii=False),
            "新正式_added_spans": json.dumps(get(v, "formal", "added_spans") or [], ensure_ascii=False),
            "新活潑_added_spans": json.dumps(get(v, "lively", "added_spans") or [], ensure_ascii=False),
            "舊溫和_added_spans": json.dumps(ov["gentle"]["added_spans"], ensure_ascii=False),
            "舊正式_added_spans": json.dumps(ov["formal"]["added_spans"], ensure_ascii=False),
            "舊活潑_added_spans": json.dumps(ov["lively"]["added_spans"], ensure_ascii=False),
            "按需活潑版": on_demand, "按需活潑版_added_spans": on_demand_spans, "按需活潑版附的提醒": reminder,
            "手動覆寫測試": ov_text,
            "新v2丟棄的added_spans數": new.dropped_spans,
            # ---- 以下是關鍵字比對，只是幫忙目視，不是判斷 ----
            "輔助:新溫和有致謝詞": any(w in get(v, "gentle") for w in ["謝謝", "感謝"]),
            "輔助:新溫和／活潑含書面詞": "、".join(sorted({w for k in ("gentle", "lively") for w in BOOKISH if w in get(v, k)})),
            "輔助:新正式含書面詞": "、".join(sorted({w for w in BOOKISH if w in get(v, "formal")})),
            "輔助:新版本含承諾關鍵字": "、".join(sorted({w for k in v for w in PROMISE if w in v[k]["text"]})),
            "輔助:added_spans含客套話": "、".join(sorted({s for s in all_spans if any(w in s for w in COURTESY)})),
            "輔助:新活潑表情符號數": len(EMOJI.findall(get(v, "lively"))),
            "模型": model,
        })
    llm.generate = real_generate
    write_csv(pd.DataFrame(rows), OUT)
    print(f"結果檔 {OUT.name}；本次呼叫 {n_calls} 次；模型 {model}")


if __name__ == "__main__":
    main()
