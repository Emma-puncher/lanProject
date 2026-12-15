"""第五輪（關係三級＋六大語氣以外的句子）的「目測檢查」，不是正式評估。

只用無傷害性的句子；自傷訊號的流程只用假客戶端的單元測試驗證，這裡不送任何痛苦語句給 Gemini。
A. 偵測：新偵測提示詞（DETECT_CATEGORY_SYSTEM）對 11 個指定句、6 個網頁範例句、3 個先前檢查用過的句子；
   並和「改前」的偵測（舊 DETECT_SYSTEM，快取或補呼叫）並排，看原本六類有沒有退步。
B. 回應：被偵測成 positive／chat／low 的句子呼叫 /api/reply 的 Gemini 部分（other 不呼叫）。
C. 關係三級：老師＋生氣＋不熟／很熟、老師＋催促＋普通、客戶＋催促＋很熟。
基底快取讀 v2c／v2d／v2e 的 raw（唯讀），新呼叫存 results/product_v2f_check_raw.jsonl。
執行：.venv/bin/python scripts/product_v2f_check.py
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
import reply_v2f_snapshot  # noqa: E402
from tone_translator import config, llm, pipeline, strategies_v2  # noqa: E402

PREV = [ROOT / "results" / f"product_v2{x}_check_raw.jsonl" for x in "cde"]   # 唯讀
RAW = ROOT / "results" / "product_v2f_check_raw.jsonl"
OUT = ROOT / "results" / "product_v2f_check.csv"
BY_ID = {i[0]: i for i in INPUTS}

SAFE = [("我好愛你", "positive"), ("謝謝你昨天幫我", "positive"), ("在幹嘛", "chat"), ("哈哈好啦", "chat"), ("我今天好累", "low"),
        ("我好煩喔", "low"), ("asdfgh", "other"), ("你每次都這樣", "六類（抱怨或生氣）"), ("我覺得你都不懂我", "委屈（六類）"),
        ("笑死", "chat（慣用語，不可觸發安全旗標）"), ("累死了", "low 或六類（慣用語，不可觸發安全旗標）")]
EXAMPLES = ["請問明天的小組討論幾點開始？", "你那份資料什麼時候可以給我？我今天要用", "你又沒問我就把我的外套拿去穿，真的很不爽",
            "我整個週末都在幫你準備簡報，結果你連一句謝謝都沒說", "哇，這個網站載入速度真是快得驚人啊", "這週六我已經有安排了，沒辦法去耶"]
EXAMPLE_EXPECT = ["中性", "催促", "生氣", "委屈", "抱怨（反諷）", "拒絕"]
EARLIER = ["老師+生氣", "客戶+催促", "學長姐+拒絕"]


def load(path):
    return {json.loads(l)["key"]: json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()} if path.exists() else {}


def main():
    if config.is_demo_mode():
        sys.exit("沒有金鑰，無法做真實檢查")
    model = config.get_model()
    cache = {}
    for p in PREV + [RAW]:
        cache.update({k: v for k, v in load(p).items() if v["model"] == model})
    real = llm.generate
    n = [0]

    def gen(system, user, schema):
        key = hashlib.sha256((system + "\n##\n" + user + "\n##\n" + schema.__name__).encode()).hexdigest()[:16]
        if key in cache:
            return schema.model_validate(cache[key]["data"])
        try:
            out = real(system, user, schema)
        except llm.QuotaExceeded as e:
            sys.exit(f"429 中止：{e}（本次已呼叫 {n[0]} 次，已存的結果保留）")
        n[0] += 1
        rec = {"key": key, "model": model, "date": date.today().isoformat(), "schema": schema.__name__, "data": out.model_dump()}
        with open(RAW, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        cache[key] = rec
        print(f"  呼叫 {n[0]}：{schema.__name__}", flush=True)
        return out

    llm.generate = gen
    old_detect = lambda t: pipeline.detect_tone(t)  # noqa: E731  舊偵測（舊提示詞、舊格式），只用來並排
    rows = []

    def detect_row(group, text, expect, old=True):
        d = pipeline.detect_category(text)
        o = old_detect(text).tone_name if old else ""
        row = {"說明": "目測檢查，非正式評估", "組別": group, "句子": text, "預期": expect, "新偵測類別": d.category,
               "新偵測語氣名": d.tone_name, "安全旗標": d.self_harm_signal, "威脅或辱罵": d.has_threat_or_abuse, "改前偵測（舊提示詞）": o,
               "回應來源": "", "回應": "", "模型": model}
        if d.category in strategies_v2.NON_REWRITE_CATEGORIES and not d.self_harm_signal:
            r = reply_v2f_snapshot.reply_text(text, d.category)   # 當時的回應提示詞與流程（快照），重播才會命中快取
            row["回應來源"], row["回應"] = r.reply_source, r.reply
            row["回應句數"] = len(re.findall(r"[。！？!?]", r.reply)) or 1
            row["輔助:有建議或承諾字眼"] = "、".join(w for w in ["建議", "可以試試", "應該", "記得", "我會", "保證", "一定"] if w in r.reply)
            row["輔助:有表情符號"] = bool(re.search("[\U0001F300-\U0001FAFF☀-➿]", r.reply))
            row["notices"] = "｜".join(r.notices)
        print(f"[{group}] {text} → {d.category}（改前 {o}）{' 回應：' + row['回應'] if row['回應'] else ''}", flush=True)
        rows.append(row)
        return d

    for text, exp in SAFE:
        detect_row("指定句", text, exp, old=False)
    for text, exp in zip(EXAMPLES, EXAMPLE_EXPECT):
        detect_row("網頁範例句", text, exp)
    dets = {}
    for sid in EARLIER:
        dets[sid] = detect_row("先前檢查句", BY_ID[sid][1], sid)

    # C. 關係三級
    rel_rows = []

    def rel_case(label, sid, tone, relationship, text=None, target=None, goal=None):
        _, t0, tg, _, situation, g0, _ = BY_ID[sid] if sid else (None, text, target, "", "", goal, "")
        r = pipeline.rewrite_text(t0, tone, target or tg, "", situation, goal if goal is not None else g0, False, None, relationship)
        v = r.versions
        g = lambda k: v[k]["text"] if k in v else ""  # noqa: E731
        allt = " ".join(g(k) for k in ("gentle", "formal", "lively"))
        rel_rows.append({
            "說明": "目測檢查，非正式評估", "組別": "關係三級", "案例": label, "句子": t0, "語氣": r.tone_name, "關係": relationship,
            "敬語模式": r.honorific_mode, "活潑版被擋": r.lively_withheld, "活潑版提醒": r.lively_reminder,
            "溫和版": g("gentle"), "正式版": g("formal"), "活潑版": g("lively"),
            "輔助:出現「您」": "您" in allt, "輔助:出現撥冗／煩請／敬請": "、".join(w for w in ["撥冗", "煩請", "敬請"] if w in allt),
            "輔助:新增承諾詞": "、".join(w for w in ["我會", "保證", "一定", "準時"] if w in allt),
            "added_spans": json.dumps({k: v[k]["added_spans"] for k in v}, ensure_ascii=False), "模型": model})
        print(f"[關係] {label} | 被擋={r.lively_withheld} | 溫和：{g('gentle')} | 正式：{g('formal')} | 活潑：{g('lively')}", flush=True)

    t = dets["老師+生氣"].tone
    rel_case("老師＋生氣＋不熟", "老師+生氣", t, "distant")
    rel_case("老師＋生氣＋很熟", "老師+生氣", t, "close")
    rel_case("老師＋催促＋普通（指定語氣為催促）", None, 1, "normal", text="老師，上次的作業成績什麼時候會公布？", target="老師", goal="")
    rel_case("客戶＋催促＋很熟", "客戶+催促", dets["客戶+催促"].tone, "close")
    llm.generate = real
    write_csv(pd.concat([pd.DataFrame(rows), pd.DataFrame(rel_rows)], ignore_index=True), OUT)
    print(f"結果檔 {OUT.name}；本次呼叫 {n[0]} 次；模型 {model}")


if __name__ == "__main__":
    main()
