# -*- coding: utf-8 -*-
"""浸泡短跑基线（perf 档，默认不跑）。

`tests/perf/soak.py --preset short` 跑 1 分钟、12 个采样点。这里用 pytest 把
它接进统一的验证入口：验脚本本身能跑、CSV 真的落了、采样点够判定，并把这次
的斜率写進 `_tmp/soak_short_baseline.json` 供人工比对。

为什么进 perf 档
----------------
1 分钟对日常回归太长；但「浸泡脚本半年没人跑，某天发现早就坏了」更糟。
放进 perf 档后，`pytest -m perf` 会稳定跑到它，日常 `pytest -q` 不受影响。

判定口径
--------
short 只验证采集、完整流量和极端资源增长；不把一分钟启动分配外推成持续
泄漏。普通/24h 浸泡保留 RSS 1.5MB/min、句柄 5/min、线程 1/min 的阈值。
"""
import csv
import json
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.perf

ROOT = Path(__file__).resolve().parents[2]
SOAK = ROOT / "tests" / "perf" / "soak.py"
TMP = ROOT / "_tmp"

pytestmark = pytest.mark.perf


def test_soak_short_preset_produces_reviewable_baseline():
    TMP.mkdir(parents=True, exist_ok=True)
    before = set(TMP.glob("soak_*.csv"))

    proc = subprocess.run([sys.executable, str(SOAK), "--preset", "short"],
                          cwd=str(ROOT), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=180)
    output = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "短跑失败（rc=%d）\n%s" % (proc.returncode, output[-3000:])
    assert 'SMOKE_OK' in output, "短跑不能冒充持续泄漏判定：%s" % output[-1500:]

    new = set(TMP.glob("soak_*.csv")) - before
    assert len(new) == 1, "应当只产出一份 CSV，实际 %r" % (new,)
    with new.pop().open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) >= 3, "采样点不足，soak 的回归判定不可信：%d" % len(rows)
    for key in ("min", "rss_mb", "handles", "threads"):
        assert key in rows[0], "CSV 缺列 %s：%r" % (key, rows[0])

    # 基线是可比对的记录，不是断言：斜率多少算泄漏由 soak.py 说了算
    baseline = {
        "preset": "short",
        "samples": len(rows),
        "minutes": round(float(rows[-1]["min"]), 3),
        "rss_mb_first": float(rows[0]["rss_mb"]),
        "rss_mb_last": float(rows[-1]["rss_mb"]),
        "handles_first": int(rows[0]["handles"]),
        "handles_last": int(rows[-1]["handles"]),
        "threads_first": int(rows[0]["threads"]),
        "threads_last": int(rows[-1]["threads"]),
    }
    out = TMP / "soak_short_baseline.json"
    out.write_text(json.dumps(baseline, ensure_ascii=False, indent=2),
                   encoding="utf-8", newline="\n")
    assert out.exists() and out.stat().st_size > 50
