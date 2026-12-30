# -*- coding: utf-8 -*-
"""全量门禁的统一编排入口：把「全量」从一个口头约定变成可执行的分层清单。

为什么需要它
------------
过去把 `pytest` 默认套件叫作「全量」，结果推送后才在产物、契约、线上环节
发现新问题 —— 不是那些没测，而是它们根本不在 `pytest` 的收集范围里：

* `pytest.ini` 的 `python_files = test_*.py` 不收集 `tests/_t_*.py` 门禁脚本；
* 产物门禁要重打 EXE/APK 才能跑，CI 检出里通常没有产物；
* strict release 要联网 + token；真机 / USB / 24h 浸泡要设备或人工。

所以「全量」必须分层，每层说清「跑什么、要不要外部条件、跳过算不算失败」。
本脚本把分层固化下来，任何一层都可单独跑，默认跑本地确定性全门禁。

分层（用 --list 看完整命令）
--------------------------
* local      本地确定性门禁（17 项）：EOL + Python 3.8 兼容（语法 + 常用 3.9+ API）
              + ruff + bandit + 期望来源登记 + 测试 marker 归属 + 测试资产登记
              + 5 个契约（版本 / 规格 / API / 职责块 / 打桩运行时）+ 崩溃一致性
              + keep-alive + 关窗收尾 + 全量 pytest（覆盖率门槛 94）。
              无设备、无网络、无产物，这是日常改动的「本地全量」，CI 必过。
* java       Java 纯 JDK 单测：CI lint-and-java 必过，本地用 tools/check_java.py
              包装（WN_JW_OUT 指向专用空目录绕开沙箱删除拦截）。需 JDK + android.jar。
* artifact   产物门禁：版本号 --require-artifacts + EXE 行为 + EXE 语义新鲜度 + EXE 冒烟。
              **需先按 docs/build.md 重打 EXE**（源码改了不重打必然红）。
* mutation   变异测试：验证测试会因实现改坏而变红，约 6~7 分钟，门槛 85。
* perf       性能门禁：相对 runner 基线的带宽/时延判定，受机器噪声影响且需基线文件，
              CI 都不做 PR 阻断；显式 --layer perf 才跑，不进 all。
* release    线上发布真值：离线 R+L + 联网 A + strict（需 GITHUB_TOKEN 联网）。
              默认跳过联网/strict，加 --online/--strict 才跑（见 --help）。
* device     真机可执行层：设了 ANDROID_SERIAL 且设备在线就真实执行跨端行为对拍、
              闭环真流量跳段、APK TUN 数据面、手机代理 E2E、控制接口与 USB 真机项；
              未设设备则逐条显式 SKIP 并说明原因（不把 SKIP 当覆盖）。
              长时浸泡 / 人工合盖 / 旧版 EXE 对照仍只在 DEVICE_MANUAL 列出。

用法
----
    py -3 tools/check_all.py                      # 默认 = local 层
    py -3 tools/check_all.py --layer local,artifact,mutation
    py -3 tools/check_all.py --layer all --skip-mutation   # 全部可自动层
    py -3 tools/check_all.py --list                # 只打印分层命令，不执行
    py -3 tools/check_all.py --layer release --strict --no-proxy

环境固定
--------
用 `sys.executable`（即启动本脚本的解释器）跑所有子进程，避免多解释器混用；
TMPDIR/TEMP/TMP 统一指向项目内 `_tmp/pytest_env`，绕开系统 temp 被安全钩子
污染导致的 `counter.json.lock` PermissionError；PYTHONIOENCODING=utf-8 防止
中文用例名在 CI 的 cp1252 控制台崩溃。

退出码：任一执行层失败即 1；被显式跳过的层不影响结果。
"""
import argparse
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 注意：这里**不要** reconfigure 本进程的 stdout。
# 本脚本的子门禁是直接继承 fd 输出的（run_one 不 capture），一旦父进程把
# stdout 改成 UTF-8 文本模式，子进程（run.sh / javac）的 GBK 字节会在继承的
# fd 上被错误解释，中文变「浣跨敤」这类乱码。子脚本各自 reconfigure 即可，
# 本脚本自身的中文在默认控制台编码下本来就能正常显示。

