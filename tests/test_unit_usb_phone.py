# -*- coding: utf-8 -*-
"""`usb_phone.py` 的单元回归：用一台「假手机」跑通接管与回滚。

为什么要假 adb
--------------
`connect()` 的最后一公里是 `adb shell settings put global http_proxy`，需要
`WRITE_SECURE_SETTINGS`。零售 ROM 基本都不给（本机这台返回 255），所以**成功路径
在真机上根本跑不到**，`test_device_usb.py` 只能验「失败后不留残骸」。

但成功路径恰恰是最危险的一段：写错了会把用户原来的公司代理永久覆盖掉。用假 adb
把手机侧的行为完全脚本化之后，「成功 → 记账 → 回读 → 装守护」和「任意一步失败 →
回滚到原样」两条路径都能确定性复现，而且不需要任何设备。

假手机模拟的是什么
------------------
只模拟 `adb` 的命令行契约（`devices -l` / `reverse` / `settings get|put|delete` /
`push` / `shell`），返回真实 adb 会返回的那几种字符串。真实设备的行为由
`test_device_usb.py` 兜底，两者互补：这边管「逻辑对不对」，那边管「真机认不认」。
"""
import json
import os
import sys

import pytest

import usb_phone as up

pytestmark = pytest.mark.unit

SERIAL = "FAKE1234"


# ---------------------------------------------------------------- 假手机

class FakeAdb:
    """按命令行模式返回预设结果的假 adb，同时记下收到的每条命令。

    `writable=False` 模拟缺 `WRITE_SECURE_SETTINGS` 的 ROM（`settings put`
    返回 255）；`writable=True` 才走得到 `connect()` 的成功路径。
    """

    def __init__(self, writable=True, proxy="", devices=None, watch_alive=True):
        self.writable = writable
        self.proxy = dict(proxy or {})
        self.reverses = []            # [(手机侧, 电脑侧)]
        self.calls = []
        self.watch_alive = watch_alive
        self.watch_pid = 4321
        self.reverse_fail = None      # 设成字符串就模拟 `reverse` 建映射失败
        self.fail_on = {}             # 命令片段 -> (rc, out, err) 或 Exception
        self.devices_out = devices if devices is not None else (
            "List of devices attached\n"
            "%s\tdevice product:redmi model:Redmi_Note device:camellia\n" % SERIAL)

    # -- 记录与匹配 --------------------------------------------------

    def __call__(self, adb, args, timeout=None):
        a = [str(x) for x in args]
        self.calls.append(a)
        joined = " ".join(a)
        for pat, res in self.fail_on.items():
            if pat in joined:
                if isinstance(res, Exception):
                    raise res
                return res
        if a == ["devices", "-l"]:
            return 0, self.devices_out, ""
        if a == ["version"]:
            return 0, "Android Debug Bridge version 1.0.41\nVersion 41.0.0\n", ""
        if a and a[0] == "-s":
            return self._device(a[2:])
        return 0, "", ""

    def _device(self, rest):
        if rest[:2] == ["reverse", "--list"]:
            body = "".join("host-%d %s %s\n" % (i, lft, rgt)
                           for i, (lft, rgt) in enumerate(self.reverses))
            return 0, body, ""
        if rest[:2] == ["reverse", "--remove-all"]:
            self.reverses = []
            return 0, "", ""
        if rest[:2] == ["reverse", "--remove"]:
            want = rest[2]
            left = [p for p in self.reverses if p[0] != want]
            if len(left) == len(self.reverses):
                return 1, "", "adb: error: cannot remove listener '%s': not found" % want
            self.reverses = left
            return 0, "", ""
        if rest[:1] == ["reverse"]:
            if self.reverse_fail:
                return 1, "", "adb: error: %s" % self.reverse_fail
            self.reverses.append((rest[1], rest[2]))
            return 0, "", ""
        if rest[:1] == ["push"]:
            return 0, "1 file pushed, 0 skipped.", ""
        if rest[:3] == ["shell", "settings", "get"]:
            # 真实 adb 对未设置的项返回字符串 "null"，不是空串。返回空串会被
            # `connect()` 的 preflight 当成「三个字段全读不到 = 设备已断开」。
            return 0, self.proxy.get(rest[4], "null"), ""
        if rest[:3] == ["shell", "settings", "put"]:
            if not self.writable:
                return 255, "", ("Error: java.lang.SecurityException: "
                                 "Permission denial: writing to settings requires "
                                 "android.permission.WRITE_SECURE_SETTINGS")
            self.proxy[rest[4]] = rest[5]
            return 0, "", ""
        if rest[:3] == ["shell", "settings", "delete"]:
            if not self.writable:
                return 255, "", "Error: java.lang.SecurityException"
            self.proxy.pop(rest[4], None)
            return 0, "", ""
        if rest[:3] == ["shell", "chmod", "755"]:
            return 0, "", ""
        if rest[:2] == ["shell", "cat"]:
            return 0, str(self.watch_pid) if self.watch_alive else "", ""
        if rest[:3] == ["shell", "kill", "-0"]:
            return (0 if self.watch_alive else 1), "", ""
        if rest[:1] == ["shell"]:
            return 0, "", ""
        return 0, "", ""

    # -- 断言辅助 ----------------------------------------------------

    def commands(self, *words):
        """收到过的、同时包含这几个词的命令条数。"""
        return sum(1 for c in self.calls if all(w in c for w in words))


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """把 `usb_phone.run` 换成假手机，并把接管记录落到临时目录。"""
    monkeypatch.setattr(up, "_state_file",
                        lambda: str(tmp_path / "usb_takeover.json"))
    f = FakeAdb()
    monkeypatch.setattr(up, "run", f)
    return f


@pytest.fixture
def fake_rom(fake):
    """同一台假手机，但 ROM 不给写 settings。"""
    fake.writable = False
    return fake


# ---------------------------------------------------------------- 解码与路径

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


# ---------------------------------------------------------------- adb 调用层

FAKE_SCRIPT = '''\
import sys, time
args = sys.argv[1:]
if args == ["boom"]:
    sys.stderr.write("炸了")
    sys.exit(3)
if args == ["sleep"]:
    time.sleep(5)
print("out:" + " ".join(args))
'''


@pytest.fixture
def fake_exe(tmp_path):
    p = tmp_path / "fake_adb.py"
    p.write_text(FAKE_SCRIPT, encoding="utf-8")
    return sys.executable, str(p)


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


# ---------------------------------------------------------------- 代理读写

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


# ---------------------------------------------------------------- 接管成功路径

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


# ---------------------------------------------------------------- 断开与还原

def test_disconnect_restores_original_proxy_and_removes_reverse(fake):
    fake.proxy["http_proxy"] = "10.0.0.1:3128"
    up.connect("adb", SERIAL, 18896)
    res = up.disconnect("adb", SERIAL, 18896)
    assert res["state"] == "restored", res
    assert fake.proxy["http_proxy"] == "10.0.0.1:3128"
    assert fake.reverses == []
    assert up.record_for(SERIAL) is None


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


# ---------------------------------------------------------------- 守护进程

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
    fake.fail_on["shell sh -c"] = up.AdbError("adb 断了")
    res = up.stop_watch("adb", SERIAL)
    assert res["ok"] is False and "adb 断了" in res["msg"]


# ---------------------------------------------------------------- 状态查询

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
