# -*- coding: utf-8 -*-
"""usb_phone 单元回归：代理读写 / 接管成功路径 / 断开与还原。

从 `tests/test_unit_usb_phone.py` 按分节拆出，用例体与原文件逐字一致。
假 adb 与夹具在 `tests/_usb_fakes.py`；真机行为另由 `test_device_usb.py` 兜底。

`fake` 等夹具从共享模块 import，ruff 会把形参误判成 F811、把 fixture 误判成
未使用导入 F401，已在 ruff.toml / 本文件 import 行定点豁免。
"""
import os
import pytest

import usb_phone as up

pytestmark = pytest.mark.unit

from _usb_fakes import SERIAL, fake, fake_rom  # noqa: E402,F401


def test_read_proxy_returns_empty_for_failed_reads(fake):
    """读不到就记空串：记成 None 会让后续 `cleared()` 判断出岔子。"""
    fake.fail_on["settings get"] = (1, "", "denied")
    assert up.read_proxy("adb", SERIAL) == {k: "" for k in up.PROXY_KEYS}


def test_put_proxy_reports_rejection_text(fake_rom):
    ok, txt = up._put_proxy("adb", SERIAL, "127.0.0.1:8888")
    assert ok is False and "WRITE_SECURE_SETTINGS" in txt


def test_clear_proxy_writes_zero_then_deletes(fake):
    """写 :0 再删字段：MIUI 会把代理镜像进 Wi-Fi 配置，只删全局行清不掉。"""
    fake.proxy["http_proxy"] = "1.2.3.4:8080"
    assert up._clear_proxy("adb", SERIAL) == []
    assert fake.commands("settings", "put", ":0") == 1
    assert fake.commands("settings", "delete") == len(up.PROXY_KEYS)
    assert up.cleared(fake.proxy.get("http_proxy", "")), fake.proxy


def test_clear_proxy_ignores_rejected_writes_but_disconnect_catches_it(fake_rom):
    """写不进去时 `_clear_proxy` 自己不出错，兜底靠 `disconnect` 的回读校验。

    这是个**有意保留**的分工：`_clear_proxy` 只收集「adb 调用本身抛错」，
    写入被拒（rc=255）由调用方回读确认。这里把实际行为钉住，同时验证兜底真的
    生效 —— 只要 `disconnect` 会报 failed，用户就不会以为手机已经干净了。
    """
    fake_rom.proxy["http_proxy"] = "127.0.0.1:9"
    assert up._clear_proxy("adb", SERIAL) == []          # 写入被拒不算「调用出错」

    res = up.disconnect("adb", SERIAL, 18911)
    assert res["state"] == "failed", res                 # 但整体必须报失败
    assert "仍残留" in res["msg"], res["msg"]


def test_restore_proxy_writes_original_and_compat_fields(fake):
    prev = {"http_proxy": "10.0.0.1:3128",
            "global_http_proxy_host": "10.0.0.1",
            "global_http_proxy_port": "3128"}
    assert up._restore_proxy("adb", SERIAL, prev) == []
    assert fake.proxy["http_proxy"] == "10.0.0.1:3128"
    assert fake.proxy["global_http_proxy_host"] == "10.0.0.1"
    assert fake.proxy["global_http_proxy_port"] == "3128"


def test_restore_proxy_clears_when_there_was_none(fake):
    fake.proxy["http_proxy"] = "127.0.0.1:9"
    assert up._restore_proxy("adb", SERIAL, {"http_proxy": "null"}) == []
    assert up.cleared(fake.proxy.get("http_proxy", "")), fake.proxy


def test_restore_proxy_refuses_unsafe_value(fake):
    """恢复记录被篡改时，不能把字符串拼进设备 shell。

    `settings put` 经设备 sh 二次解析，`;`/`$()` 会直接执行 —— 这是命令注入。
    """
    prev = {"http_proxy": "1.2.3.4:8080; rm -rf /data/local/tmp/x"}
    errs = up._restore_proxy("adb", SERIAL, prev)
    assert errs and "不安全" in errs[0], errs
    joined = [" ".join(c) for c in fake.calls]
    assert not any("rm -rf" in s for s in joined), joined
    assert up.cleared(fake.proxy.get("http_proxy", "")), fake.proxy


