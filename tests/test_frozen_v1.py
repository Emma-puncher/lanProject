"""v1（Part B 實驗用提示詞）凍結檢查。

tone_translator/strategies.py 就是 v1。改了它，Part B 的提示詞雜湊會變、快取會失效，
報告就無法在不重打 API 的情況下重現。產品用的新提示詞請改 strategies_v2.py。
"""
import hashlib
from pathlib import Path

V1_SHA256 = "7093159530640ff74fae1fabf6de1a4cecfba8b770d300ef2c1558bd23b4db42"


def test_strategies_v1_is_frozen():
    path = Path(__file__).parent.parent / "tone_translator" / "strategies.py"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == V1_SHA256