# 每层是一串 (说明, argv)。argv 第一项是相对仓库根的可执行脚本或 "-m" 模块。
# 用 sys.executable 作为解释器在 run() 里统一加。
LAYERS = {
    "local": [
        ("行尾一致性 LF", ["tools/check_eol.py"]),
        ("Python 3.8 语法兼容", ["tools/check_py38.py"]),
        ("ruff 静态检查", ["-m", "ruff", "check", "."]),
        ("bandit 安全扫描", ["-m", "bandit", "-c", "bandit.yaml", "-r", ".", "-q"]),
        ("期望来源登记", ["tests/_t_expect.py", "--list"]),
        # marker 归属：每个 test_*.py 必须有 unit/integration/perf/device 档位。
        # 二次复查发现曾有 358 条无 marker，CI 3.12「全量 unit」实际只跑一半。
        ("测试 marker 归属", ["tests/_t_markers.py"]),
        # 测试资产登记：杜绝「写了 _t_*.py 但永不在执行链」的死测试。
        # 每个 _t_*.py 必须被本文件编排、被 import 复用、或显式 @probe 标注。
        ("测试资产登记（防死测试）", ["tests/_t_inventory.py"]),
        ("版本四处真值", ["tests/_t_version.py"]),
        ("双端规格一致", ["tests/_t_spec_parity.py"]),
        ("双端 API 契约", ["tests/_t_api_parity.py"]),
        ("职责块/打桩归属", ["tests/_t_split_ready.py"]),
        ("职责块门禁自检", ["tests/_t_split_ready.py", "--self"]),
        ("运行时打桩一致", ["tests/_t_patch_runtime.py"]),
        ("崩溃一致性（23 场景）", ["tests/_probe_crash.py"]),
        # keepalive / 关窗收尾：审计确认这两个脚本写了却从未进执行链，
        # 补跑后分别 11/11 与 15/15 通过，纳入日常门禁防止回归。
        ("keep-alive 定向（KA-1~11）", ["tests/_t_keepalive.py"]),
        ("关窗收尾（C1~C4）", ["tests/_t_close_states.py"]),
        ("全量 pytest + 覆盖率（门槛 94）",
         ["-m", "pytest", "--cov", "--cov-report=term-missing", "--cov-fail-under=94"]),
        # 总覆盖率 94% 会掩盖新模块盲区；关键新模块单独设行/分支下限（只升不降）。
        ("关键新模块单文件覆盖率下限", ["tools/check_critical_cov.py"]),
    ],
    "java": [
        ("Java 纯 JDK 单测", ["tools/check_java.py"]),
    ],
    "artifact": [
        ("产物版本真值", ["tests/_t_version.py", "--require-artifacts"]),
        ("EXE 产物行为", ["tests/_t_exe_behavior.py"]),
        ("EXE 语义新鲜度", ["tests/_t_exe_fresh.py"]),
        ("EXE 冒烟（无控制台/GUI/控制口）", ["tests/_t_exe_smoke.py"]),
        # 退出残留 W1~W5：会启动真 EXE 并临时接管系统代理（脚本内自行还原），
        # 因此只在 artifact 层跑，不进 local。审计确认此前从未执行。
        ("退出残留（W1~W5，接管/端口/进程）", ["tests/_t_exit_residue_win.py"]),
        # GUI 动作入口 → 系统代理接管 → 真实请求耗时 → 代理还原：补「GUI 探针全桩」
        # 与「数据面闭环从控制口起手」之间的跨层接缝；同样临时接管系统代理，只进 artifact 层。
        ("GUI 接管到数据面闭环", ["tests/_t_gui_takeover_closed_loop_win.py"]),
    ],
    "mutation": [
        ("变异测试（门槛 85）", ["tests/_t_mutation.py", "--min-score", "85"]),
    ],
    "perf": [
        # 需基线文件 + 受机器噪声影响，CI 都不做 PR 阻断，故意不进 all。
        ("性能门禁（相对基线）", ["-m", "pytest", "-m", "perf", "-q"]),
    ],
    "release": [
        ("发布真值离线 R+L", ["tests/_t_release.py"]),
    ],
    # 真机可执行层（2026-12-29 共享测试方法 §1.2：清单层 ≠ 已执行层）。
    # 由 ANDROID_SERIAL + adb devices 门控：有设备就真跑，无设备逐条 SKIP 并报原因。
    # 不进默认 local 层；--layer device 或 --layer all（含设备）时执行。
    "device": [
        ("跨端行为语义对拍", ["tests/_t_behavior_parity.py"]),
        ("闭环真流量跳段", ["tests/_t_closed_loop_live.py"]),
        ("APK TUN 数据面", ["tests/_t_apk_tun_real.py"]),
        ("手机代理 E2E", ["tests/_t_phone_proxy_e2e.py"]),
        ("控制接口真机", ["-m", "pytest", "-m", "device", "tests/test_device_api.py", "-q"]),
        ("USB 接管真机", ["-m", "pytest", "-m", "device", "tests/test_device_usb.py", "-q"]),
    ],
}

