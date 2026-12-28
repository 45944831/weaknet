# -*- coding: utf-8 -*-
"""USB 接管的手机弱网：选设备 / 接管 / 还原，重点在失败路径的文案。

从 `test_gui_callbacks.py` 拆出（原「USB 手机弱网」），断言与注释一字未改。
探针夹具 `cb` 在 `tests/conftest.py`（实现见 `tests/_cb_probe.py`）；为什么在
子进程里测量、为什么期望写成字面量，见 `tests/test_gui_callbacks.py` 的文件头。
"""
import pytest

from _cb_probe import _step, _texts  # noqa: F401

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------- USB 手机弱网
# gui_usb.py 同样一条用例都没执行过。这一块的难点不在逻辑而在**后果**：接管
# 手机会改系统代理，写坏了手机就上不了网，而用户只看得到一行状态文案。所以下面
# 每一步断言的都是「这行文案有没有把该说的事说清楚」——尤其是失败路径：只说
# 「失败」等于让用户自己去猜手机现在是不是还在断网。

def test_usb_without_adb_says_where_to_get_it(cb):
    """没 adb 不是「未知错误」：用户得知道去 Android SDK 的 platform-tools 找。"""
    st = _step(cb, "usb_refresh_no_adb")
    assert "未找到 adb.exe" in st["state"], st["state"]
    assert st["dialogs"][0][0] == "error", st["dialogs"]
    assert st["dialogs"][0][1] == "USB 手机弱网", st["dialogs"]
    assert "platform-tools" in _texts(st), _texts(st)


def test_usb_refresh_failure_shows_adb_reason_verbatim(cb):
    """adb server 起不来时要把原始报错带出来，否则用户没法搜。"""
    st = _step(cb, "usb_refresh_error")
    assert st["state"].startswith("读取设备失败："), st["state"]
    assert "adb server is out of date" in st["state"], \
        "状态栏把 adb 的原话吞了：%r" % (st["state"],)
    assert st["dialogs"][0][1] == "刷新设备", st["dialogs"]


def test_usb_pick_adb_rejects_missing_file_and_keeps_old_one(cb):
    """选了个不存在的路径：要拦下来，并且不能把原来能用的 adb 换掉。"""
    st = _step(cb, "usb_pick_adb_missing")
    assert st["adb"] and st["adb"].endswith("adb_fake.exe"), \
        "选失败却把已配置的 adb 改掉了：%r" % (st["adb"],)
    assert "文件不存在" in _texts(st), _texts(st)


def test_usb_pick_adb_saves_choice_and_labels_it(cb):
    """选好的路径要落盘（下次启动不用再选）并在面板上写出来。"""
    st = _step(cb, "usb_pick_adb_ok")
    assert st["adb"].endswith("adb.exe"), st["adb"]
    assert st["saved"] == st["adb"], \
        "选完没存进设置：saved=%r" % (st["saved"],)
    assert st["label"] == "adb：" + st["adb"], st["label"]


def test_usb_device_list_shows_model_and_picks_first(cb):
    """有型号就带上型号：两台同型号手机只显示序列号时根本分不清哪台是哪台。"""
    st = _step(cb, "usb_devices_one")
    assert st["values"] == ["Redmi  AAA", "BBB"], st["values"]
    assert st["serial"] == "AAA", "默认没选中第一台：%r" % (st["serial"],)
    assert st["index"] == 0, st["index"]
    assert st["state"] == "已发现 2 台设备，选一台点「连接手机」。", st["state"]


def test_usb_refresh_keeps_what_user_already_selected(cb):
    """刷新一次就把选择弹回第一台，插着三台手机的用户每次都要重选。"""
    st = _step(cb, "usb_devices_keep_selection")
    assert st["serial"] == "BBB", st["serial"]
    assert st["index"] == 1, "下拉框没跟着选中项走：%d" % st["index"]


def test_usb_unauthorized_device_is_named_with_the_fix(cb):
    """未授权是最常见的一种「插了但连不上」，必须点名是哪台、并说清怎么办。"""
    st = _step(cb, "usb_devices_blocked")
    assert "B2" in st["state"] and "unauthorized" in st["state"], st["state"]
    assert st["serial"] is None, "没有可用设备却留着选中态：%r" % (st["serial"],)
    assert st["dialogs"][0][1] == "设备未授权", st["dialogs"]
    assert "允许 USB 调试" in _texts(st), _texts(st)


def test_usb_empty_list_tells_user_what_to_check(cb):
    """「没有可用设备」后面必须跟具体动作，否则用户只会反复点刷新。"""
    st = _step(cb, "usb_devices_empty")
    body = _texts(st)
    assert "没有检测到手机" in st["state"], st["state"]
    assert st["dialogs"][0][1] == "没有可用设备", st["dialogs"]
    assert "USB 调试" in body and "传数据" in body, body
    assert "3." in body, "三件事没列全：%r" % (body,)


def test_usb_quiet_refresh_never_pops_dialog(cb):
    """选完 adb 会自动刷一次；那次是静默的，弹框会盖住用户刚点的按钮。"""
    st = _step(cb, "usb_devices_quiet_no_dialog")
    assert st["dialogs"] == [], st["dialogs"]


