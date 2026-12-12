# -*- coding: utf-8 -*-
"""Java 纯 JDK 单测门禁（CI 的 lint-and-java job 的本地等价入口）。

包装 `android/_jw/run.sh` 的 44 项纯 JDK 测试，解决三个本地/CI 差异：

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
import os
import subprocess
import sys
import time

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ANDROID = ROOT / "android"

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

    proc = subprocess.run(["bash", "_jw/run.sh"], cwd=str(ANDROID),
                          env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT)
    text, _bad = decode_mixed(proc.stdout or b"")
    if text:
        print(text, end="" if text.endswith("\n") else "\n")
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
