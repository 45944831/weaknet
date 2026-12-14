# -*- coding: utf-8 -*-
"""usb_phone 单元回归：守护进程 / 状态查询。

从 `tests/test_unit_usb_phone.py` 按分节拆出，用例体与原文件逐字一致。
假 adb 与夹具在 `tests/_usb_fakes.py`；真机行为另由 `test_device_usb.py` 兜底。

`fake` 等夹具从共享模块 import，ruff 会把形参误判成 F811、把 fixture 误判成
未使用导入 F401，已在 ruff.toml / 本文件 import 行定点豁免。
"""
import pytest

import usb_phone as up

pytestmark = pytest.mark.unit

from _usb_fakes import SERIAL, fake  # noqa: E402,F401


def test_start_watch_reports_push_failure(fake):
    fake.fail_on["push"] = (1, "", "no space left on device")
    res = up.start_watch("adb", SERIAL, 18903)
    assert res["ok"] is False and "推送守护脚本失败" in res["msg"]


def test_start_watch_reports_chmod_failure(fake):
    fake.fail_on["chmod"] = (1, "", "Permission denied")
    res = up.start_watch("adb", SERIAL, 18903)
    assert res["ok"] is False and "不可执行" in res["msg"]


def test_start_watch_quotes_prev_safely(fake):
    """接管前的代理值要拼进 shell 命令行：带分号/引号的值必须被丢掉。"""
    res = up.start_watch("adb", SERIAL, 18904, prev="1.2.3.4:8080; rm -rf /")
    assert res["ok"] is True, res
    assert res["restore_to"] == "", "危险字符没被过滤掉"
    launch = [c for c in fake.calls if len(c) > 3 and "setsid" in " ".join(c)][-1]
    assert "rm -rf" not in " ".join(launch)


def test_start_watch_returns_pid(fake):
    res = up.start_watch("adb", SERIAL, 18905, prev="10.0.0.1:3128")
    assert res == {"ok": True, "pid": 4321, "restore_to": "10.0.0.1:3128"}, res


def test_start_watch_detects_immediately_dead_daemon(fake):
    """adb 返回 0 不代表后台进程没被立刻回收：必须回读 pid 再 kill -0 一次。"""
    fake.watch_alive = False
    res = up.start_watch("adb", SERIAL, 18906)
    assert res["ok"] is False and "未启动" in res["msg"], res


def test_stop_watch_requires_serial(fake):
    assert up.stop_watch("adb", "")["ok"] is False
    assert fake.calls == []


def test_stop_watch_reports_adb_error(fake):
    fake.fail_on["shell p=$(cat"] = up.AdbError("adb 断了")
    res = up.stop_watch("adb", SERIAL)
    assert res["ok"] is False and "adb 断了" in res["msg"]


def test_stop_watch_passes_one_command_to_device_shell(fake):
    """不能套 `sh -c`：adb 会把 shell 之后的参数按空格拼成一条命令交给设备 sh，
    `sh -c p=$(cat ...)` 里的赋值只活在内层短命 sh 中，外层 `if [ -n "$p" ]`
    读到的 $p 恒为空 —— 守护进程永远杀不掉。"""
    up.stop_watch("adb", SERIAL)
    shells = [c for c in fake.calls if c[:3] == ["-s", SERIAL, "shell"]]
    assert shells, fake.calls
    tail = shells[-1][3:]
    assert len(tail) == 1, "shell 后应只有一条完整命令，实际：%r" % (tail,)
    assert "wn_proxy_watch" in tail[0]
    assert "case \"$p\" in" in tail[0], "pid 必须做纯数字校验再进 /proc/$p"


def test_status_reports_reverse_and_proxy(fake):
    up.connect("adb", SERIAL, 18907)
    st = up.status("adb", SERIAL, 18907)
    assert st["reverse"] is True
    assert st["proxy"] == "127.0.0.1:18907"
    assert st["owned"] is True


def test_status_never_claims_ownership_for_other_ports(fake):
    up.connect("adb", SERIAL, 18908)
    st = up.status("adb", SERIAL, 18909)
    assert st["reverse"] is False


def test_status_swallows_adb_errors(fake):
    """查询失败一律当作「未生效」：界面刷新时不能因为一次 adb 抖动整片报错。"""
    fake.fail_on["reverse --list"] = up.AdbError("断了")
    fake.fail_on["settings get"] = up.AdbError("断了")
    st = up.status("adb", SERIAL, 18910)
    assert st["reverse"] is False and st["proxy"] == ""


def test_status_without_device_returns_defaults(fake):
    assert up.status("adb", "", 1) == {"reverse": False, "proxy": "", "owned": False}