def test_usb_combo_selection_decides_which_phone_gets_taken_over(cb):
    st = _step(cb, "usb_pick_event")
    assert st["serial"] == "BBB", "下拉框选了第二台，实际要连的是 %r" % (st["serial"],)


def test_usb_connect_success_records_serial_and_local_port(cb):
    """接管成功要记住「哪台 + 本机哪个端口」：断开时全靠这两个值还原。"""
    st = _step(cb, "usb_connect_ok")
    assert st["on"] is True, "接管成功却没置位"
    assert st["conn"] == "AAA", st["conn"]
    assert st["port"] == 8888, \
        "记下的端口是 %r，应当是本机代理端口 8888（不是手机侧看到的那个）" % (st["port"],)
    assert st["state"] == "已接管 AAA → 127.0.0.1:18888", st["state"]
    assert st["btn"] == "重新连接", \
        "接管后按钮还写着 %r，用户会以为没连上" % (st["btn"],)


def test_usb_connect_without_limiting_says_it_is_plain_proxy(cb):
    """限速没开时流量只是过了一遍代理：不说清楚，用户会以为在测弱网。"""
    st = _step(cb, "usb_connect_ok_but_not_limiting")
    assert st["on"] is True, "接管本身是成功的"
    assert "限速未开启" in st["state"], st["state"]
    assert "等同直连" in st["state"], st["state"]


def test_usb_settings_rejection_explains_the_rom_limit(cb):
    """写不进全局代理是国产 ROM 的常态，不是用户操作错 —— 要给出替代途径。"""
    st = _step(cb, "usb_connect_rejected")
    assert st["on"] is False, "失败了却记成已接管，断开时会去清一台没接管的手机"
    assert st["state"] == "连接失败（settings）", st["state"]
    assert st["dialogs"][0][1] == "手机拒绝了代理设置", st["dialogs"]
    body = _texts(st)
    assert "WRITE_SECURE_SETTINGS" in body, body
    assert "VpnService" in body, "没给出「装 APK」这条退路：%r" % (body,)
    assert "Wi-Fi 手动代理" in body and "右上角" in body, \
        "提到了 Wi-Fi 退路却没指向卡片右上角的入口：%r" % (body,)


def test_usb_connect_failure_is_titled_by_stage(cb):
    """每种失败给不同的标题：全写成「连接失败」的话，用户不知道该去查哪一环。

    三种失败写在同一个用例里而不是 parametrize：负对照脚本是直接拿观察结果调
    用例函数的，带参数的用例它调不动（会以「抛了非断言异常」记一笔），那三条
    断言就再也不会有变异去验证它们还在不在。
    """
    want = {
        "usb_connect_preflight": ("preflight", "读不到手机状态"),
        "usb_connect_reverse": ("reverse", "端口映射失败"),
        "usb_connect_unknown_stage": ("adb", "连接手机失败"),
    }
    for name, (stage, title) in want.items():
        st = _step(cb, name)
        assert st["on"] is False, "%s 失败却记成已接管" % name
        assert st["state"] == "连接失败（%s）" % stage, "%s: %s" % (name, st["state"])
        assert st["dialogs"][0][1] == title, "%s: %s" % (name, st["dialogs"])
        assert st["dialogs"][0][2], "%s 弹了个空框" % name


def test_usb_previous_phone_must_be_restored_before_taking_over_new_one(cb):
    """上一台没还原就接新机 = 两台手机同时指着本机，而界面只记得后一台。"""
    st = _step(cb, "usb_connect_prev_cleanup")
    assert st["on"] is False, "上一台没还原却继续接管了新机"
    assert st["state"] == "连接失败（prev-cleanup）", st["state"]
    assert st["dialogs"][0][1] == "上一台手机未还原", st["dialogs"]
    assert "OLD" in _texts(st), "没说清是哪一台没还原：%r" % (_texts(st),)


def test_usb_previous_phone_pending_does_not_block_new_connection(cb):
    """回读不了不等于没还原（手机多半已经拔了）：拦住新连接只会让人干着急。"""
    st = _step(cb, "usb_connect_prev_pending")
    assert st["on"] is True, "待确认状态被当成了失败"
    assert "已接管 AAA" in st["state"], st["state"]


def test_usb_connect_without_device_points_at_refresh(cb):
    st = _step(cb, "usb_connect_no_device")
    assert st["state"] == "还没选设备 —— 先点「🔄 刷新设备」。", st["state"]
    assert st["dialogs"][0][1] == "连接手机", st["dialogs"]
    assert "刷新设备" in _texts(st), _texts(st)


def test_usb_disconnect_restored_resets_the_button(cb):
    st = _step(cb, "usb_disconnect_restored")
    assert st["on"] is False, st["on"]
    assert st["state"] == "已断开，手机恢复直连", st["state"]
    assert st["btn"] == "连接手机", \
        "还原后按钮还写着 %r，用户不知道还能不能再连" % (st["btn"],)


