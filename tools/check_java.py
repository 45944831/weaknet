# -*- coding: utf-8 -*-
"""Java 纯 JDK 单测门禁（CI 的 lint-and-java job 的本地等价入口）。

包装 `android/_jw/run.sh` 的纯 JDK 测试，解决三个本地/CI 差异：

1. **沙箱删除拦截**：run.sh 默认每次清空 `_jw/out`，在受限沙箱里会触发
   `rm -rf` 批量删除确认而中断。它支持 `WN_JW_OUT` 覆盖输出目录，这里给一个
   **相对 android/ 的唯一目录**（`../_tmp/jw_java_gate_<pid>_<ts>`）：目录不存在时
   run.sh 的清理是 no-op，既绕开拦截又不会碰默认构建目录。
   注意不能传 Windows 绝对路径——`rm -rf "E:\\..."` 会被安全钩子判为
   「embedded drive prefix」非法路径而直接失败。
2. **不做事后清理**：跑完删 306 个 class 文件同样会触发批量删除钩子，并把进程
   退出码改成 1（测试明明全过）。所以输出落在可丢弃的 `_tmp/` 下、原样保留，
   由用户/CI 统一清 `_tmp`，绝不让清理动作污染判定。
3. **编码**：脚本输出含中文，显式 PYTHONIOENCODING=utf-8，避免 GBK 控制台乱码。

前置：JDK 与 android.jar（CI 从 Google 官方仓库下载 API 34 平台包并校验 SHA-1，
本机在 android/sdk/platforms/android-34/android.jar）。找不到时返回 1 并说明，
而不是静默跳过——这是 CI 必过项，本地也该真的跑。

用法：`py -3 tools/check_java.py`。退出码透传 run.sh。
"""
import csv
import os
import subprocess
import sys
import time

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ANDROID = ROOT / "android"

# JaCoCo 覆盖率下限（2026-12-29 首次接入时的实测基线留约 1~5 点余量，只升不降）：
# 产品类整体行覆盖 25.1% / 分支 30.5%（UI 与 Android 组件类靠真机测试，
# 纯 JDK 套件覆盖不到）；关键纯逻辑类单独设下限，防止核心模块退化。
OVERALL_LINE_FLOOR = 24.0
OVERALL_BRANCH_FLOOR = 29.0
KEY_CLASS_FLOORS = {
    "ConfigTpl": 90.0,     # 基线 92.2%
    "ReportGen": 90.0,     # 基线 93.5%
    "ChartSvg": 95.0,      # 基线 98.6%
    "SpecGen": 95.0,       # 基线 97.2%
    "ComboPlan": 95.0,     # 基线 97.5%
    "ConfigTplIo": 35.0,   # 基线 38.0%（parse/plan 已桌面测，applyPlan/exportJson 需 Android 存储）
    "Profile": 75.0,       # 基线 78.9%
    "DraftStore": 60.0,    # 基线 65.0%
}


def _pct(covered, total):
    return (100.0 * covered / total) if total else 100.0


def report_java_coverage(out_dir):
    """解析 jacoco.exec 生成 CSV 并检查整体 / 关键类覆盖率下限。返回 0/1。"""
    lib = ANDROID / "_jw" / "lib"
    agent = lib / "jacocoagent.jar"
    cli = lib / "jacococli.jar"
    if not (agent.is_file() and cli.is_file()):
        print("SKIP Java 覆盖率（缺少 android/_jw/lib/jacoco*.jar，"
              "先运行 python tools/fetch_test_jars.py）")
        return 0
    exe = out_dir / "jacoco.exec"
    if not exe.is_file():
        print("FAIL Java 覆盖率：未生成 %s" % exe)
        return 1
    csv_path = out_dir / "jacoco.csv"
    cmd = ["java", "-jar", str(cli), "report", str(exe),
           "--classfiles", str(out_dir),
           "--sourcefiles", str(ANDROID / "src"),
           "--csv", str(csv_path)]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if proc.returncode != 0 or not csv_path.is_file():
        print("FAIL Java 覆盖率报告生成失败：")
        print((proc.stdout or b"").decode("utf-8", "replace")[:1500])
        return 1
    rows = list(csv.DictReader(open(csv_path, encoding="utf-8")))
    # 只统计产品类（测试类在 _jw 下，类名以 _ 开头，且不在 src 源码树）
    prod = [r for r in rows if not r["CLASS"].startswith("_")]
    line_m = sum(int(r["LINE_MISSED"]) for r in prod)
    line_c = sum(int(r["LINE_COVERED"]) for r in prod)
    br_m = sum(int(r["BRANCH_MISSED"]) for r in prod)
    br_c = sum(int(r["BRANCH_COVERED"]) for r in prod)
    line_pct = _pct(line_c, line_c + line_m)
    br_pct = _pct(br_c, br_c + br_m)
    print("== Java 覆盖率（JaCoCo，产品类 %d 个）==" % len(prod))
    print("  整体行覆盖  %.1f%% (%d/%d)  下限 %.1f%%"
          % (line_pct, line_c, line_c + line_m, OVERALL_LINE_FLOOR))
    print("  整体分支覆盖 %.1f%% (%d/%d)  下限 %.1f%%"
          % (br_pct, br_c, br_c + br_m, OVERALL_BRANCH_FLOOR))
    bad = []
    if line_pct < OVERALL_LINE_FLOOR:
        bad.append("整体行覆盖 %.1f%% < %.1f%%" % (line_pct, OVERALL_LINE_FLOOR))
    if br_pct < OVERALL_BRANCH_FLOOR:
        bad.append("整体分支覆盖 %.1f%% < %.1f%%" % (br_pct, OVERALL_BRANCH_FLOOR))
    by_name = {}
    for r in prod:
        by_name.setdefault(r["CLASS"], []).append(r)
    for cls, floor in KEY_CLASS_FLOORS.items():
        rs = by_name.get(cls)
        if not rs:
            print("  FAIL 关键类 %s 未出现在覆盖率报告中" % cls)
            bad.append("关键类 %s 缺失" % cls)
            continue
        c = sum(int(r["LINE_COVERED"]) for r in rs)
        m = sum(int(r["LINE_MISSED"]) for r in rs)
        p = _pct(c, c + m)
        flag = "PASS" if p >= floor else "FAIL"
        print("  %s %-12s 行覆盖 %5.1f%% (%d/%d)  下限 %.0f%%"
              % (flag, cls, p, c, c + m, floor))
        if p < floor:
            bad.append("关键类 %s 行覆盖 %.1f%% < %.0f%%" % (cls, p, floor))
    if bad:
        print("Java 覆盖率未达标：" + "；".join(bad))
        return 1
    print("Java 覆盖率下限检查通过")
    return 0

