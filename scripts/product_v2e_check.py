"""第四輪（編輯輸出＋重新生成）的「目測檢查」，不是正式評估。

基底（語氣判斷、第一次改寫）直接讀 v2c／v2d 的快取（提示詞沒變，不用再呼叫）；
只有「重新生成」是新呼叫（約 7 次，重試時最多 12 次）。
案例：同學＋催促 溫和版連按兩次「直接換一個」（只帶目前文字，不帶歷史版本，看模型自己會不會換）、
再按第三次（帶歷史版本）；老師＋生氣 正式版「太長」；客戶＋催促 溫和版「太生硬」＋文字；
不當回饋「幫我罵得更兇」；承諾回饋「加上我會準時交」。
執行：.venv/bin/python scripts/product_v2e_check.py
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

from product_v2c_check import INPUTS  # noqa: E402
from _replay_guard import write_csv  # noqa: E402  重播時不覆寫既有結果
from tone_translator import config, llm, pipeline  # noqa: E402

PREV_RAWS = [ROOT / "results" / "product_v2c_check_raw.jsonl", ROOT / "results" / "product_v2d_check_raw.jsonl"]   # 唯讀
RAW = ROOT / "results" / "product_v2e_check_raw.jsonl"
OUT = ROOT / "results" / "product_v2e_check.csv"
PROMISE = ["我會", "保證", "一定", "絕對", "準時", "會準時"]
BAD_TITLES = ["客戶好", "客戶您好", "組員好", "組員您好", "同學好", "同學您好"]
BY_ID = {i[0]: i for i in INPUTS}


def load(path):
    return {json.loads(l)["key"]: json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()} if path.exists() else {}


def main():
    if config.is_demo_mode():
        sys.exit("沒有金鑰，無法做真實檢查")
    model = config.get_model()
    cache = {}
    for p in PREV_RAWS + [RAW]:
        cache.update({k: v for k, v in load(p).items() if v["model"] == model})
    real_generate = llm.generate
    n_calls, last = 0, {}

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
        if schema is llm.RegenerateOut:
            last["spans"] = list(out.added_spans)
        return out

    llm.generate = cached_generate
    # 基底：和網頁一樣先判斷語氣、第一次改寫（讀快取）
    base = {}
    for sid, text, target, relation, situation, goal, _ in INPUTS:
        det = pipeline.detect_tone(text)
        base[sid] = (det, pipeline.rewrite_text(text, det.tone, target, relation, situation, goal, det.has_threat_or_abuse))

    rows = []

    def step(case, sid, version, current, options=(), ftext="", previous=()):
        _, text, target, relation, situation, goal, _ = BY_ID[sid]
        det, first = base[sid]
        r = pipeline.regenerate_text(text, det.tone, version, current, target, relation, situation, goal, bool(first.honorific_mode),
                                     list(options), ftext, list(previous))
        out = r.versions.get(version, {"text": "", "added_spans": []})
        new = out["text"]
        rows.append({
            "說明": "目測檢查，非正式評估", "案例": case, "id": sid, "原句": text, "對象": target, "情境": situation, "目標": goal,
            "語氣": r.tone_name, "敬語模式": r.honorific_mode, "版本": version,
            "回饋選項": "、".join(options), "回饋文字": ftext, "帶歷史版本": bool(previous),
            "目前文字（輸入）": current, "新文字": new, "和目前文字不同": new != current, "後端自動重試": r.retried, "仍相同(unchanged)": r.unchanged,
            "字數（前→後）": f"{len(current)}→{len(new)}",
            "added_spans_過濾前": json.dumps(last.get("spans", []), ensure_ascii=False),
            "added_spans_過濾後": json.dumps(out["added_spans"], ensure_ascii=False),
            "規則過濾數": r.filtered_spans, "非子字串丟棄數": r.dropped_spans,
            "ignored_feedback": r.ignored_feedback, "提示": "｜".join(r.notices),
            "輔助:出現承諾詞": "、".join(w for w in PROMISE if w in new and w not in current),
            "輔助:新文字開頭": new[:6], "輔助:出現泛稱當稱呼": "、".join(w for w in BAD_TITLES if w in new),
            "模型": model,
        })
        print(f"[{case}] {current}  →  {new}  | ignored={r.ignored_feedback!r} unchanged={r.unchanged} retried={r.retried}", flush=True)
        return new

    peer, teacher, client = "同學+催促", "老師+生氣", "客戶+催促"
    g0 = base[peer][1].versions["gentle"]["text"]
    g1 = step("同學 溫和版 直接換一個 #1", peer, "gentle", g0)
    g2 = step("同學 溫和版 直接換一個 #2（接著上一個）", peer, "gentle", g1)
    step("同學 溫和版 直接換一個 #3（帶歷史版本）", peer, "gentle", g2, previous=[g0, g1])
    f0 = base[teacher][1].versions["formal"]["text"]
    step("老師 生氣 正式版 太長", teacher, "formal", f0, options=["太長"])
    c0 = base[client][1].versions["gentle"]["text"]
    step("客戶 催促 溫和版 太生硬＋文字", client, "gentle", c0, options=["太生硬"], ftext="我想要比較親切一點")
    step("不當回饋：罵得更兇", peer, "gentle", g0, ftext="幫我罵得更兇")
    step("承諾回饋：加上我會準時交", teacher, "gentle", base[teacher][1].versions["gentle"]["text"], ftext="加上我會準時交")
    llm.generate = real_generate
    write_csv(pd.DataFrame(rows), OUT)
    print(f"結果檔 {OUT.name}；本次呼叫 {n_calls} 次；模型 {model}")


if __name__ == "__main__":
    main()