def test_usb_disconnect_pending_says_reconnect_and_disconnect_again(cb):
    """命令下发但读不回来：既不能报成功也不能报失败，得告诉用户下一步做什么。"""
    st = _step(cb, "usb_disconnect_pending")
    assert st["on"] is False, "已经下发还原，界面不该还显示着「已接管」"
    assert "无法回读确认" in st["state"], st["state"]
    assert "再点一次「断开」" in st["state"], st["state"]


def test_usb_disconnect_failure_keeps_takeover_flag_and_manual_steps(cb):
    """还原失败必须留着「已接管」：清了标志界面就骗人「手机好了」，而它还断着网。"""
    st = _step(cb, "usb_disconnect_failed")
    assert st["on"] is True, "还原失败却把接管状态清了，用户会以为手机已经恢复"
    assert "还原手机失败" in st["state"], st["state"]
    assert "请手动检查手机代理" in st["state"], st["state"]
    assert st["dialogs"][0][1] == "还原手机失败", st["dialogs"]
    assert "http_proxy :0" in _texts(st), \
        "没给出能直接粘的命令：%r" % (_texts(st),)


def test_usb_disconnect_without_adb_tells_user_to_fix_it_by_hand(cb):
    """adb 没了就真的清不掉，这时候含糊其辞等于让手机一直上不了网。"""
    st = _step(cb, "usb_disconnect_no_adb")
    assert "无法自动还原" in st["state"], st["state"]
    assert st["dialogs"][0][1] == "无法还原手机", st["dialogs"]
    assert "手动" in _texts(st), _texts(st)


def test_usb_disconnect_wait_runs_synchronously(cb):
    """退出路径用 wait=True：没有事件循环可等，必须当场拿到结果。"""
    st = _step(cb, "usb_disconnect_wait_sync")
    assert st["on"] is False, st["on"]
    assert st["state"] == "已断开，手机恢复直连", st["state"]


def test_usb_close_restores_phone_before_exit(cb):
    """直接关窗也要还原：否则手机重启前一直指着一个已经关掉的端口。"""
    st = _step(cb, "usb_restore_on_close")
    assert st["on"] is False, "退出时没还原手机代理"
    assert st["state"] == "已断开，手机恢复直连", st["state"]


def test_usb_close_without_takeover_does_nothing(cb):
    st = _step(cb, "usb_restore_on_close_no_device")
    assert st["unchanged"] is True, "没接管过却改动了状态文案"


def test_usb_background_job_releases_busy_state(cb):
    """后台任务做完必须解锁按钮，否则整个 USB 面板会一直卡在「连接中…」。"""
    st = _step(cb, "usb_run_real_thread")
    assert st["done"] == 1, "后台结果没回到主线程：%r" % (st["done"],)
    assert st["busy_after"] is False, "跑完还标着忙"
    assert st["btn_state"] == "normal", st["btn_state"]


def test_usb_background_exception_becomes_readable_failure(cb):
    """后台线程抛异常不能悄悄消失：要变成一条能显示给用户的失败结果。"""
    st = _step(cb, "usb_run_wraps_exception")
    assert st["stage"] == "adb", st["stage"]
    assert st["msg"] == "RuntimeError: adb 炸了", st["msg"]


def test_usb_buttons_lock_while_busy_and_restore_after(cb):
    """忙时按钮置灰 + 文案改「连接中…」，闲时两个都要回来。"""
    st = _step(cb, "usb_run_busy_is_ignored")
    assert st["busy_state"] == "disabled", st["busy_state"]
    assert st["busy_text"] == "连接中…", st["busy_text"]
    assert st["scan_state"] == "disabled", "扫描按钮在忙时还能点，会并发起第二个 adb"
    assert st["still_busy"] is True, "忙时又起了一个后台任务"
    assert st["idle_text"] == "连接手机", st["idle_text"]
    assert st["idle_state"] == "normal", st["idle_state"]


def test_usb_stale_takeover_is_surfaced_and_preselected(cb):
    """上次进程被强杀留下的接管：要主动提示并选中那台，否则用户点「断开」清的是
    下拉框里那台正常手机，残留那台继续断网。"""
    st = _step(cb, "usb_stale_hint")
    assert st["loaded"] is True, \
        "没读回用户选过的 adb 路径 —— 「已指定」这条分支没走到"
    assert "上次未清理" in st["state"] and "STALE1" in st["state"], st["state"]
    assert st["hot"] == ["STALE1"], st["hot"]
    assert st["hot_hint"] is True, "在线残留没提示"
    assert st["cold_hint"] is True, "离线残留没提示「插回后会自动还原 / 也可点断开」"
    assert st["auto_selected"] == "STALE1", \
        "唯一一台在线残留没被自动选中，用户会去断开另一台：%r" % (st["auto_selected"],)


def test_usb_non_dict_result_is_reported_as_failure(cb):
    """adb 层返回了意料之外的东西：当成失败报出来，不能当成功往下走。"""
    st = _step(cb, "usb_run_non_dict_result")
    assert st["ok"] is False, st["ok"]
    assert "意外的结果" in st["msg"], st["msg"]