# 被 check_all.py 当管道捕获时 Python 默认按 locale（GBK）输出，中文会乱码。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def decode_mixed(data):
    """逐行解码混合编码输出。

    run.sh 自己的 echo 是 UTF-8（脚本文件即 UTF-8），但 Windows 上 javac 的
    「注: 某些输入文件使用…」提示走系统代码页（GBK）。两者混在同一个 stdout 里，
    整体按任一编码解码都会让另一半变乱码。逐行先试 UTF-8、再试 GBK，最后才替换，
    这样两边都能正确显示。返回 (文本, 是否有无法解码的行)。
    """
    out = []
    bad = 0
    for raw in data.split(b"\n"):
        for enc in ("utf-8", "gbk"):
            try:
                out.append(raw.decode(enc))
                break
            except UnicodeDecodeError:
                continue
        else:
            out.append(raw.decode("utf-8", "replace"))
            bad += 1
    return "\n".join(out), bad


def main():
    script = ANDROID / "_jw" / "run.sh"
    if not script.is_file():
        print("FAIL 缺少 android/_jw/run.sh")
        return 1

    # 相对 android/ 的唯一输出目录：run.sh 里 `[ -d "$OUT" ] && rm -rf` 因此是 no-op，
    # 不会触发沙箱的批量删除拦截；绝对路径反而会被判「embedded drive prefix」。
    # 放在仓库 _tmp/（可丢弃）下，避免往 android/_jw/ 堆历史目录。
    rel_out = "../_tmp/jw_java_gate_%d_%d" % (os.getpid(), int(time.time()))
    env = os.environ.copy()
    env["WN_JW_OUT"] = rel_out
    env["PYTHONIOENCODING"] = "utf-8"
    if (ANDROID / "_jw" / "lib" / "jacocoagent.jar").is_file():
        env["JACOCO_AGENT"] = "_jw/lib/jacocoagent.jar"

    proc = subprocess.run(["bash", "_jw/run.sh"], cwd=str(ANDROID),
                          env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT)
    text, _bad = decode_mixed(proc.stdout or b"")
    if text:
        print(text, end="" if text.endswith("\n") else "\n")
    if proc.returncode != 0:
        return proc.returncode
    out_dir = (ANDROID / rel_out).resolve()
    cov_rc = report_java_coverage(out_dir)
    # 跨语言黄金样本对拍（复用本次编译好的产品类目录，避免重复编译）
    print("")
    parity = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "check_cross_lang_parity.py"),
         "--classes", str(out_dir)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    print((parity.stdout or b"").decode("utf-8", "replace"), end="")
    parity_rc = parity.returncode
    # Java 门禁自证：在临时树把 ConfigTpl 范围校验故意改坏，_ConfigTplTest 必须变红
    print("")
    selfchk = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "check_java_gate_selfcheck.py")],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    print((selfchk.stdout or b"").decode("utf-8", "replace"), end="")
    return cov_rc or parity_rc or selfchk.returncode


if __name__ == "__main__":
    sys.exit(main())