# 需外部条件的命令：only_if 满足才跑，否则记为 SKIP 并说明原因。
CONDITIONAL = {
    "release": [
        ("发布真值联网 A", ["tests/_t_release.py", "--online"], "online",
         "需 GITHUB_TOKEN 与网络；加 --online 启用"),
        ("发布真值 strict", ["tests/_t_release.py", "--strict"], "strict",
         "需先发版 + GITHUB_TOKEN；加 --strict 启用"),
    ],
}

# 长时 / 人工 / 需额外外部包体的项目：本脚本只列出，不自动执行。
# 有设备即可自动跑的真机项已上移到 LAYERS["device"]，不再停留在「只列不跑」清单。
# 每条 (说明, 命令, 条件)。
DEVICE_MANUAL = [
    # 上一版 ↔ 当前版 EXE 的既有能力不退化对照（锁「被改掉的旧能力」）
    ("双版本行为对照", "py -3 tests/_t_dual_version.py --old <旧版EXE> --new WeakNet.exe",
     "需保留上一版 EXE 包体"),
    ("参数采集七相位", "py -3 tests/_t_20261116_param.py all --rounds 3", "ANDROID_SERIAL + 外网"),
    ("真实客户端穿代理", "py -3 tests/_t_real_client.py --browser", "系统 curl.exe + Edge"),
    ("浸泡 20 分钟", "py -3 tests/perf/soak.py --minutes 20 --interval 15", "需长时，夜间 job"),
    ("浸泡 24 小时", "py -3 tests/perf/soak.py --preset 24h", "需长时 + 人工"),
    ("休眠/唤醒恢复", "py -3 tests/_t_suspend_resume.py --real", "需人工合盖"),
]

# all 含 device：有 ANDROID_SERIAL 就真跑，无设备显式 SKIP（不把 SKIP 当覆盖）。
AUTO_LAYERS = ("local", "java", "artifact", "mutation", "release", "device")
ALL_ORDER = ("local", "java", "artifact", "mutation", "perf", "release", "device")


def build_env():
    """固定解释器输出编码与临时目录，消除系统与副本 Python 的环境差异。"""
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    tmp = ROOT / "_tmp" / "pytest_env"
    tmp.mkdir(parents=True, exist_ok=True)
    env["TMPDIR"] = env["TEMP"] = env["TMP"] = str(tmp)
    # coverage 启动时会删除上一轮的 `.coverage`（file_be_gone），仓库根如果
    # accumulate 了多个数据文件，单次删除会触发本机安全钩子的批量删除拦截，
    # 把 rc=0 改成 rc=1（测试全过却判 FAIL，与 pytest 的 basetemp 问题同源）。
    # 固定到项目内唯一文件，既隔离系统 temp，也不在根目录堆积。
    env["COVERAGE_FILE"] = str(tmp / "coverage_data")
    return env


