# -*- coding: utf-8 -*-
"""小模块的异常/边界路径回归：usb_transport / wn_notes / wn_netutil /
wn_session / wn_identity / update_check / gui.theme。

补的是「出错时程序仍守住契约」的分支：异常要转成返回值或可读错误，
状态计数要回滚或按 0 兜底，不能让异常漏给上层或把已有状态改坏。
这些分支不依赖真机、不依赖外网，也不依赖真实 Tk 窗口。
"""
import gc
import socket
import subprocess
import sys
import time
import types

import pytest

import gui.theme as T
from gui.usb import wifi_manual_help
import update_check as UC
import usb_transport as UT
import wn_identity as ID
import wn_netutil as NU
import wn_notes as NT
import wn_ports as WP
import wn_preset as P
import wn_session as SESS
import weaknet as W
from conftest import reset_engine_state

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _fresh():
    reset_engine_state()
    try:
        yield
    finally:
        reset_engine_state()


# ---------------------------------------------------------------- usb_transport

class _FakeOs:
    """最小 os 替身：只提供被测函数用到的 name / path.isfile。"""

    def __init__(self, name="nt", isfile=None):
        self.name = name
        self.path = types.SimpleNamespace(isfile=isfile or (lambda p: False))


def _fake_subprocess(run):
    return types.SimpleNamespace(run=run, TimeoutExpired=subprocess.TimeoutExpired)


def test_find_adb_skips_blank_and_duplicate_candidates(monkeypatch):
    """空候选与重复候选必须跳过：既不 stat 空路径，也不反复 stat 同一路径。"""
    monkeypatch.setattr(UT, "os", _FakeOs())
    monkeypatch.setattr(UT, "candidate_paths",
                        lambda saved=None: ["", "/no/adb", "/no/adb"])
    assert UT.find_adb() is None


def test_find_adb_treats_stat_failure_as_missing(monkeypatch):
    """isfile 自己抛异常（权限/坏路径）不能中断搜索，最终按「找不到」返回 None。"""
    def boom(_p):
        raise OSError("stat failed")

    monkeypatch.setattr(UT, "os", _FakeOs(isfile=boom))
    monkeypatch.setattr(UT, "candidate_paths", lambda saved=None: ["/a", "/b"])
    assert UT.find_adb() is None


def test_run_maps_file_not_found_to_adb_error(monkeypatch):
    """可执行文件在 isfile 之后消失：要变成可读的 AdbError，不能裸抛。"""
    def boom(*a, **k):
        raise FileNotFoundError(2, "no such file")

    monkeypatch.setattr(UT, "os", _FakeOs(isfile=lambda p: True))
    monkeypatch.setattr(UT, "subprocess", _fake_subprocess(boom))
    with pytest.raises(UT.AdbError) as e:
        UT.run("/fake/adb", ["version"])
    assert "无法执行" in str(e.value)


def test_run_maps_os_error_to_adb_error(monkeypatch):
    """权限拒绝等 OSError 要带上原因转成 AdbError，方便用户定位。"""
    def boom(*a, **k):
        raise OSError(5, "access denied")

    monkeypatch.setattr(UT, "os", _FakeOs(isfile=lambda p: True))
    monkeypatch.setattr(UT, "subprocess", _fake_subprocess(boom))
    with pytest.raises(UT.AdbError) as e:
        UT.run("/fake/adb", ["version"])
    assert "调用失败" in str(e.value) and "denied" in str(e.value)


def test_run_omits_creationflags_on_posix(monkeypatch):
    """非 Windows 不传 CREATE_NO_WINDOW（那是 Win32 专用参数）。"""
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw)
        return types.SimpleNamespace(returncode=0, stdout=b"ok", stderr=b"")

    monkeypatch.setattr(UT, "os", _FakeOs(name="posix", isfile=lambda p: True))
    monkeypatch.setattr(UT, "subprocess", _fake_subprocess(fake_run))
    assert UT.run("/fake/adb", ["version"]) == (0, "ok", "")
    assert "creationflags" not in seen


