# -*- coding: utf-8 -*-
"""GitHub 新版本提示：版本比较、网络异常静默、红色标签状态、GUI 接线。

起一个本机 HTTP 假服务器当 GitHub API，测的是真实的 urllib 路径（含
ProxyHandler 直连兜底），不 mock 掉网络层；断网用例则指向一个没人监听的端口。
"""
import json
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import update_check as UC
import weaknet as W

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parent.parent
# 版本提示的界面在 gui/header.py（原在 weaknet_gui.py），接线与 URL 仍在主文件。
# 文本断言跨两者一起看，方法搬家不等于逻辑被删。
GUI = "\n".join((ROOT / f).read_text(encoding="utf-8") for f in (
    "weaknet_gui.py", "gui/header.py"))


# ---------------------------------------------------------------- 版本比较

@pytest.mark.parametrize("raw, want", [
    ("v1.1.13", (1, 1, 13)), ("1.1.13", (1, 1, 13)),
    ("V2.0", (2, 0)), ("v1.2.3-rc1", (1, 2, 3)),
    ("", ()), ("garbage", ()), (None, ()),
])
def test_parse_version(raw, want):
    assert UC.parse_version(raw) == want


@pytest.mark.parametrize("latest, current, want", [
    ("v1.1.14", "1.1.13", True),
    ("v2.0", "1.9.9", True),
    ("v1.1.13", "1.1.13", False),
    ("v1.1.12", "1.1.13", False),
    ("v1.2", "1.2.0", False),          # 缺位按 0 补齐，不能误报
    ("nonsense", "1.1.13", False),
    ("v1.1.13", "nonsense", False),
])
def test_is_newer(latest, current, want):
    assert UC.is_newer(latest, current) is want


# ---------------------------------------------------------------- 跳转链接白名单

@pytest.mark.parametrize("url, allowed", [
    ("https://user@github.com/a", False),
    ("https://user:pass@github.com/", False),
    ("https://github.com.evil.com/", False),
    ("http://github.com/", False),
    ("https://github.com:8443/", False),
    ("https://github.com:0/a", False),
    ("https://github.com/", False),
    ("https://github.com/a", False),
    # 只认本仓库路径：别人的仓库同域名同样拒绝（顶栏点下去会跳到别人页面）
    ("https://github.com/other/repo/releases/tag/v1.1.28", False),
    ("https://github.com/45944831/weaknet/../../evil/releases", False),
    ("https://github.com/45944831/weaknet\\evil", False),
    ("https://github.com/45944831/weaknet/releases/tag/v1.1.28", True),
    ("https://www.github.com/45944831/weaknet/releases/latest", True),
])
def test_safe_page_url_matches_android_whitelist(url, allowed):
    """Python 侧必须与 Android SafePageUrl 同口径：官方域名 + 本仓库路径。"""
    assert (UC.safe_page_url(url) == url) is allowed
    if not allowed:
        assert UC.safe_page_url(url) == UC.PAGE_LATEST


# ---------------------------------------------------------------- 假 GitHub API

class _Handler(BaseHTTPRequestHandler):
    payload = {}
    status = 200

    def do_GET(self):
        body = json.dumps(self.payload).encode()
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def fake_api():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    t.join(2)


def _url(srv):
    return "http://127.0.0.1:%d/repos/x/y/releases/latest" % srv.server_address[1]


def test_check_reports_new_version_and_page(fake_api):
    _Handler.payload = {"tag_name": "v9.9.9", "name": "WeakNet v9.9.9",
                        "html_url": "https://github.com/45944831/weaknet/releases/tag/v9.9.9"}
    r = UC.check(W.VERSION, timeout=3, url=_url(fake_api))
    assert r["has_new"] is True
    assert r["latest"] == "v9.9.9"
    assert r["page"].endswith("/releases/tag/v9.9.9")


def test_check_same_version_is_not_new(fake_api):
    _Handler.payload = {"tag_name": "v" + W.VERSION, "html_url": UC.PAGE_LATEST}
    r = UC.check(W.VERSION, timeout=3, url=_url(fake_api))
    assert r["has_new"] is False


def test_check_ignores_draft_and_prerelease(fake_api):
    _Handler.payload = {"tag_name": "v99.0.0", "prerelease": True, "draft": False}
    assert UC.check(W.VERSION, timeout=3, url=_url(fake_api))["has_new"] is False
    _Handler.payload = {"tag_name": "v99.0.0", "draft": True}
    assert UC.check(W.VERSION, timeout=3, url=_url(fake_api))["has_new"] is False