def test_restore_proxy_refuses_unsafe_compat_field(fake):
    """兼容字段同样要过 safe_proxy_value，不能只校验主字段。"""
    prev = {"http_proxy": "10.0.0.1:3128", "global_http_proxy_host": "$(id)"}
    errs = up._restore_proxy("adb", SERIAL, prev)
    assert any("不安全" in e for e in errs), errs
    joined = [" ".join(c) for c in fake.calls]
    assert not any("$(id)" in s for s in joined), joined
    assert fake.proxy["http_proxy"] == "10.0.0.1:3128"


def test_connect_success_records_and_verifies(fake):
    """真机上跑不到的那条路：建映射 → 记账 → 清兼容字段 → 写代理 → 回读 → 装守护。"""
    res = up.connect("adb", SERIAL, 18888)
    assert res["ok"] is True, res
    assert res["stage"] == "done"
    assert res["proxy"] == "127.0.0.1:18888"
    assert fake.proxy["http_proxy"] == "127.0.0.1:18888"
    assert ("tcp:18888", "tcp:18888") in fake.reverses

    rec = up.record_for(SERIAL)
    assert rec and rec["port"] == 18888 and rec["reverse_created"] is True
    # 原来没有代理（adb 返回字符串 "null"）：要原样记下来，断开时才知道该清空
    assert up.cleared(rec["prev"]["http_proxy"]), rec["prev"]
    assert rec["pid"] == os.getpid()


def test_connect_preserves_existing_company_proxy_in_record(fake):
    """接管前用户有公司代理：必须原样记下来，断开时还原成它而不是「清空」。"""
    fake.proxy["http_proxy"] = "10.0.0.1:3128"
    res = up.connect("adb", SERIAL, 18889)
    assert res["ok"] is True, res
    assert res["restore_to"] == "10.0.0.1:3128"
    assert up.record_for(SERIAL)["prev"]["http_proxy"] == "10.0.0.1:3128"
    assert fake.proxy["http_proxy"] == "127.0.0.1:18889"


def test_connect_reuses_existing_reverse_without_owning_it(fake):
    """映射是别人建的（比如用户自己 adb reverse 过）：不能撤，也不能记成自己建的。"""
    fake.reverses.append(("tcp:18890", "tcp:18890"))
    res = up.connect("adb", SERIAL, 18890)
    assert res["ok"] is True, res
    assert up.record_for(SERIAL)["reverse_created"] is False


def test_connect_fails_cleanly_when_rom_rejects_settings(fake_rom):
    """缺权限的 ROM：必须回滚到原样，并把原因原封不动交给界面。"""
    fake_rom.proxy["http_proxy"] = "10.0.0.1:3128"
    res = up.connect("adb", SERIAL, 18891)
    assert res["ok"] is False and res["stage"] == "settings", res
    assert "WRITE_SECURE_SETTINGS" in res["msg"]
    assert fake_rom.reverses == [], "失败后还留着端口映射：手机从此上不了网"
    assert fake_rom.proxy["http_proxy"] == "10.0.0.1:3128", "原代理没还原"
    assert up.record_for(SERIAL) is None, "失败后还留着接管记录"


def test_connect_rejects_unreadable_preflight(fake):
    """三个字段全读不到 = 设备已断开：这时改设置等于在盲区里动别人的手机。"""
    fake.fail_on["settings get"] = (1, "", "device offline")
    res = up.connect("adb", SERIAL, 18892)
    assert res["ok"] is False and res["stage"] == "preflight"
    assert fake.reverses == []
    assert not fake.commands("settings", "put")


def test_connect_rolls_back_when_reverse_fails(fake):
    fake.reverse_fail = "cannot bind listener: Address already in use"
    res = up.connect("adb", SERIAL, 18893)
    assert res["ok"] is False and res["stage"] == "reverse", res
    assert "Address already in use" in res["msg"]
    assert up.record_for(SERIAL) is None


def test_connect_rolls_back_when_readback_disagrees(fake):
    """写进去了但读回来不是它 = 没生效（有的 ROM 会静默改写）。"""
    original = fake._device

    def tamper(rest):
        if rest[:3] == ["shell", "settings", "get"] and rest[4] == "http_proxy" \
                and fake.proxy.get("http_proxy", "").startswith("127.0.0.1:"):
            return 0, "10.0.0.9:9999", ""       # 回读被 ROM 改写
        return original(rest)

    fake._device = tamper
    res = up.connect("adb", SERIAL, 18894)
    assert res["ok"] is False and res["stage"] == "verify", res
    assert "回读校验失败" in res["msg"]
    assert fake.reverses == []
    assert up.record_for(SERIAL) is None


