"""檢查腳本重播時的保護：不覆寫既有結果。

規則：要寫入的結果檔如果已存在，而新內容與現有檔案不同，就不覆寫，改寫到 scripts/_replay_out/，
並印出「與現有結果不同，未覆寫」；內容相同就不需要寫入；檔案不存在（第一次執行）才直接寫到 results/。
"""
from pathlib import Path

REPLAY_DIR = Path(__file__).resolve().parent / "_replay_out"


def write_csv(df, path: Path) -> Path:
    """把 DataFrame 存成 UTF-8 with BOM 的 CSV（和各腳本原本的寫法相同），但遵守上面的規則。回傳實際寫入的位置（相同則回傳原檔）。"""
    new_bytes = b"\xef\xbb\xbf" + df.to_csv(index=False).encode("utf-8")
    path = Path(path)
    if not path.exists():
        path.write_bytes(new_bytes)
        print(f"已寫入新結果檔：{path.name}")
        return path
    if path.read_bytes() == new_bytes:
        print(f"與現有結果相同，不需寫入：{path.name}")
        return path
    REPLAY_DIR.mkdir(exist_ok=True)
    out = REPLAY_DIR / path.name
    out.write_bytes(new_bytes)
    print(f"⚠ 與現有結果不同，未覆寫 results/{path.name}；新內容寫到 {out.relative_to(REPLAY_DIR.parent.parent)}")
    return out
