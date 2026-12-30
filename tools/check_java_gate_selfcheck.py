# -*- coding: utf-8 -*-
"""Java 门禁自证：把产品代码故意改坏，_ConfigTplTest 必须变红。

为什么需要：自研 main() 测试容易「断言恒真」或 runner 把失败吞掉，导致
测试全绿但实际没保护任何东西。本脚本在临时目录复制源码并植入一个已知变异
（关掉 ConfigTpl.validate 的参数范围检查），重新编译后跑 `_ConfigTplTest`：
  - 若返回码 0 或输出无 FAIL → 说明门禁失效，脚本返回 1；
  - 若正确变红 → 打印 PASS 返回 0（不修改工作区任何文件）。

依赖：JDK + android.jar + 测试 org.json jar（`tools/fetch_test_jars.py`）。
用法：`python tools/check_java_gate_selfcheck.py`
"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANDROID = os.path.join(ROOT, "android")
LIB = os.path.join(ANDROID, "_jw", "lib")
JSON_JAR = os.path.join(LIB, "json-20240303.jar")
SRC_DIR = os.path.join(ANDROID, "src", "com", "weaknet", "app")
TEST_SRC = os.path.join(ANDROID, "_jw", "com", "weaknet", "app", "_ConfigTplTest.java")

# 植入的变异：把参数越界检查整段短路（删掉范围守卫）
OLD = "if (d < SpecGen.paramMin(k) || d > SpecGen.paramMax(k)) {"
NEW = "if (false) {  // 自证植入的变异：关掉越界检查"


def _android_jar():
    for p in (
        os.path.join(ANDROID, "sdk", "platforms", "android-34", "android.jar"),
        os.path.join(ANDROID, "sdk", "platforms", "android-33", "android.jar"),
    ):
        if os.path.isfile(p):
            return p
    raise SystemExit("找不到 android.jar（需要 android/sdk/platforms/android-34/android.jar）")


def _tool(name):
    home = os.environ.get("JAVA_HOME")
    if home:
        for cand in (os.path.join(home, "bin", name),
                     os.path.join(home, "bin", name + ".exe")):
            if os.path.isfile(cand):
                return cand
    found = shutil.which(name)
    if not found:
        raise SystemExit("找不到 %s（需要 JDK）" % name)
    return found


def main():
    if not os.path.isfile(JSON_JAR):
        print("SKIP Java 门禁自证（缺少 android/_jw/lib/json-20240303.jar，"
              "先运行 python tools/fetch_test_jars.py）")
        return 0
    aj = _android_jar()
    tmp = tempfile.mkdtemp(prefix="wn_java_selfcheck_")
    try:
        src_copy = os.path.join(tmp, "src", "com", "weaknet", "app")
        os.makedirs(src_copy, exist_ok=True)
        for name in os.listdir(SRC_DIR):
            if name.endswith(".java"):
                shutil.copy2(os.path.join(SRC_DIR, name), os.path.join(src_copy, name))
        target = os.path.join(src_copy, "ConfigTpl.java")
        with open(target, "r", encoding="utf-8") as f:
            text = f.read()
        if OLD not in text:
            print("FAIL Java 门禁自证：找不到变异锚点（ConfigTpl 源码结构变了，"
                  "请同步更新 check_java_gate_selfcheck.py）")
            return 1
        with open(target, "w", encoding="utf-8") as f:
            f.write(text.replace(OLD, NEW, 1))

        out = os.path.join(tmp, "out")
        os.makedirs(out, exist_ok=True)
        cpsep = os.pathsep
        test_copy = os.path.join(tmp, "_ConfigTplTest.java")
        shutil.copy2(TEST_SRC, test_copy)
        cmd = [_tool("javac"), "-encoding", "UTF-8", "-nowarn",
               "-cp", JSON_JAR + cpsep + aj, "-d", out,
               os.path.join(src_copy, "ComboStep.java"),
               os.path.join(src_copy, "Profile.java"),
               os.path.join(src_copy, "SpecGen.java"),
               os.path.join(src_copy, "ComboPlan.java"),
               os.path.join(src_copy, "TabSync.java")]
        p1 = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if p1.returncode != 0:
            print("FAIL Java 门禁自证：阶段一编译失败："
                  + (p1.stdout or b"").decode("utf-8", "replace")[:800])
            return 1
        cmd = [_tool("javac"), "-encoding", "UTF-8", "-nowarn",
               "-cp", JSON_JAR + cpsep + aj + cpsep + out,
               "-sourcepath", os.path.join(tmp, "src"), "-d", out,
               os.path.join(src_copy, "*.java")]
        # javac 不展开通配符：显式列出全部源码 + 测试类
        cmd = [_tool("javac"), "-encoding", "UTF-8", "-nowarn",
               "-cp", JSON_JAR + cpsep + aj + cpsep + out,
               "-sourcepath", os.path.join(tmp, "src"), "-d", out] \
            + [os.path.join(src_copy, n) for n in sorted(os.listdir(src_copy))
               if n.endswith(".java")] + [test_copy]
        p2 = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if p2.returncode != 0:
            print("FAIL Java 门禁自证：阶段二编译失败："
                  + (p2.stdout or b"").decode("utf-8", "replace")[:800])
            return 1
        run = [_tool("java"), "-cp", out + cpsep + JSON_JAR + cpsep + aj,
               "com.weaknet.app._ConfigTplTest"]
        p3 = subprocess.run(run, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out_txt = (p3.stdout or b"").decode("utf-8", "replace")
        caught = p3.returncode != 0 and "FAIL" in out_txt
        if caught:
            print("PASS Java 门禁自证：植入越界检查变异后 _ConfigTplTest 正确变红"
                  "（rc=%d）" % p3.returncode)
            return 0
        print("FAIL Java 门禁自证：植入变异后 _ConfigTplTest 仍然通过（rc=%d），"
              "门禁失效！" % p3.returncode)
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
