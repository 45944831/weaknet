# -*- coding: utf-8 -*-
"""usb_phone 单元回归：解码与路径 / adb 调用层。

从 `tests/test_unit_usb_phone.py` 按分节拆出，用例体与原文件逐字一致。
假 adb 与夹具在 `tests/_usb_fakes.py`；真机行为另由 `test_device_usb.py` 兜底。

`fake` 等夹具从共享模块 import，ruff 会把形参误判成 F811、把 fixture 误判成
未使用导入 F401，已在 ruff.toml / 本文件 import 行定点豁免。
"""
import json
import os
import pytest

import usb_phone as up

pytestmark = pytest.mark.unit

from _usb_fakes import SERIAL, fake, fake_exe  # noqa: E402,F401


@pytest.mark.parametrize("raw,want", [
    (None, ""),
    ("  x  ", "x"),
    (b"  hello  ", "hello"),
    ("中文".encode("utf-8"), "中文"),
    ("中文".encode("gbk"), "中文"),
    (b"\xff\xfe\x00bad", "\ufffd\ufffd\x00bad"),    # 两种编码都解不了才走 replace
])
def test_decode_handles_bytes_and_str(raw, want):
    """adb 在 Windows 上按控制台代码页输出（GBK），在 Linux 上是 UTF-8。"""
    assert up._decode(raw) == want


def test_state_file_lives_under_home():
    """记录必须落在用户目录下：装在 Program Files 里时仓库目录不可写。"""
    p = up._state_file()
    assert p.endswith(up.STATE_NAME)
    assert os.path.expanduser("~") in p


def test_load_state_treats_damage_as_empty(tmp_path, monkeypatch):
    """存档损坏 / 版本不认 / 结构不对，一律当空 —— 不能因此崩掉整个接管流程。"""
    f = tmp_path / "s.json"
    monkeypatch.setattr(up, "_state_file", lambda: str(f))

    assert up.load_state()["devices"] == {}          # 文件不存在

    f.write_text("{不是 json", encoding="utf-8")
    assert up.load_state()["devices"] == {}          # 坏 JSON

    f.write_text(json.dumps({"version": 999, "devices": {"a": {}}}), encoding="utf-8")
    assert up.load_state()["devices"] == {}          # 版本不认

    f.write_text(json.dumps({"version": up.STATE_VERSION, "devices": []}),
                 encoding="utf-8")
    assert up.load_state()["devices"] == {}          # devices 不是 dict

    f.write_text(json.dumps({"version": up.STATE_VERSION,
                             "devices": {SERIAL: {"port": 1}}}), encoding="utf-8")
    assert up.load_state()["devices"][SERIAL] == {"port": 1}


def test_save_state_is_atomic_and_survives_write_failure(tmp_path, monkeypatch):
    """先写临时文件再 replace：中途被 kill 不会留下半个 JSON。"""
    f = tmp_path / "sub" / "s.json"
    monkeypatch.setattr(up, "_state_file", lambda: str(f))
    assert up.save_state({"version": up.STATE_VERSION, "devices": {SERIAL: {}}}) is True
    assert json.loads(f.read_text(encoding="utf-8"))["devices"] == {SERIAL: {}}
    assert not (tmp_path / "sub" / "s.json.tmp").exists(), "临时文件没被清掉"

    monkeypatch.setattr(up, "_state_file", lambda: str(tmp_path / "no" / "\0bad"))
    assert up.save_state({"version": 1, "devices": {}}) is False


def test_record_for_ignores_empty_and_non_dict(tmp_path, monkeypatch):
    f = tmp_path / "s.json"
    monkeypatch.setattr(up, "_state_file", lambda: str(f))
    f.write_text(json.dumps({"version": up.STATE_VERSION,
                             "devices": {SERIAL: {"port": 7}, "bad": "不是 dict"}}),
                 encoding="utf-8")
    assert up.record_for("") is None
    assert up.record_for(SERIAL) == {"port": 7}
    assert up.record_for("bad") is None


def test_pid_alive_rejects_junk_and_reads_real_process():
    """非数字 / 非正数直接判死；当前进程必须判活（否则残留清理会把自己的记录删了）。"""
    for junk in (None, "", "abc", 0, -5):
        assert up._pid_alive(junk) is False
    assert up._pid_alive(os.getpid()) is True


def test_stale_serials_skips_live_owner(tmp_path, monkeypatch):
    """还开着的实例正在接管，动它等于把人家拆了；只有死进程的记录才算残留。"""
    f = tmp_path / "s.json"
    monkeypatch.setattr(up, "_state_file", lambda: str(f))
    f.write_text(json.dumps({"version": up.STATE_VERSION, "devices": {
        "live": {"pid": os.getpid()},
        "dead": {"pid": 999999},
        "nopid": {"port": 1},
        "junk": "不是 dict",
    }}), encoding="utf-8")
    got = dict(up.stale_serials())
    assert "live" not in got, "把活着的主人也当残留了"
    assert "dead" in got and "nopid" in got
    assert "junk" not in got


def test_find_adb_prefers_saved_path_then_skips_missing(tmp_path):
    """用户自己选过的路径排第一：能用默认位置的人根本不会去选。"""
    exe = tmp_path / up.exe_name()
    exe.write_text("", encoding="utf-8")
    assert up.find_adb(str(exe)) == str(exe)
    assert up.find_adb(str(tmp_path / "nope" / up.exe_name())) != str(tmp_path / "nope")


def test_run_rejects_missing_binary():
    for bad in (None, "", "/no/such/adb"):
        with pytest.raises(up.AdbError) as e:
            up.run(bad, ["version"])
        assert "adb" in str(e.value)


def test_run_returns_rc_and_decodes_both_streams(fake_exe):
    exe, script = fake_exe
    rc, out, err = up.run(exe, [script, "devices", "-l"])
    assert rc == 0 and "devices" in out and err == ""

    rc, out, err = up.run(exe, [script, "boom"])
    assert rc == 3 and err == "炸了"


def test_run_turns_timeout_into_adb_error(fake_exe):
    """超时必须变成可读的 AdbError：裸 TimeoutExpired 会让上层整片崩。"""
    exe, script = fake_exe
    with pytest.raises(up.AdbError) as e:
        up.run(exe, [script, "sleep"], timeout=0.3)
    assert "超时" in str(e.value)


def test_version_prefers_the_version_line(fake):
    assert up.version("adb") == "Version 41.0.0"


def test_version_returns_empty_when_adb_fails(monkeypatch):
    def boom(*a, **k):
        raise up.AdbError("坏了")
    monkeypatch.setattr(up, "run", boom)
    assert up.version("adb") == ""


def test_list_devices_separates_usable_from_blocked(fake):
    fake.devices_out = (
        "List of devices attached\n"
        "* daemon started successfully\n"
        "A1\tdevice product:p1 model:M1 device:d1\n"
        "B2\tunauthorized usb:1-1\n"
        "C3\toffline\n"
        "D4\n"                                   # 只有一个字段：跳过
        "\n")
    got = up.list_devices("adb")
    assert [d["serial"] for d in got["devices"]] == ["A1"]
    assert got["devices"][0]["model"] == "M1"
    assert [d["serial"] for d in got["blocked"]] == ["B2", "C3"]


def test_list_devices_raises_with_adb_stderr(fake):
    fake.fail_on["devices -l"] = (1, "", "adb server is out of date")
    with pytest.raises(up.AdbError) as e:
        up.list_devices("adb")
    assert "out of date" in str(e.value)