def test_connect_still_succeeds_when_watch_cannot_start(fake):
    """守护装不上只影响「拔线后自愈」，不能让整次接管算失败。"""
    fake.watch_alive = False
    res = up.connect("adb", SERIAL, 18895)
    assert res["ok"] is True, res
    assert res["watch"] is False
    assert "守护进程未启动" in res["watch_msg"]
    assert fake.proxy["http_proxy"] == "127.0.0.1:18895"


def test_disconnect_restores_original_proxy_and_removes_reverse(fake):
    fake.proxy["http_proxy"] = "10.0.0.1:3128"
    up.connect("adb", SERIAL, 18896)
    res = up.disconnect("adb", SERIAL, 18896)
    assert res["state"] == "restored", res
    assert fake.proxy["http_proxy"] == "10.0.0.1:3128"
    assert fake.reverses == []
    assert up.record_for(SERIAL) is None


def test_disconnect_restores_proxy_before_removing_reverse(fake):
    """先恢复出口、再拆隧道：反过来的话，撤完映射就断线，手机会一直指着
    已经没人监听的本地端口（表现为「断开后整机断网」）。"""
    fake.proxy["http_proxy"] = "10.0.0.1:3128"
    up.connect("adb", SERIAL, 18898)
    fake.calls.clear()
    up.disconnect("adb", SERIAL, 18898)
    joined = [" ".join(c) for c in fake.calls]
    i_proxy = next(i for i, s in enumerate(joined)
                   if "settings put global http_proxy 10.0.0.1:3128" in s)
    i_rev = next(i for i, s in enumerate(joined) if "reverse --remove" in s)
    assert i_proxy < i_rev, "代理必须先于 reverse 恢复：%r" % joined


def test_disconnect_without_record_clears_proxy(fake):
    """没有记账（老版本接管 / 记录被删）：只能按「清空」处理，但必须清干净。"""
    fake.proxy["http_proxy"] = "127.0.0.1:18897"
    res = up.disconnect("adb", SERIAL, 18897)
    assert res["state"] == "restored", res
    assert up.cleared(fake.proxy.get("http_proxy", "")), fake.proxy


def test_disconnect_keeps_proxy_someone_else_changed(fake):
    """手机代理已被别的程序改掉：不能拿我们的旧快照覆盖回去。"""
    up.connect("adb", SERIAL, 18898)
    fake.proxy["http_proxy"] = "172.16.0.5:8080"
    res = up.disconnect("adb", SERIAL, 18898)
    assert res["state"] == "restored", res
    assert fake.proxy["http_proxy"] == "172.16.0.5:8080"
    assert "保留现状" in res["msg"]


def test_disconnect_keeps_reverse_created_by_others(fake):
    """映射不是我们建的：断开时不能顺手删掉别人的转发。"""
    fake.reverses.append(("tcp:18899", "tcp:18899"))
    up.connect("adb", SERIAL, 18899)              # 复用已有映射
    res = up.disconnect("adb", SERIAL, 18899)
    assert res["state"] == "restored", res
    assert ("tcp:18899", "tcp:18899") in fake.reverses, "把别人的映射撤了"
    assert "由其它程序建立" in res["msg"]


def test_disconnect_reports_pending_when_readback_fails(fake):
    """手机已拔线：还原指令下发不出去，要说「插回后再点一次」，不能谎报已恢复。"""
    up.connect("adb", SERIAL, 18900)
    fake.fail_on["settings get"] = (1, "", "device offline")
    res = up.disconnect("adb", SERIAL, 18900)
    assert res["state"] == "pending", res
    assert "再点一次" in res["msg"]
    assert up.record_for(SERIAL) is not None, "没确认干净就删记录，下次插回就查不到了"


def test_disconnect_tolerates_already_missing_reverse(fake):
    """手机重插过，映射早没了：`not found` 不算错误。"""
    up.connect("adb", SERIAL, 18901)
    fake.reverses = []
    res = up.disconnect("adb", SERIAL, 18901)
    assert res["state"] == "restored", res


