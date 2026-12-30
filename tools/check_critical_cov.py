# -*- coding: utf-8 -*-
"""关键新模块单文件覆盖率下限门禁（防全局 94% 掩盖单模块盲区）。

背景：总覆盖率 94% 的全局门槛下，新增模块即使只有 80%~91% 仍会全绿
（2026-12-28 审计发现 usb_autorestore.py 仅约 91% 也通过）。这里对关键新
模块单独设行覆盖与分支覆盖下限，且只升不降。

前置：先跑过带覆盖率的 pytest（生成 `.coverage`），例如：
  python -m pytest --cov --cov-report=term-missing --cov-fail-under=94
用法：python tools/check_critical_cov.py
"""
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 文件 → (行覆盖下限 %, 分支覆盖下限 %)，基线为 2026-12-29 全量套件实测值留约 2~3 点余量
CRITICAL = {
    "wn_config_tpl.py": (94.0, 90.0),
    "usb_autorestore.py": (91.0, 90.0),
    "wn_identity.py": (97.0, 95.0),
    "report_gen.py": (96.0, 94.0),
    "gui/chart.py": (85.0, 85.0),
}


def main():
    # check_all.py 会把 COVERAGE_FILE 固定到 _tmp/pytest_env/coverage_data，
    # 这里必须跟随同一路径，否则 local 层会误判「缺少 .coverage」。
    cov_file = os.environ.get("COVERAGE_FILE") or os.path.join(ROOT, ".coverage")
    if not os.path.isabs(cov_file):
        cov_file = os.path.join(ROOT, cov_file)
    if not os.path.isfile(cov_file):
        print("FAIL 关键模块覆盖率：缺少覆盖率数据 %s（先跑带 --cov 的 pytest）"
              % cov_file)
        return 1
    fd, out = tempfile.mkstemp(prefix="wn_cov_", suffix=".json")
    os.close(fd)
    try:
        inc = ",".join(CRITICAL)
        cmd = [sys.executable, "-m", "coverage", "json", "-o", out,
               "--include=" + inc]
        proc = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT)
        if proc.returncode != 0:
            print("FAIL 关键模块覆盖率：coverage json 失败："
                  + (proc.stdout or b"").decode("utf-8", "replace")[:800])
            return 1
        with open(out, "r", encoding="utf-8") as f:
            data = json.load(f)
        files = data.get("files") or {}
        by_norm = {}
        for k, v in files.items():
            by_norm[k.replace("\\", "/")] = v.get("summary") or {}
        bad = []
        print("== 关键新模块单文件覆盖率（下限只升不降）==")
        for rel, (line_floor, branch_floor) in CRITICAL.items():
            s = by_norm.get(rel)
            if not s:
                print("  FAIL %-20s 未出现在覆盖率数据中" % rel)
                bad.append("%s 缺失" % rel)
                continue
            line_pct = float(s.get("percent_statements_covered", 0.0))
            branch_pct = float(s.get("percent_branches_covered", 0.0))
            ok = line_pct >= line_floor and branch_pct >= branch_floor
            print("  %s %-20s 行 %5.1f%% (>=%.0f%%)  分支 %5.1f%% (>=%.0f%%)"
                  % ("PASS" if ok else "FAIL", rel, line_pct, line_floor,
                     branch_pct, branch_floor))
            if not ok:
                bad.append("%s 行 %.1f%%/分支 %.1f%% 低于下限 %.0f%%/%.0f%%"
                           % (rel, line_pct, branch_pct, line_floor, branch_floor))
        if bad:
            print("关键模块覆盖率未达标：" + "；".join(bad))
            return 1
        print("关键模块覆盖率下限检查通过")
        return 0
    finally:
        try:
            os.remove(out)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
