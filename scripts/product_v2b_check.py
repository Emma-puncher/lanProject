"""產品提示詞 v2 小幅調整後（v2b）的「目測檢查」，不是正式評估。

輸入：和 product_v2_check 相同的 5 個，加 3 個自編的新輸入（生氣不填欄位、委屈、拒絕且有填目標）。
舊 v2 的結果與語氣判斷直接讀 results/product_v2_check_raw.jsonl（唯讀；語氣判斷的提示詞沒有改）；
新 v2 重新呼叫，存進 results/product_v2b_check_raw.jsonl，並排輸出 results/product_v2b_check.csv。
新的 3 個輸入沒有舊 v2 結果（舊版提示詞沒有跑過它們）。

執行：.venv/bin/python scripts/product_v2b_check.py
"""
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import strategies_v2b_snapshot as strategies_v2  # noqa: E402  快照：與當時的提示詞相同，快取才會命中
from _replay_guard import write_csv  # noqa: E402  重播時不覆寫既有結果
from tone_translator import config, llm, pipeline  # noqa: E402

OLD_RAW = ROOT / "results" / "product_v2_check_raw.jsonl"   # 唯讀
NEW_RAW = ROOT / "results" / "product_v2b_check_raw.jsonl"
OUT = ROOT / "results" / "product_v2b_check.csv"
BOOKISH = ["抽空", "撥冗", "煩請", "惟", "敬請", "特此", "懇請", "勞請", "不吝", "恕難"]
TAILS = ["的說"]   # 目視輔助：怪的網路尾巴

test = pd.read_csv(ROOT / "data" / "labeled.csv", encoding="utf-8-sig").set_index("id")
INPUTS = [("自編催促", "你那部分好了沒？大家都在等你欸", "明天是分組報告，今天是小組定的完成期限", "希望他今天回覆", "舊輸入（自編句＋情境＋目標）")]
INPUTS += [(i, test.loc[i, "text"], "", "", "舊輸入（測試集句子，只當檢查）") for i in ["M185", "M093", "M096", "M094"]]
INPUTS += [
    ("新-生氣", "你又沒問我就把我的筆電拿去用，真的很不爽", "", "", "新輸入（自編，生氣，不填欄位）"),
    ("新-委屈", "我整個週末都在幫你整理資料，結果你連一句謝謝都沒有", "", "", "新輸入（自編，委屈）"),
    ("新-拒絕", "這週五我沒辦法去", "社團要辦聚餐", "想讓對方知道我下次還想參加", "新輸入（自編，拒絕＋情境＋目標）"),
]
V2B_SHA = hashlib.sha256(strategies_v2.build_rewrite_system(1, True).encode()).hexdigest()[:12]


def load(path):
    if not path.exists():
        return {}
    return {json.loads(l)["key"]: json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()}


def main():
    if config.is_demo_mode():
        sys.exit("沒有金鑰，無法做真實檢查")
    model = config.get_model()
    old = {k: v for k, v in load(OLD_RAW).items() if v["model"] == model}
    new = {k: v for k, v in load(NEW_RAW).items() if v["model"] == model and v.get("prompt_sha") == V2B_SHA}
    n_calls = 0

    def new_step(key, fn):
        nonlocal n_calls
        if key in new:
            return new[key]["data"]
        try:
            data = fn().model_dump()
        except llm.QuotaExceeded as e:
            sys.exit(f"429 中止：{e}（本次已呼叫 {n_calls} 次，已存的結果保留）")
        n_calls += 1
        rec = {"key": key, "model": model, "date": date.today().isoformat(), "prompt_sha": V2B_SHA, "data": data}
        with open(NEW_RAW, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        new[key] = rec
        print(f"  完成 {key}（本次第 {n_calls} 次呼叫）", flush=True)
        return data

    rows = []
    for sid, text, situation, goal, note in INPUTS:
        # 語氣判斷：舊輸入讀舊快取（同一個提示詞），新輸入才呼叫
        det = old[f"{sid}|detect"]["data"] if f"{sid}|detect" in old else new_step(
            f"{sid}|detect", lambda: llm.generate(strategies_v2.DETECT_SYSTEM, f"句子：{text}", llm.ToneDetection))
        tone = det["tone"]
        user = strategies_v2.build_user_input(text, "", "", situation, goal)
        v2b = new_step(f"{sid}|v2b", lambda: llm.generate(strategies_v2.build_rewrite_system(tone, True), user, llm.RewritesV2))
        nv, ndrop = pipeline._to_versions(llm.RewritesV2.model_validate(v2b), True)
        ov, odrop = (pipeline._to_versions(llm.RewritesV2.model_validate(old[f"{sid}|v2"]["data"]), True)
                     if f"{sid}|v2" in old else (None, None))

        def g(v, k, f):  # 取舊 v2 的欄位；沒有就空白
            return v[k][f] if v else ""

        def sp(v, k):
            return json.dumps(v[k]["added_spans"], ensure_ascii=False) if v else ""

        found = sorted({w for k in ("gentle", "lively") for w in BOOKISH + TAILS if w in nv[k]["text"]})
        rows.append({
            "說明": "目測檢查，非正式評估", "id": sid, "輸入類型": note, "原句": text, "情境": situation, "目標": goal,
            "偵測語氣": strategies_v2.TONES[tone], "辱罵或威脅旗標": det["has_threat_or_abuse"],
            "舊v2溫和": g(ov, "gentle", "text"), "新v2溫和": nv["gentle"]["text"],
            "舊v2正式": g(ov, "formal", "text"), "新v2正式": nv["formal"]["text"],
            "舊v2活潑": g(ov, "lively", "text"), "新v2活潑": nv["lively"]["text"],
            "舊v2溫和_added_spans": sp(ov, "gentle"), "新v2溫和_added_spans": sp(nv, "gentle"),
            "舊v2正式_added_spans": sp(ov, "formal"), "新v2正式_added_spans": sp(nv, "formal"),
            "舊v2活潑_added_spans": sp(ov, "lively"), "新v2活潑_added_spans": sp(nv, "lively"),
            "新v2丟棄的added_spans數": ndrop,
            "新v2溫和／活潑含書面詞或「的說」（關鍵字比對，僅供目視）": "、".join(found),
            "模型": model,
        })
    write_csv(pd.DataFrame(rows), OUT)
    print(f"結果檔 {OUT.name}；本次呼叫 {n_calls} 次；模型 {model}")


if __name__ == "__main__":
    main()