def fmt(argv):
    return " ".join(["<py>"] + argv)


def _with_basetemp(argv):
    """给 pytest 调用追加唯一的 --basetemp，绕开沙箱的批量删除拦截。

    pytest 结束时默认清理 `%TEMP%/pytest-of-<user>/` 下的临时目录；用例多时
    一次删几百个文件，会触发本机安全钩子的「批量删除确认」，把退出码从 0 改成 1
    —— 测试明明全过却判 FAIL（perf 层实测踩到：6 passed 但 rc=1）。
    pytest 对**显式指定**的 basetemp 不在结束时删除，因此传一个每次唯一的目录即可。
    残留落在 `_tmp/pytest_env/basetemp_*`，由用户/CI 统一清 `_tmp`。
    """
    if "-m" not in argv or "pytest" not in argv:
        return argv
    if any(a.startswith("--basetemp") for a in argv):
        return argv
    bt = ROOT / "_tmp" / "pytest_env" / ("basetemp_%d_%d" % (os.getpid(), int(time.time())))
    return list(argv) + ["--basetemp=%s" % bt]


def run_one(name, argv, env, results, executed=None):
    """执行一条门禁，记录 (层, 名称, 状态, 耗时秒)；executed 记录实际执行命令。"""
    argv = _with_basetemp(argv)
    if executed is not None:
        executed.append(fmt(argv))
    print("\n  >>> %s" % name)
    print("      $ %s" % fmt(argv))
    t0 = time.monotonic()
    try:
        proc = subprocess.run([sys.executable] + argv, cwd=str(ROOT), env=env)
        rc = proc.returncode
    except FileNotFoundError as exc:
        print("      FAIL 无法启动：%s" % exc)
        rc = 1
    secs = time.monotonic() - t0
    status = "PASS" if rc == 0 else "FAIL"
    print("      %s (%.1fs, rc=%d)" % (status, secs, rc))
    results.append((name, status, secs))
    return rc == 0


def device_awake_loop(serial, stop_ev):
    """仅在屏幕已 Asleep 时发一次 KEYCODE_WAKEUP（20s 检查）。

    不要每 11s 持续注入 Shift/MENU 等修饰键：ColorOS 对无焦点窗口的输入分发
    会判 `Input dispatching timed out` ANR 并直接杀进程（2026-12-30 实测踩坑）。
    """
    adb = shutil.which("adb")
    if not adb:
        return
    while not stop_ev.is_set():
        try:
            p = subprocess.run([adb, "-s", serial, "shell", "dumpsys", "power"],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="ignore", timeout=10)
            if "mWakefulness=Asleep" in p.stdout:
                subprocess.run([adb, "-s", serial, "shell", "input", "keyevent", "KEYCODE_WAKEUP"],
                               capture_output=True, timeout=10)
        except Exception:
            pass
        stop_ev.wait(20.0)


def device_ready():
    """返回 (是否可执行, 原因)。有 ANDROID_SERIAL 且 adb 在线才真跑 device 层。"""
    serial = os.environ.get("ANDROID_SERIAL", "").strip()
    adb = shutil.which("adb")
    if not adb:
        return False, "缺 adb（ANDROID_SERIAL 未生效）"
    if not serial:
        return False, "未设置 ANDROID_SERIAL（设为本机 adb devices 中的序列号即真跑）"
    try:
        out = subprocess.run([adb, "devices"], capture_output=True, text=True,
                             encoding="utf-8", errors="ignore", timeout=20).stdout
    except Exception as exc:
        return False, "adb devices 执行失败：%s" % exc
    if serial not in out:
        return False, "ANDROID_SERIAL=%s 不在 adb devices 里" % serial
    return True, serial


