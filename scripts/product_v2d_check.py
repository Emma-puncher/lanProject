"""第三輪調整（added_spans 規則過濾＋稱呼規則）的「目測檢查」，不是正式評估。

輸入與上一輪（product_v2c_check）相同的 5 個。語氣判斷的結果直接讀上一輪的快取（提示詞沒變），
其餘（新提示詞的改寫、老師那組的按需活潑版、同學那組的手動覆寫）重新呼叫。
並排：上一輪（v2c）的輸出、本輪的輸出，以及 added_spans「過濾前（模型自評）」與「過濾後」。
執行：.venv/bin/python scripts/product_v2d_check.py
"""
import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from product_v2c_check import INPUTS  # noqa: E402  與上一輪完全相同的 5 個輸入
from _replay_guard import write_csv  # noqa: E402  重播時不覆寫既有結果
from tone_translator import config, llm, pipeline  # noqa: E402

PREV_RAW = ROOT / "results" / "product_v2c_check_raw.jsonl"   # 唯讀：只用來取語氣判斷的快取
PREV_CSV = ROOT / "results" / "product_v2c_check.csv"         # 唯讀：上一輪的輸出
RAW = ROOT / "results" / "product_v2d_check_raw.jsonl"
OUT = ROOT / "results" / "product_v2d_check.csv"
BAD_TITLES = ["客戶好", "客戶您好", "組員好", "組員您好", "同事好", "同事您好", "同學好", "同學您好"]


def load(path):
    return {json.loads(l)["key"]: json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()} if path.exists() else {}


def main():
    if config.is_demo_mode():
        sys.exit("沒有金鑰，無法做真實檢查")
    model = config.get_model()
    cache = {k: v for k, v in {**load(PREV_RAW), **load(RAW)}.items() if v["model"] == model}
    real_generate = llm.generate
    n_calls, captured = 0, []

    def cached_generate(system, user, schema):
        nonlocal n_calls
        key = hashlib.sha256((system + "\n##\n" + user + "\n##\n" + schema.__name__).encode()).hexdigest()[:16]
        if key in cache:
            out = schema.model_validate(cache[key]["data"])
        else:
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
        captured.append(out)       # 記下模型的原始輸出，才能比較過濾前後
        return out

    llm.generate = cached_generate
    prev = pd.read_csv(PREV_CSV).fillna("").set_index("id")
    j = lambda x: json.dumps(x, ensure_ascii=False)  # noqa: E731
    rows = []
    for sid, text, target, relation, situation, goal, note in INPUTS:
        det = pipeline.detect_tone(text)
        captured.clear()
        new = pipeline.rewrite_text(text, det.tone, target, relation, situation, goal, det.has_threat_or_abuse)
        raw = captured[-1]                                  # 模型的原始輸出（過濾前）
        v = new.versions
        get = lambda k, f="text": v[k][f] if k in v else ("" if f == "text" else [])  # noqa: E731
        raw_spans = {k: getattr(raw, k).added_spans for k in ("gentle", "formal", "lively")}
        on_demand = od_before = od_after = reminder = ""
        od_filtered = ""
        if new.lively_withheld:
            captured.clear()
            od = pipeline.lively_text(text, det.tone, target, relation, situation, goal, honorific_mode=True)
            on_demand, od_before, od_after = od.versions["lively"]["text"], j(captured[-1].added_spans), j(od.versions["lively"]["added_spans"])
            od_filtered, reminder = od.filtered_spans, next(n for n in od.notices if "提醒" in n)
        ov_text = ""
        if sid.startswith("同學"):
            r2 = pipeline.rewrite_text(text, det.tone, target, relation, situation, goal, honorific_override=True)
            ov_text = f"[敬語開] 溫和：{r2.versions['gentle']['text']}｜正式：{r2.versions['formal']['text']}｜活潑：{r2.versions['lively']['text']}"
        p = prev.loc[sid]
        rows.append({
            "說明": "目測檢查，非正式評估", "id": sid, "輸入類型": note, "原句": text, "對象": target, "關係": relation,
            "情境": situation, "目標": goal, "偵測語氣": new.tone_name,
            "敬語模式": new.honorific_mode, "對象類型": new.target_type, "活潑版被擋": new.lively_withheld,
            "上一輪(v2c)溫和": p["新溫和"], "本輪溫和": get("gentle"),
            "上一輪(v2c)正式": p["新正式"], "本輪正式": get("formal"),
            "上一輪(v2c)活潑": p["新活潑"], "本輪活潑": get("lively"),
            "上一輪(v2c)溫和_added_spans": p["新溫和_added_spans"], "上一輪(v2c)正式_added_spans": p["新正式_added_spans"], "上一輪(v2c)活潑_added_spans": p["新活潑_added_spans"],
            "本輪溫和_過濾前": j(raw_spans["gentle"]), "本輪溫和_過濾後": j(get("gentle", "added_spans")),
            "本輪正式_過濾前": j(raw_spans["formal"]), "本輪正式_過濾後": j(get("formal", "added_spans")),
            "本輪活潑_過濾前": j(raw_spans["lively"]), "本輪活潑_過濾後": j(get("lively", "added_spans")),
            "規則過濾數": new.filtered_spans, "非子字串丟棄數": new.dropped_spans,
            "按需活潑版": on_demand, "按需活潑版_added_spans_過濾前": od_before, "按需活潑版_added_spans_過濾後": od_after,
            "按需活潑版_規則過濾數": od_filtered, "按需活潑版附的提醒": reminder, "手動覆寫測試": ov_text,
            "輔助:各版本開頭（看稱呼）": "｜".join(get(k)[:6] for k in ("gentle", "formal", "lively")),
            "輔助:出現泛稱當稱呼": "、".join(sorted({w for k in v for w in BAD_TITLES if w in v[k]["text"]} | {w for w in BAD_TITLES if w in ov_text})),
            "模型": model,
        })
    llm.generate = real_generate
    write_csv(pd.DataFrame(rows), OUT)
    print(f"結果檔 {OUT.name}；本次呼叫 {n_calls} 次；模型 {model}")


if __name__ == "__main__":
    main()