# ---------------------------------------------------------------- wn_notes

class _NoBlocks:
    """split 返回空列表的文档对象：覆盖「一个块都拆不出」的防御分支。"""

    def split(self, sep):
        return []


def test_combo_doc_parts_empty_blocks_returns_empty_triplet():
    assert NT.combo_doc_parts(_NoBlocks()) == ("", [], [])


def test_combo_doc_parts_skips_short_example_block():
    """不足 4 行的例子块被跳过，不影响说明段与其余块。"""
    doc = "intro" + NT.COMBO_DOC_SEP + "只有名字\n只有描述"
    intro, examples, tips = NT.combo_doc_parts(doc)
    assert intro == "intro"
    assert examples == []
    assert tips == []


# ---------------------------------------------------------------- wn_netutil

def test_tune_gc_returns_none_when_gc_fails(monkeypatch):
    """GC 调优失败不能挡住启动：返回 None 而不是抛异常。"""
    def boom(*a, **k):
        raise RuntimeError("gc broken")

    monkeypatch.setattr(gc, "collect", boom)
    assert NU._tune_gc() is None


def test_tune_gc_skips_freeze_when_unavailable(monkeypatch):
    """解释器没有 gc.freeze 时仍要能设阈值，不能 AttributeError。"""
    old = gc.get_threshold()
    monkeypatch.delattr(gc, "freeze")
    try:
        assert NU._tune_gc() == (20000, 50, 100)
    finally:
        gc.set_threshold(*old)


def test_find_free_port_falls_back_to_first_non_excluded_candidate(monkeypatch):
    """全部候选都绑不上时返回第一个未被排除的候选；limit=0 时退回 start。"""
    monkeypatch.setattr(WP, "can_bind", lambda p, host="127.0.0.1": False)
    assert NU.find_free_port(25000, limit=3, exclude=(25000,)) == 25001
    assert NU.find_free_port(25000, limit=0) == 25000


