"""產品提示詞 v2 的「目測檢查」（不是正式評估，不要把這裡的數字寫成評估結果）。

做法：5 個輸入各做 1 次語氣判斷，再用「同一個語氣」分別呼叫 v1（strategies.py，凍結）與 v2（strategies_v2.py）的改寫提示詞，
並排存成 results/product_v2_check.csv。每筆結果立刻存進 results/product_v2_check_raw.jsonl（含模型、日期），重跑會讀快取。
測試集的 3 個句子（M185、M093、M096、M094）只用來檢查，不用來調提示詞。

執行：.venv/bin/python scripts/product_v2_check.py
"""
import csv
import json
import sys
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _replay_guard import write_csv  # noqa: E402  重播時不覆寫既有結果
from tone_translator import config, llm, pipeline, strategies, strategies_v2  # noqa: E402

RAW = ROOT / "results" / "product_v2_check_raw.jsonl"
OUT = ROOT / "results" / "product_v2_check.csv"
BOOKISH = ["抽空", "撥冗", "煩請", "惟", "敬請", "特此", "懇請", "勞請", "不吝", "恕難", "貴", "此事宜"]  # 目視輔助用的書面詞清單

test = pd.read_csv(ROOT / "data" / "labeled.csv", encoding="utf-8-sig").set_index("id")
# (編號, 原句, 情境, 目標, 說明)
INPUTS = [("自編催促", "你那部分好了沒？大家都在等你欸", "明天是分組報告，今天是小組定的完成期限", "希望他今天回覆", "自編句＋情境＋目標")]
INPUTS += [(i, test.loc[i, "text"], "", "", "測試集句子，只當檢查") for i in ["M185", "M093", "M096", "M094"]]


def load():
    if not RAW.exists():
        return {}
    return {json.loads(l)["key"]: json.loads(l) for l in RAW.read_text(encoding="utf-8").splitlines() if l.strip()}


def save(rec):
    with open(RAW, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def main():
    if config.is_demo_mode():
        sys.exit("沒有金鑰（.env 的 GEMINI_API_KEY），無法做真實檢查")
    model = config.get_model()
    cache = {k: v for k, v in load().items() if v["model"] == model}
    n_calls = 0

    def step(key, fn):
        """有快取就讀快取，否則呼叫並立刻存檔。429 直接中止。"""
        nonlocal n_calls
        if key in cache:
            return cache[key]["data"]
        try:
            data = fn().model_dump()
        except llm.QuotaExceeded as e:
            sys.exit(f"429 中止：{e}（已完成 {n_calls} 次呼叫，已存的結果保留在快取）")
        n_calls += 1
        rec = {"key": key, "model": model, "date": date.today().isoformat(), "data": data}
        save(rec)
        cache[key] = rec
        print(f"  完成 {key}（本次第 {n_calls} 次呼叫）", flush=True)
        return data

    rows = []
    for sid, text, situation, goal, note in INPUTS:
        det = step(f"{sid}|detect", lambda: llm.generate(strategies_v2.DETECT_SYSTEM, f"句子：{text}", llm.ToneDetection))
        tone = det["tone"]
        user_v1 = strategies.build_user_input(text, "", "", situation, goal)
        user_v2 = strategies_v2.build_user_input(text, "", "", situation, goal)
        # v1：凍結的策略式提示詞（含幽默版）；v2：產品提示詞（含活潑版）；兩者用同一個偵測到的語氣
        v1 = step(f"{sid}|v1", lambda: llm.generate(strategies.build_rewrite_system(tone, True), user_v1, llm.Rewrites))
        v2 = step(f"{sid}|v2", lambda: llm.generate(strategies_v2.build_rewrite_system(tone, True), user_v2, llm.RewritesV2))
        rv2 = llm.RewritesV2.model_validate(v2)
        versions, dropped = pipeline._to_versions(rv2, True)
        found = sorted({w for k in ("gentle", "lively") for w in BOOKISH if w in versions[k]["text"]})
        rows.append({
            "說明": "目測檢查，非正式評估", "id": sid, "輸入類型": note, "原句": text, "情境": situation, "目標": goal,
            "偵測語氣": strategies_v2.TONES[tone], "辱罵或威脅旗標": det["has_threat_or_abuse"],
            "v1溫和": v1["gentle"], "v1正式": v1["formal"], "v1幽默": v1["humor"],
            "v2溫和": versions["gentle"]["text"], "v2正式": versions["formal"]["text"], "v2活潑": versions["lively"]["text"],
            "v2溫和_added_spans": json.dumps(versions["gentle"]["added_spans"], ensure_ascii=False),
            "v2正式_added_spans": json.dumps(versions["formal"]["added_spans"], ensure_ascii=False),
            "v2活潑_added_spans": json.dumps(versions["lively"]["added_spans"], ensure_ascii=False),
            "v2丟棄的added_spans數": dropped,
            "v2溫和／活潑含書面詞（關鍵字比對，僅供目視）": "、".join(found),
            "模型": model,
        })
    write_csv(pd.DataFrame(rows), OUT)
    print(f"結果檔 {OUT.name}；本次呼叫 {n_calls} 次；模型 {model}")


if __name__ == "__main__":
    main()
