"""檢查腳本重播的保護：不覆寫既有結果（scripts/_replay_guard.py）。"""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import _replay_guard as g  # noqa: E402


def test_new_file_is_written_same_is_skipped_different_goes_elsewhere(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(g, "REPLAY_DIR", tmp_path / "out")
    target = tmp_path / "res.csv"
    df = pd.DataFrame({"a": ["中文", "x"], "b": [1, 2]})
    assert g.write_csv(df, target) == target and target.read_bytes().startswith(b"\xef\xbb\xbf")   # 第一次：直接寫
    original = target.read_bytes()
    assert g.write_csv(df, target) == target and "相同" in capsys.readouterr().out               # 相同：不寫
    out = g.write_csv(pd.DataFrame({"a": ["不同"], "b": [3]}), target)                            # 不同：不覆寫
    assert target.read_bytes() == original and out == tmp_path / "out" / "res.csv" and out.exists()
    assert "與現有結果不同，未覆寫" in capsys.readouterr().out


def test_every_check_script_uses_the_guard():
    for p in sorted((Path(__file__).resolve().parent.parent / "scripts").glob("product_v2*_check.py")):
        s = p.read_text(encoding="utf-8")
        assert "write_csv(" in s and ".to_csv(" not in s, p.name
