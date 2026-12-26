# -*- coding: utf-8 -*-
"""真机 USB 接管用例（默认不跑：pytest -m device）。

前置：
    set ANDROID_SERIAL=<设备序列号>      # adb devices 里那个
    pytest -m device

为什么单独一个文件
------------------
`test_device_api.py` 验证的是**手机 App 的控制接口**（adb forward 到 8899 再发
HTTP）；这里验证的是**电脑侧把手机流量接进代理**的那条链路（`usb_phone.py`：
adb reverse + 写 `settings put global http_proxy` + 端口守护，守护不覆盖物理拔线）。
两者失败原因完全不同，混在一个文件里排查时看不出是哪一头坏了。

本机这台 ROM 的已知限制
----------------------
`adb shell settings put global ...` 返回 255（缺 `WRITE_SECURE_SETTINGS`），
所以 `connect()` 的**成功路径**在这台机器上跑不通。这不是产品缺陷，是权限限制。
因此用例断言的不是「一定成功」，而是一条更强的不变量：

    **无论成败，手机都不能被留在半配置状态。**

即：失败必须说明卡在哪一阶段、为什么，并把已建的端口映射撤掉；在允许写
`global http_proxy` 的 ROM 上 `connect()` 会真正成功，此时 reverse 必须存在且代理已
指向本机端口，`disconnect()` 后两者都须还原。`http_proxy` 必须与接管前语义一致
（`''` / `null` / `:0` 都算「没有代理」，
见 `_proxy_equivalent`）。这条不变量在任何 ROM 上都成立，也正好是
「接管失败后手机上不了网」这类事故的防线。

安全网：`tools/device_proxy_reset.py` 可以先快照再一键还原，
`--reset` 在写不进去时会如实报告哪几项恢复不了，而不是自己崩掉。
"""
import os
import shutil
import socket

import pytest

import usb_phone as up

pytestmark = pytest.mark.device


def _free_port():
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def _proxy_equivalent(a, b):
    """两份代理快照是否**语义**相同。

    不能逐字节比：`settings get global http_proxy` 在「没有这个字段」时返回
    `null`，而某些 ROM / 早先的操作会留下空串或 `:0` —— 三者都是「没有代理」，
    产品自己也用 `up.cleared()` 把它们归成一类（见 CLEARED_PROXY）。同一次
    测试跑下来，前一条用例留下空串、还原后回到真正的 `null`，逐字节比就会
    误报「代理没还原」（真机 2026-12-09 踩过）。

    真正要抓的残骸是「具体代理地址没还原」：那种值不在 cleared 集合里，
    `up.cleared()` 判不出来，照样会红。
    """
    return all(a.get(k, "") == b.get(k, "") or
               (up.cleared(a.get(k, "")) and up.cleared(b.get(k, "")))
               for k in up.PROXY_KEYS)


@pytest.fixture(scope="module")
def dev():
    """(adb 路径, 序列号)。没有设备时整片跳过，而不是报红。"""
    serial = os.environ.get("ANDROID_SERIAL")
    if not serial:
        pytest.skip("未设置 ANDROID_SERIAL")
    adb = shutil.which("adb")
    if not adb:
        pytest.skip("找不到 adb")
    return adb, serial


def test_list_devices_sees_the_attached_device(dev):
    """`adb devices -l` 的解析要能认出这台机器，并区分「能用」与「要授权」。"""
    adb, serial = dev
    got = up.list_devices(adb)
    serials = [d["serial"] for d in got["devices"]]
    assert serial in serials, "设备没被认出来：%r" % (got,)
    assert not any(d["serial"] == serial for d in got["blocked"]), \
        "设备同时出现在 blocked 里：%r" % (got["blocked"],)


def test_status_before_takeover_does_not_claim_ownership(dev):
    """没接管过就不能显示「已接管」：那会让用户以为流量正被限速。"""
    adb, serial = dev
    st = up.status(adb, serial, _free_port())
    assert st["owned"] is False, st
    assert st["reverse"] is False, st


def test_connect_never_leaves_half_configured_state(dev):
    """接管成功或干净失败，二者必居其一；不许留残骸。

    这条是「拔线 / 权限不足 / 写入被拒」之后手机还能不能上网的底线。
    """
    adb, serial = dev
    port = _free_port()
    before = up.read_proxy(adb, serial)
    res = up.connect(adb, serial, port)
    try:
        assert isinstance(res, dict) and "ok" in res, res
        if not res["ok"]:
            # 失败必须可解释：只说「失败了」，用户既不知道原因也不知道怎么修
            assert res.get("stage"), "没说卡在哪一阶段：%r" % (res,)
            assert res.get("msg"), "没给人能看懂的原因：%r" % (res,)
        # 失败（如 ROM 拒写 global http_proxy）必须回滚本次 reverse；成功接管则要
        # 保留 reverse（否则手机根本没走代理），交给 finally 的 disconnect 撤掉。
        pairs = up.reverse_pairs(adb, serial)
        if res.get("ok"):
            assert up.read_proxy(adb, serial).get("http_proxy") == "127.0.0.1:%d" % port
            assert up._reverse_of(pairs, port) is not None
        else:
            assert up._reverse_of(pairs, port) is None, \
                "失败后仍留着 tcp:%d 的映射：%r" % (port, pairs)
    finally:
        up.disconnect(adb, serial, port)
    after = up.read_proxy(adb, serial)
    assert _proxy_equivalent(after, before), \
        "代理设置没被还原：%r → %r" % (before, after)
    assert up._reverse_of(up.reverse_pairs(adb, serial), port) is None, \
        "disconnect 后仍残留 tcp:%d 映射" % port


def test_disconnect_without_takeover_is_a_noop(dev):
    """没接管过时点「断开」不能报错，也不能顺手改掉别的设置。"""
    adb, serial = dev
    before = up.read_proxy(adb, serial)
    res = up.disconnect(adb, serial, _free_port())
    assert res.get("state") in ("restored", "pending"), res
    assert _proxy_equivalent(up.read_proxy(adb, serial), before), \
        "断开操作改动了代理设置"


def test_watch_daemon_can_be_started_and_stopped(dev):
    """端口守护：装上能起、收得掉。装不上只影响「USB 仍连接时映射消失的自愈」，不该报错。

    注意物理拔线不在守护范围内（真机实测守护随 adbd 进程组一起被结束），
    那条边界由 `docs/device-test-plan.md` 的 D13 记录，不在这里断言。
    """
    adb, serial = dev
    res = up.start_watch(adb, serial, _free_port(), prev="")
    try:
        if not res.get("ok"):
            # 某些 ROM 不允许在 /data/local/tmp 落脚本；这属于降级不是故障
            pytest.skip("这台机器装不上守护：%s" % (res.get("msg"),))
        assert res.get("pid"), "守护起来了却没给出 pid：%r" % (res,)
    finally:
        stop = up.stop_watch(adb, serial)
    assert stop.get("ok") is True, "守护收不掉，会一直挂在手机上：%r" % (stop,)