def test_check_is_silent_on_network_error():
    # 端口 1 基本没人监听；任何异常都必须被吞掉，不能让 GUI 崩
    assert UC.check(W.VERSION, timeout=1, url="http://127.0.0.1:1/latest") is None


def test_check_is_silent_on_bad_payload(fake_api):
    _Handler.payload = {"message": "Bad credentials"}
    assert UC.check(W.VERSION, timeout=3, url=_url(fake_api)) is None


def test_env_override(monkeypatch):
    monkeypatch.setenv("WEAKNET_UPDATE_API", "http://127.0.0.1:12345/latest")
    assert UC.api_url() == "http://127.0.0.1:12345/latest"
    monkeypatch.delenv("WEAKNET_UPDATE_API")
    assert UC.api_url() == UC.API_LATEST


# ---------------------------------------------------------------- 标签状态

def test_label_state_red_when_new():
    text, fg, bold = UC.label_state("1.1.13",
                                    {"has_new": True, "latest": "v1.1.14"},
                                    "#6b7280", "#c0392b")
    assert "1.1.14" in text and "1.1.13" in text
    assert fg == "#c0392b" and bold is True


def test_label_state_muted_when_current_or_failed():
    for state in (None, {"has_new": False, "latest": "v1.1.13"}):
        text, fg, bold = UC.label_state("1.1.13", state, "#6b7280", "#c0392b")
        assert text == "v1.1.13" and fg == "#6b7280" and bold is False


def test_apply_update_state_really_changes_tk_label():
    """把结果真的落到 tkinter 控件上，确认红色不是只停在返回值里。"""
    tk = pytest.importorskip("tkinter")
    from weaknet_gui import App, ERR, MUTED
    try:
        root = tk.Tk()
    except tk.TclError as e:
        # 无显示/无桌面会话（CI、服务账户）或上一次 Tk 实例未完全释放时，
        # 创建窗口本身就会抛 TclError。这属于环境限制，不是产品缺陷：
        # 真正要验的是「结果有没有落到控件上」，没有控件就跳过。
        pytest.skip("当前环境无法创建 Tk 窗口：%r" % (e,))
    root.geometry("+3000+3000")
    try:
        lab = tk.Label(root, text="v1.1.13", fg=MUTED)
        app = object.__new__(App)          # 不跑完整 __init__（需要引擎与端口）
        app.lab_version = lab
        app._update_state = {"has_new": True, "latest": "v1.1.14", "page": UC.PAGE_LATEST}
        app._apply_update_state()
        assert str(lab.cget("fg")) == str(ERR)
        assert "1.1.14" in str(lab.cget("text"))
        app._update_state = {"has_new": False, "latest": "v1.1.14"}
        app._apply_update_state()
        assert str(lab.cget("fg")) == str(MUTED)
    finally:
        root.destroy()


# ---------------------------------------------------------------- GUI 接线

def test_gui_wires_version_label_and_click():
    assert "import update_check as UC" in GUI
    assert "self.lab_version = tk.Label(head" in GUI
    assert 'self.lab_version.bind("<Button-1>"' in GUI
    assert "webbrowser.open(url)" in GUI
    assert "UC.PAGE_LATEST" in GUI
    assert "self._update_pump()" in GUI        # 结果必须回主线程
    assert "root.after(1500, self._queue_update_check)" in GUI
    # 只在启动时查一次：没有 30 分钟定时复查，点标签也不再联网
    assert "_update_period" not in GUI and "_update_next" not in GUI
    assert "_queue_update_check(force=True)" not in GUI


def test_startup_checks_only_once(monkeypatch):
    """重复触发启动定时器、主线程泵、点击标签，都不得发起第二次网络检查。"""
    pytest.importorskip("tkinter")
    import weaknet_gui as G

    calls = []

    class FakeThread:
        def __init__(self, target=None, daemon=False):
            self.target = target

        def start(self):
            calls.append("thread")
            self.target()

    monkeypatch.setattr(G.threading, "Thread", FakeThread)
    monkeypatch.setattr(G.UC, "check",
                        lambda *a, **kw: (calls.append("check"), {"has_new": False})[1])
    monkeypatch.setattr(G.webbrowser, "open", lambda u: True)

    app = object.__new__(G.App)            # 绕开完整 __init__（要起引擎和端口）
    app._closing = False
    app._update_done = False
    app.update_q = queue.Queue()
    app._update_state = None

    app._queue_update_check()
    app._queue_update_check()              # 定时器被误触两次也只查一次
    app._update_pump()                     # 主线程泵不再安排复查
    app._on_version_click()                # 点标签不再联网
    for _ in range(5):
        app._update_pump()

    assert calls.count("check") == 1
    assert app._update_state == {"has_new": False}