def print_list():
    print("全量门禁分层清单（仓库根 %s）\n" % ROOT)
    for layer in ALL_ORDER:
        print("[%s]" % layer)
        for name, argv in LAYERS.get(layer, []):
            cond = "（需 ANDROID_SERIAL + adb）" if layer == "device" else ""
            print("  - %-22s %s%s" % (name, fmt(argv), cond))
        for name, argv, _, reason in CONDITIONAL.get(layer, []):
            print("  - %-22s %s   （条件：%s）" % (name, fmt(argv), reason))
        if layer == "device":
            print("  --- 以下只列不自动跑（长时 / 人工 / 需旧版包体）---")
            for name, cmd, cond in DEVICE_MANUAL:
                print("  - %-22s %s   （%s）" % (name, cmd, cond))
        print()
    print("默认层：local。--layer 可逗号分隔或写 all（= %s）。"
          % ", ".join(AUTO_LAYERS))
    print("perf 需基线、不进 all；device 由 ANDROID_SERIAL 门控，all 含 device："
          "有设备真跑、无设备逐条 SKIP。")


def main():
    ap = argparse.ArgumentParser(
        description="WeakNet 全量门禁编排（分层：%s）" % ", ".join(ALL_ORDER))
    ap.add_argument("--layer", default="local",
                    help="要跑的层，逗号分隔；all = %s（默认 local）" % ", ".join(AUTO_LAYERS))
    ap.add_argument("--list", action="store_true", help="只打印分层命令，不执行")
    ap.add_argument("--online", action="store_true", help="release 层追加联网 A 段")
    ap.add_argument("--strict", action="store_true", help="release 层追加 strict 校验")
    ap.add_argument("--no-proxy", action="store_true",
                    help="strict 联网直连（代理证书问题时不关校验，只绕代理）")
    ap.add_argument("--skip-mutation", action="store_true", help="即使选了 mutation 也跳过")
    args = ap.parse_args()

    if args.list:
        print_list()
        return 0

    raw = [x.strip() for x in args.layer.split(",") if x.strip()]
    layers = []
    for x in raw:
        selected = AUTO_LAYERS if x == "all" else [x]
        for s in selected:
            if s not in ALL_ORDER and s not in layers:
                print("未知层：%s（可选 %s）" % (s, ", ".join(ALL_ORDER)))
                return 2
            if s not in layers:
                layers.append(s)
    if not layers:
        print("没有指定要跑的层")
        return 2

    env = build_env()
    print("=" * 68)
    print("全量门禁 起始 | 解释器 %s | 层 %s" % (sys.executable, ", ".join(layers)))
    print("临时目录 %s" % env["TMPDIR"])
    print("=" * 68)

    results = []
    skipped = []
    executed = []
    t_start = time.monotonic()
    failed = []

    if "artifact" in layers:
        exe = ROOT / "WeakNet.exe"
        if not exe.is_file():
            print("\n[artifact] SKIP：仓库根没有 WeakNet.exe；按 docs/build.md 重打后再跑本层")
            skipped.append("artifact（缺 WeakNet.exe）")
        else:
            print("\n[artifact] 产物门禁（EXE 存在，%d 项）" % len(LAYERS["artifact"]))

    if "java" in layers:
        jar = ROOT / "android" / "sdk" / "platforms" / "android-34" / "android.jar"
        if not jar.is_file():
            print("\n[java] SKIP：缺 android.jar（需先按 CI 方式下载 API 34 平台包）；"
                  "这是环境限制，不算失败")
            skipped.append("java（缺 android.jar）")
        else:
            print("\n[java] Java 纯 JDK 单测（android.jar 就位）")

    if "perf" in layers:
        print("\n[perf] 性能门禁：需 runner 专属基线文件；首次运行只生成基线不判定，"
              "受机器噪声影响不进 PR 阻断")

    device_ok, device_reason = (None, "")
    if "device" in layers:
        device_ok, device_reason = device_ready()
        if not device_ok:
            print("\n[device] SKIP：%s（以下 %d 项均未执行，不算覆盖）"
                  % (device_reason, len(LAYERS["device"])))
            for name, _ in LAYERS["device"]:
                skipped.append("device / %s（%s）" % (name, device_reason))
        else:
            print("\n[device] 可执行真机层（ANDROID_SERIAL=%s，%d 项）"
                  % (device_reason, len(LAYERS["device"])))
            stop_awake = threading.Event()
            awake_thread = threading.Thread(target=device_awake_loop,
                                            args=(device_reason, stop_awake), daemon=True)
            awake_thread.start()

    for layer in layers:
        if layer == "device" and not device_ok:
            continue
        if layer == "mutation" and args.skip_mutation:
            print("\n[mutation] SKIP：--skip-mutation 指定跳过")
            skipped.append("mutation（显式跳过）")
            continue
        if layer == "artifact" and not (ROOT / "WeakNet.exe").is_file():
            continue
        if layer == "java" and not (
                ROOT / "android" / "sdk" / "platforms" / "android-34" / "android.jar").is_file():
            continue

        steps = list(LAYERS.get(layer, []))
        if layer == "device" and not (ROOT / "WeakNet.exe").is_file():
            keep = []
            for name, argv in steps:
                if any("behavior_parity" in a or "closed_loop_live" in a for a in argv):
                    print("\n  --- %s SKIP：缺 WeakNet.exe（跨端对拍需重打产物）" % name)
                    skipped.append("device / %s（缺 WeakNet.exe）" % name)
                else:
                    keep.append((name, argv))
            steps = keep
        for name, argv, flag, reason in CONDITIONAL.get(layer, []):
            if flag == "online" and args.online:
                if args.no_proxy:
                    argv = list(argv) + ["--no-proxy"]
                steps.append((name, argv))
            elif flag == "strict" and args.strict:
                if args.no_proxy:
                    argv = list(argv) + ["--no-proxy"]
                steps.append((name, argv))
            else:
                print("\n  --- %s SKIP：%s" % (name, reason))
                skipped.append(name)

        print("\n[%s] %d 项" % (layer, len(steps)))
        for name, argv in steps:
            # _t_apk_tun_real.py 假设控制口 18899 已由外部 forward；可执行层补上
            # 前置建立/事后清理，避免把「缺 forward」误报成产品失败。
            own_forward = (layer == "device" and device_ok
                           and any("_t_apk_tun_real.py" in a for a in argv))
            adb = shutil.which("adb")
            if own_forward:
                subprocess.run([adb, "-s", device_reason, "forward", "tcp:18899", "tcp:8899"],
                               capture_output=True, timeout=20)
            try:
                ok = run_one(name, argv, env, results, executed)
            finally:
                if own_forward:
                    subprocess.run([adb, "-s", device_reason, "forward", "--remove", "tcp:18899"],
                                   capture_output=True, timeout=20)
            if not ok:
                failed.append("%s / %s" % (layer, name))

    if device_ok:
        stop_awake.set()
        awake_thread.join(timeout=3)

    total = time.monotonic() - t_start
    n_pass = sum(1 for _, s, _ in results if s == "PASS")
    print("\n" + "=" * 68)
    print("全量门禁结束 | 耗时 %.1fs | PASS %d / FAIL %d / SKIP %d"
          % (total, n_pass, len(failed), len(skipped)))
    if failed:
        print("失败项：")
        for f in failed:
            print("  - %s" % f)
    if skipped:
        print("跳过项（不算失败，但说明「全量」未覆盖）：")
        for s in skipped:
            print("  - %s" % s)
    print("本层实际执行命令（%d 条，清单长度不算覆盖率）：" % len(executed))
    for cmd in executed:
        print("  - %s" % cmd)
    print("提示：pytest 默认套件只是 local 层的一部分；产物/线上/真机层见 --list。")
    print("=" * 68)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