def test_disconnect_without_serial_is_rejected(fake):
    res = up.disconnect("adb", "", 18902)
    assert res["ok"] is False and res["state"] == "failed"
    assert fake.calls == []


def _seed_record(port, prev):
    up._remember(SERIAL, {"port": port, "proxy": "127.0.0.1:%d" % port,
                          "prev": prev, "reverse_created": True,
                          "at": 0.0, "pid": os.getpid()})


def test_disconnect_restores_compat_fields_when_main_proxy_empty(fake):
    """原代理只保存在兼容字段：三个字段按各自原值恢复，不能被整组清空（复审 04）。"""
    _seed_record(18888, {"http_proxy": "null",
                         "global_http_proxy_host": "10.0.0.1",
                         "global_http_proxy_port": "3128"})
    fake.proxy["http_proxy"] = "127.0.0.1:18888"
    fake.reverses.append(("tcp:18888", "tcp:18888"))

    res = up.disconnect("adb", SERIAL, 18888)

    assert res["state"] == "restored", res
    assert fake.proxy.get("global_http_proxy_host") == "10.0.0.1"
    assert fake.proxy.get("global_http_proxy_port") == "3128"
    assert up.cleared(fake.proxy.get("http_proxy", "")), fake.proxy
    assert up.record_for(SERIAL) is None


def test_rollback_keeps_record_when_device_offline(fake):
    """新代理写入后设备掉线：回读与回滚都失败，原始快照必须保留（复审 04）。"""
    prev = {"http_proxy": "10.0.0.1:3128",
            "global_http_proxy_host": "null", "global_http_proxy_port": "null"}
    rec = {"port": 18888, "proxy": "127.0.0.1:18888", "prev": prev,
           "reverse_created": True, "pending": False}
    up._remember(SERIAL, rec)
    fake.proxy["http_proxy"] = "127.0.0.1:18888"
    fake.fail_on["settings"] = up.AdbError("device offline")
    fake.fail_on["reverse --remove"] = up.AdbError("device offline")

    notes = up._rollback("adb", SERIAL, rec)

    assert notes, "回滚失败必须上报"
    kept = up.record_for(SERIAL)
    assert kept is not None, "设备掉线时删记录会永久丢失原代理快照"
    assert kept["prev"]["http_proxy"] == "10.0.0.1:3128"


def test_disconnect_keeps_mapping_when_restore_rejected(fake):
    """设备在线但拒绝写回原代理：返回 failed，手机仍指着本地端口，映射不能撤（复审 04）。"""
    _seed_record(18888, {"http_proxy": "10.0.0.1:3128",
                         "global_http_proxy_host": "null",
                         "global_http_proxy_port": "null"})
    fake.proxy["http_proxy"] = "127.0.0.1:18888"
    fake.reverses.append(("tcp:18888", "tcp:18888"))
    fake.fail_on["settings put global http_proxy 10.0.0.1:3128"] = (255, "", "denied")

    res = up.disconnect("adb", SERIAL, 18888)

    assert res["state"] == "failed", res
    assert fake.proxy["http_proxy"] == "127.0.0.1:18888"
    assert fake.reverses == [("tcp:18888", "tcp:18888")], "代理没恢复前撤映射会让手机立刻断网"
    assert up.record_for(SERIAL) is not None


def test_disconnect_reports_partial_restore_when_compat_port_write_rejected(fake):
    """仅兼容端口写回被拒：不能报 restored 并删记录，必须留记录重试（复审 04）。"""
    _seed_record(18888, {"http_proxy": "10.0.0.1:3128",
                         "global_http_proxy_host": "10.0.0.1",
                         "global_http_proxy_port": "3128"})
    fake.proxy["http_proxy"] = "127.0.0.1:18888"
    fake.proxy["global_http_proxy_host"] = "10.0.0.1"
    # 兼容端口字段已缺失（接管时被清掉），写回又被拒
    fake.fail_on["settings put global global_http_proxy_port"] = (1, "", "write failed")
    fake.reverses.append(("tcp:18888", "tcp:18888"))

    res = up.disconnect("adb", SERIAL, 18888)

    assert res["state"] == "failed", res
    assert fake.proxy["http_proxy"] == "10.0.0.1:3128", "主字段应已恢复"
    assert up.record_for(SERIAL) is not None, "部分失败要留记录供重试"
    assert fake.reverses == [("tcp:18888", "tcp:18888")]