def test_can_bind_false_for_port_already_listening():
    """真实占用的端口必须判 False，否则端口顺延会撞上别的服务。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    try:
        assert WP.can_bind(s.getsockname()[1], "127.0.0.1") is False
    finally:
        s.close()


# ---------------------------------------------------------------- wn_session

def test_full_fault_counts_buckets_missing_type_as_unknown():
    """事件缺 type 或不是 dict 时归到 "?"，与 report_gen 的口径一致。"""
    W.G.events.extend([
        {"type": "config"},
        {"no_type": 1},
        "not-a-dict",
    ])
    counts = SESS.full_fault_counts()
    assert counts["?"] == 2
    assert counts["config"] == 1


def test_record_test_scene_ignored_when_session_closed():
    """没开测试会话时不记场景，避免停止后点场景污染下一次报告。"""
    W.G.test_open = False
    SESS.record_test_scene({"name": "x"}, "k")
    assert W.G.test_scenes == []


def test_session_payload_non_numeric_base_and_faults_are_zero():
    """基线里混进非数字（老存档/坏数据）时按 0 处理，不能崩掉报告。"""
    SESS.begin_test_session()
    W.G.test_base = {"total": "bad"}
    W.G.conns_total = 5
    W.G.test_fault_base = {"timeout": "bad"}
    W.G.fault_cum["timeout"] = 3
    W.G.fault_cum["dns"] = 2
    s = SESS.test_session_payload()
    assert s["total"] == 0
    assert s["faults"]["timeout"] == 0
    assert s["faults"]["dns"] == 2


# ---------------------------------------------------------------- wn_identity

def test_settings_file_falls_back_when_preset_dir_lookup_fails(monkeypatch):
    """候选目录探测抛异常时退回当前目录下的文件名，不能让读设置崩。"""
    def boom():
        raise OSError("no home")

    monkeypatch.setattr(P, "_preset_files", boom)
    assert str(ID._settings_file()) == "weaknet_settings.json"


def test_default_user_name_falls_back_when_hostname_fails(monkeypatch):
    monkeypatch.delenv("USERNAME", raising=False)
    monkeypatch.delenv("USER", raising=False)

    def boom():
        raise OSError("no host")

    monkeypatch.setattr(ID.socket, "gethostname", boom)
    assert ID._default_user_name() == "WeakNet"


def test_load_settings_logs_and_returns_empty_on_read_error(monkeypatch):
    """读设置失败要记日志并返回空 dict，不能把异常漏给启动流程。"""
    class _BadPath:
        def exists(self):
            raise OSError("disk gone")

        def __str__(self):
            return "bad-settings.json"

    logged = []
    monkeypatch.setattr(ID, "_settings_file", lambda: _BadPath())
    monkeypatch.setattr(ID, "log", lambda msg: logged.append(msg))
    assert ID.load_settings() == {}
    assert logged and "设置读取失败" in logged[0]


def test_share_fail_cleanup_drops_expired_entries_when_table_is_large():
    """失败表超过 512 条时清掉过期项，未过期的保留。"""
    now = time.monotonic()
    table = {"old-%d" % i: {"n": 1, "until": 0.0} for i in range(512)}
    table["keep"] = {"n": 1, "until": now + 1000}
    W.G.share_fail.clear()
    W.G.share_fail.update(table)
    ID.note_share_fail("9.9.9.9")
    assert "old-0" not in W.G.share_fail
    assert "keep" in W.G.share_fail
    assert "9.9.9.9" in W.G.share_fail


# ---------------------------------------------------------------- update_check

def test_safe_page_url_rejects_bad_port_and_whitespace():
    """畸形端口与含空白的地址都要退回硬编码发布页。"""
    bad_port = "https://github.com:999999999999/45944831/weaknet/releases/latest"
    assert UC.safe_page_url(bad_port) == "https://github.com/45944831/weaknet/releases/latest"
    spaced = "https://github.com/45944831/weaknet/releases/tag/v1 x"
    assert UC.safe_page_url(spaced) == "https://github.com/45944831/weaknet/releases/latest"


def test_parse_version_returns_empty_on_int_overflow(monkeypatch):
    """数字段大到 int() 溢出时返回空元组，不能抛给界面线程。"""
    def boom(_s):
        raise OverflowError("too big")

    monkeypatch.setattr(UC, "int", boom, raising=False)
    assert UC.parse_version("v1.2") == ()


# ---------------------------------------------------------------- gui.theme

def test_detect_dark_frozen_uses_executable_dir(monkeypatch, tmp_path):
    """打包后按 exe 所在目录判定：resources/weaknet 下才算深色宿主布局。"""
    monkeypatch.delenv("WEAKNET_THEME", raising=False)
    exe = tmp_path / "resources" / "weaknet" / "WeakNet.exe"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setattr(sys, "argv", ["WeakNet.exe"])
    assert T._detect_dark() is True


def test_detect_dark_blank_argv0_uses_module_path(monkeypatch):
    """sys.argv[0] 为空时退回模块自身路径，不能 IndexError。"""
    monkeypatch.delenv("WEAKNET_THEME", raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "argv", [""])
    assert T._detect_dark() is False


class _FakeStyle:
    def __init__(self):
        self.themes = []
        self.configured = []
        self.mapped = []

    def theme_use(self, name):
        self.themes.append(name)
        raise T.tk.TclError("no such theme")

    def configure(self, name, **kw):
        self.configured.append(name)

    def map(self, name, **kw):
        self.mapped.append(name)


def test_apply_theme_survives_tcl_errors_and_configures_widgets(monkeypatch):
    """option_add / theme_use 抛 TclError 时跳过该项，其余深色默认值仍要生效。"""
    monkeypatch.setattr(T, "DARK", True)

    class _Root:
        def __init__(self):
            self.added = []
            self.failed = False

        def option_add(self, key, val):
            if not self.failed:
                self.failed = True
                raise T.tk.TclError("bad option")
            self.added.append(key)

    root = _Root()
    style = _FakeStyle()
    monkeypatch.setattr(T.ttk, "Style", lambda _root: style)
    T._apply_theme(root)
    assert "*Button.activeBackground" not in root.added
    assert "*Entry.background" in root.added
    assert len(root.added) >= 30
    assert style.themes == ["clam"]
    assert "TCombobox" in style.configured
    assert "Vertical.TScrollbar" in style.configured
    assert "TCombobox" in style.mapped


def test_darken_titlebar_uses_parent_hwnd_and_stops_on_success(monkeypatch):
    """有父窗口时要用父窗口句柄；DwmSetWindowAttribute 返回 0 即停，不再试旧属性。"""
    import ctypes

    monkeypatch.setattr(T, "DARK", True)
    calls = []

    class _User32:
        @staticmethod
        def GetParent(hwnd):
            return 4242

    class _Dwm:
        @staticmethod
        def DwmSetWindowAttribute(hwnd, attr, flag_ref, size):
            calls.append((hwnd, attr))
            return 0

    fake = types.SimpleNamespace(user32=_User32(), dwmapi=_Dwm())
    monkeypatch.setattr(ctypes, "windll", fake, raising=False)
    win = types.SimpleNamespace(winfo_id=lambda: 7)
    T._darken_titlebar(win)
    assert calls == [(4242, 20)]


def test_darken_titlebar_swallows_win32_errors(monkeypatch):
    """标题栏变深只是锦上添花：winfo_id 抛异常时静默跳过，不能挡住启动。"""
    monkeypatch.setattr(T, "DARK", True)

    def boom():
        raise RuntimeError("not a window")

    win = types.SimpleNamespace(winfo_id=boom)
    assert T._darken_titlebar(win) is None


def test_darken_titlebar_tries_older_attribute_when_first_fails(monkeypatch):
    """新属性（20）失败要回退试旧属性（19）；两次都失败也不能抛。"""
    import ctypes

    monkeypatch.setattr(T, "DARK", True)
    calls = []

    class _Dwm:
        @staticmethod
        def DwmSetWindowAttribute(hwnd, attr, flag_ref, size):
            calls.append(attr)
            return 1

    class _User32:
        @staticmethod
        def GetParent(hwnd):
            return 0

    fake = types.SimpleNamespace(user32=_User32(), dwmapi=_Dwm())
    monkeypatch.setattr(ctypes, "windll", fake, raising=False)
    win = types.SimpleNamespace(winfo_id=lambda: 7)
    T._darken_titlebar(win)
    assert calls == [20, 19]


def test_load_settings_ignores_non_dict_json(monkeypatch, tmp_path):
    """设置文件里是 JSON 数组时当无效处理，返回空 dict 而不是让调用方拿到 list。"""
    f = tmp_path / "weaknet_settings.json"
    f.write_text("[1, 2, 3]", encoding="utf-8")
    monkeypatch.setattr(ID, "_settings_file", lambda: f)
    assert ID.load_settings() == {}


def test_wifi_manual_help_points_to_visible_usb_button_when_lan_off():
    """局域网没开时，提示必须指向卡片上看得见的按钮，不能只说「开启局域网访问」。"""
    s = wifi_manual_help("192.168.1.7", 8888, False)
    assert "电脑局域网访问：未开启" in s, s
    assert "192.168.1.7:8888" in s, s
    assert "点本卡片右上角「Wi-Fi 手动代理」按钮" in s, s
    assert "代理改回「无」" in s, s


def test_wifi_manual_help_drops_lan_step_when_already_on():
    """已开启局域网访问时别再让用户去点开关，直接给填代理的步骤。"""
    s = wifi_manual_help("192.168.1.7", 8888, True)
    assert "电脑局域网访问：已开启" in s, s
    assert "点本卡片右上角「Wi-Fi 手动代理」按钮" not in s, s
    assert "主机名填上面的 IP，端口填 8888" in s, s
