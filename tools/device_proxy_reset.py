# -*- coding: utf-8 -*-
"""真机代理 / 转发的查看与一键恢复（真机测试的安全网）。

为什么要有它
------------
`usb_phone.connect()` 会真的改手机上的 `global http_proxy` 并建
`adb reverse`。代码本身有回滚（`_rollback` / `_restore_proxy`），但**进程被
杀掉、断线、断言失败中途退出**这些情况回滚来不及跑，手机会留在「代理指向一个
已经没人监听的端口」的状态 —— 表现是所有 App 都上不了网，而用户根本不知道
是被测试改的。

所以跑任何会写手机设置的用例之前，先 `--snapshot` 存一份；出问题 `--reset`
按快照还原。

用法
----
    py -3 tools/device_proxy_reset.py --show                 # 看当前状态
    py -3 tools/device_proxy_reset.py --snapshot _tmp/phone.json
    py -3 tools/device_proxy_reset.py --reset _tmp/phone.json
    py -3 tools/device_proxy_reset.py --reset                # 无快照：清成干净态

`--reset` 是幂等的：本来就干净时不会产生任何改动。
"""
import argparse
import json
import pathlib
import subprocess
import sys

# 代理相关的三个键：http_proxy 是「整体开关」，另两个是它的分量。
# 只清 http_proxy 而不清分量，部分 ROM 会从分量里重新拼出来。
KEYS = (
    "http_proxy",
    "global_http_proxy_host",
    "global_http_proxy_port",
    "global_http_proxy_exclusion_list",
)


def adb(args, serial=None, timeout=20):
    cmd = ["adb"]
    if serial:
        cmd += ["-s", serial]
    cmd += args
    # stdin 必须断开：adb shell 继承到父进程管道时会一直等输入（Windows 上卡到超时）
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                       stdin=subprocess.DEVNULL)
    if p.returncode != 0:
        raise RuntimeError("adb %s 失败：%s" % (" ".join(args), p.stderr.strip()))
    return p.stdout.strip()


def pick_serial(want=None):
    if want:
        return want
    out = adb(["devices"])
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            return parts[0]
    raise SystemExit("没有在线设备；先 adb devices 看看，或用 --serial 指定")


def read_state(serial):
    st = {}
    for k in KEYS:
        try:
            st[k] = adb(["shell", "settings", "get", "global", k], serial)
        except RuntimeError as e:
            st[k] = "ERR:%s" % e
    st["reverse"] = [x for x in adb(["reverse", "--list"], serial).splitlines() if x.strip()]
    st["forward"] = [x for x in adb(["forward", "--list"], serial).splitlines() if x.strip()]
    return st


def show(st):
    for k in KEYS:
        print("%-34s %s" % (k, st[k]))
    print("%-34s %s" % ("adb reverse", st["reverse"] or "（无）"))
    print("%-34s %s" % ("adb forward", st["forward"] or "（无）"))


def _is_null(v):
    return v is None or v in ("null", "") or str(v).startswith("ERR:")


def reset(serial, snap=None):
    """按快照还原；没有快照就清成「无代理」。幂等。

    任何一步失败都只记录、不中断 —— 恢复脚本本身崩掉是最糟的结果：
    用户会以为「已经恢复了」，实际上只恢复了一半。所以这里逐条 best-effort，
    最后把失败项一次性打出来。
    """
    target = snap or {}
    failed = []
    for k in KEYS:
        want = target.get(k)
        try:
            if _is_null(want):
                # 干净态：http_proxy 用 :0（Android 认这个值表示关闭），其余直接删
                if k == "http_proxy":
                    adb(["shell", "settings", "put", "global", k, ":0"], serial)
                else:
                    adb(["shell", "settings", "delete", "global", k], serial)
            else:
                adb(["shell", "settings", "put", "global", k, str(want)], serial)
        except Exception as e:  # noqa: BLE001
            failed.append((k, str(e).splitlines()[0][:120]))

    # 转发一律清空：测试建的都是临时端口，留着只会让下次 connect 撞端口
    for args in (["reverse", "--remove-all"], ["forward", "--remove-all"]):
        try:
            adb(args, serial)
        except Exception as e:  # noqa: BLE001
            failed.append((args[0], str(e).splitlines()[0][:120]))

    for line in target.get("reverse", []):
        parts = line.split()
        if len(parts) >= 2:
            try:
                adb(["reverse", parts[0], parts[1]], serial)
            except Exception as e:  # noqa: BLE001
                failed.append(("reverse " + line, str(e).splitlines()[0][:120]))
    for line in target.get("forward", []):
        parts = line.split()
        if len(parts) >= 2:
            try:
                adb(["forward", parts[0], parts[1]], serial)
            except Exception as e:  # noqa: BLE001
                failed.append(("forward " + line, str(e).splitlines()[0][:120]))
    return failed


def main(argv=None):
    ap = argparse.ArgumentParser(description="真机代理 / 转发状态查看与恢复")
    ap.add_argument("--serial", help="设备序列号，默认取第一个在线设备")
    ap.add_argument("--show", action="store_true", help="只打印当前状态")
    ap.add_argument("--snapshot", metavar="FILE", help="把当前状态存成 JSON")
    ap.add_argument("--reset", nargs="?", const="", metavar="FILE",
                    help="按快照还原；不给文件则清成无代理态")
    a = ap.parse_args(argv)

    serial = pick_serial(a.serial)
    print("设备：%s\n" % serial)
    st = read_state(serial)

    if a.snapshot:
        p = pathlib.Path(a.snapshot)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
        print("已存快照：%s" % p)
        show(st)
        return 0

    if a.reset is not None:
        snap = None
        if a.reset:
            snap = json.loads(pathlib.Path(a.reset).read_text(encoding="utf-8"))
        failed = reset(serial, snap)
        print("已恢复%s\n" % ("（按快照）" if snap else "（清成无代理）"))
        show(read_state(serial))
        if failed:
            print("\n以下 %d 项没能恢复（多半是 ROM 不给 adb shell 写 settings）：" % len(failed))
            for what, why in failed:
                print("  - %-32s %s" % (what, why))
            print("\n手动收尾：设置 → 网络 → 代理，关掉；或 adb reverse --remove-all")
            return 1
        return 0

    show(st)
    return 0


if __name__ == "__main__":
    sys.exit(main())
