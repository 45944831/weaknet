"""Bounded ADB process transport and executable discovery; no owner state."""
import os
import shutil
import subprocess
ADB_TIMEOUT = 20
CREATE_NO_WINDOW = 0x08000000

class AdbError(Exception):
    """adb 不可用 / 执行失败 / 超时。消息直接给用户看，要能说明白是哪一步。"""


def exe_name():
    return "adb.exe" if os.name == "nt" else "adb"


def _decode(b):
    if b is None:
        return ""
    if isinstance(b, str):
        return b.strip()
    for enc in ("utf-8", "gbk"):
        try:
            return b.decode(enc).strip()
        except Exception:
            continue
    return b.decode("utf-8", "replace").strip()


def candidate_paths(saved=None):
    """adb.exe 的候选位置，按优先级从高到低。

    用户自己选过的路径排第一（他要是用默认位置能跑，根本不会去选），
    其次是环境变量和 PATH，最后才是几个常见安装目录。
    """
    cands = []

    def add(p):
        if p:
            cands.append(str(p))

    add(saved)
    for key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        v = os.environ.get(key)
        if v:
            add(os.path.join(v, "platform-tools", exe_name()))
    w = shutil.which("adb")
    add(w)

    home = os.path.expanduser("~")
    local = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
    add(os.path.join(local, "Android", "Sdk", "platform-tools", exe_name()))
    add(os.path.join(home, "AppData", "Local", "Android", "Sdk", "platform-tools", exe_name()))
    add(os.path.join(home, "Android", "Sdk", "platform-tools", exe_name()))
    for base in ("C:/Program Files (x86)/Android/android-sdk",
                 "C:/Program Files/Android/android-sdk",
                 "C:/Android/android-sdk",
                 "C:/platform-tools"):
        add(os.path.join(base, "platform-tools" if "sdk" in base else "", exe_name()))
    return cands


def find_adb(saved=None):
    """返回第一个真实存在的 adb 路径；都找不到返回 None。

    只检查文件存在，不真的跑 `adb version` —— 每次刷新设备都多起一个进程没必要，
    真跑不起来会在后面第一条命令上如实报错。
    """
    seen = set()
    for c in candidate_paths(saved):
        if not c or c in seen:
            continue
        seen.add(c)
        try:
            if os.path.isfile(c):
                return c
        except Exception:
            continue
    return None


def run(adb, args, timeout=ADB_TIMEOUT):
    """执行一条 adb 命令，返回 (returncode, stdout, stderr)。失败抛 AdbError。"""
    if not adb or not os.path.isfile(adb):
        raise AdbError("adb 不存在：%s" % (adb or "(未配置)"))
    cmd = [adb] + [str(a) for a in args]
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = CREATE_NO_WINDOW
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout, **kw)
    except subprocess.TimeoutExpired:
        raise AdbError("adb 命令超时（>%ss）：%s" % (timeout, " ".join(cmd)))
    except FileNotFoundError:
        raise AdbError("adb 无法执行：%s" % adb)
    except OSError as e:
        raise AdbError("adb 调用失败：%s" % e)
    return p.returncode, _decode(p.stdout), _decode(p.stderr)

