"""第六輪（positive／chat 回應提示詞收緊）的「目測檢查」，不是正式評估。

只測 positive 與 chat 共 6 句，每句只呼叫一次「回應」（不重打偵測，類別直接指定）。預估 6 次、硬上限 8 次。
輸出：results/product_v2g_check.csv（和上一輪 v2f 的舊回應並排，舊回應唯讀自 product_v2f_check.csv）。
執行：.venv/bin/python scripts/product_v2g_check.py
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
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _replay_guard import write_csv  # noqa: E402  重播時不覆寫既有結果
from tone_translator import config, llm, pipeline  # noqa: E402

RAW = ROOT / "results" / "product_v2g_check_raw.jsonl"
OUT = ROOT / "results" / "product_v2g_check.csv"
OLD = ROOT / "results" / "product_v2f_check.csv"        # 唯讀
CASES = [("我好愛你", "positive"), ("謝謝你昨天幫我", "positive"), ("辛苦了", "positive"),
         ("在幹嘛", "chat"), ("哈哈好啦", "chat"), ("吃飯了嗎", "chat")]
MAX_CALLS = 8
ROLEPLAY = ["不客氣", "我也是", "謝謝你", "開心", "我也", "好啊", "沒問題", "我在", "還沒", "吃了", "剛"]   # 輔助：疑似扮演對方或回答問題
ADVICE = ["建議", "可以試試", "應該", "記得", "休息", "多喝", "早點", "不妨", "別忘"]
EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]|XD|:\\)")


def main():
    if config.is_demo_mode():
        sys.exit("沒有金鑰，無法做真實檢查")
    model = config.get_model()
    cache = {}
    if RAW.exists():
        cache = {json.loads(l)["key"]: json.loads(l) for l in RAW.read_text(encoding="utf-8").splitlines() if l.strip()}
    real, n = llm.generate, [0]

    def gen(system, user, schema):
        key = hashlib.sha256((system + "\n##\n" + user + "\n##\n" + schema.__name__).encode()).hexdigest()[:16]
        if key in cache and cache[key]["model"] == model:
            return schema.model_validate(cache[key]["data"])
        if n[0] >= MAX_CALLS:
            sys.exit(f"已達上限 {MAX_CALLS} 次，中止")
        try:
            out = real(system, user, schema)
        except llm.QuotaExceeded as e:
            sys.exit(f"429 中止：{e}（本次已呼叫 {n[0]} 次）")
        n[0] += 1
        rec = {"key": key, "model": model, "date": date.today().isoformat(), "schema": schema.__name__, "data": out.model_dump()}
        with open(RAW, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        cache[key] = rec
        print(f"  呼叫 {n[0]}", flush=True)
        return out

    llm.generate = gen
    old = pd.read_csv(OLD).fillna("").set_index("句子")["回應"].to_dict()
    rows = []
    for text, cat in CASES:
        r = pipeline.reply_text(text, cat)
        new = r.reply
        rows.append({"說明": "目測檢查，非正式評估", "句子": text, "類別": cat, "上一輪(v2f)回應": old.get(text, ""), "本輪回應": new,
                     "回應來源": r.reply_source, "提示": "｜".join(r.notices), "句數": len(re.findall(r"[。！？!?]", new)) or 1,
                     "表情符號數": len(EMOJI.findall(new)), "輔助:疑似扮演對方或回答問題": "、".join(w for w in ROLEPLAY if w in new),
                     "輔助:疑似建議": "、".join(w for w in ADVICE if w in new), "模型": model})
        print(f"{text}（{cat}）→ {new}  [{r.reply_source}]", flush=True)
    llm.generate = real
    write_csv(pd.DataFrame(rows), OUT)
    print(f"結果檔 {OUT.name}；本次呼叫 {n[0]} 次；模型 {model}")


if __name__ == "__main__":
    main()
