# -*- coding: utf-8 -*-
"""控制口 Python SDK：URL 拼接、请求体、布尔严格校验、错误可读。

真值：控制口路由在 wn_ctrl_api，SDK 只是薄封装——这里断言的是「发出的请求
对不对」（路径/方法/body/无鉴权头），不重复测引擎行为（由 API 契约层负责）。
用假 opener 拦截，不发真实网络请求。
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import wn_client as CL  # noqa: E402

pytestmark = pytest.mark.unit


class _Resp:
    def __init__(self, body):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False

    def read(self):
        return self._body


class _Opener:
    """假 urllib：记录每次请求，按路径返回预设响应。"""

    def __init__(self, responses=None):
        self.responses = responses or {}
        self.calls = []

    def urlopen(self, req, timeout=None):
        self.calls.append({"url": req.full_url, "method": req.get_method(),
                           "headers": dict(req.header_items()),
                           "body": req.data, "timeout": timeout})
        body = self.responses.get(req.full_url, b'{"ok":true}')
        return _Resp(body)


def test_default_is_loopback_no_auth(monkeypatch):
    c = CL.WeakNetClient()
    assert c.base == "http://127.0.0.1:8899"
    op = _Opener({"http://127.0.0.1:8899/api/status": b'{"limit_on":true}'})
    monkeypatch.setattr(CL.urllib.request, "urlopen", op.urlopen)
    assert c.status() == {"limit_on": True}
    call = op.calls[0]
    assert call["url"].endswith("/api/status") and call["method"] == "GET"
    assert not any(k.lower() in ("authorization", "x-token") for k in call["headers"])


def test_set_limit_strict_bool(monkeypatch):
    c = CL.WeakNetClient()
    op = _Opener()
    monkeypatch.setattr(CL.urllib.request, "urlopen", op.urlopen)
    c.set_limit(True)
    call = op.calls[0]
    assert call["method"] == "POST" and call["url"].endswith("/api/run")
    assert json.loads(call["body"].decode("utf-8")) == {"enable": True}
    with pytest.raises(ValueError):
        c.set_limit("false")   # 字符串不能被当成 False
    with pytest.raises(ValueError):
        c.set_limit(1)
    assert len(op.calls) == 1  # 非法输入没发请求


def test_set_profile_and_preset_send_expected_shapes(monkeypatch):
    c = CL.WeakNetClient()
    op = _Opener()
    monkeypatch.setattr(CL.urllib.request, "urlopen", op.urlopen)
    c.set_profile({"down_kbps": 500}, name="测试场景")
    body = json.loads(op.calls[0]["body"].decode())
    assert body == {"down_kbps": 500, "name": "测试场景"}
    c.select_preset("c:12")
    body = json.loads(op.calls[1]["body"].decode())
    assert body == {"key": "c:12"}  # 组合 key 原样字符串下发


def test_rules_and_tun_post_shapes(monkeypatch):
    c = CL.WeakNetClient()
    op = _Opener()
    monkeypatch.setattr(CL.urllib.request, "urlopen", op.urlopen)
    c.set_rules([{"match": "a.com", "profile": {"jitter_ms": 0}}])
    assert json.loads(op.calls[0]["body"].decode())["rules"][0]["match"] == "a.com"
    c.set_tun(False)
    assert json.loads(op.calls[1]["body"].decode()) == {"enable": False}
    with pytest.raises(ValueError):
        c.set_rules("not-a-list")
    with pytest.raises(ValueError):
        c.set_tun(0)


def test_http_error_becomes_control_error(monkeypatch):
    import urllib.error as E
    c = CL.WeakNetClient()
    def boom(req, timeout=None):
        raise E.HTTPError(req.full_url, 400, "bad", {}, None)
    monkeypatch.setattr(CL.urllib.request, "urlopen", boom)
    with pytest.raises(CL.ControlError) as e:
        c.status()
    assert e.value.status == 400 and "/api/status" in str(e.value)


def test_non_json_response_becomes_control_error(monkeypatch):
    c = CL.WeakNetClient()
    op = _Opener({"http://127.0.0.1:8899/api/status": b"<html>not json</html>"})
    monkeypatch.setattr(CL.urllib.request, "urlopen", op.urlopen)
    with pytest.raises(CL.ControlError):
        c.status()


def test_custom_host_port(monkeypatch):
    op = _Opener()
    monkeypatch.setattr(CL.urllib.request, "urlopen", op.urlopen)
    c = CL.WeakNetClient(host="127.0.0.1", port=9999)
    c.status()
    assert op.calls[0]["url"] == "http://127.0.0.1:9999/api/status"


def test_extended_api_methods_and_bool_guards(monkeypatch):
    """组合/自定义场景/范围/系统代理/共享/模板方法都走正确路径与请求体。"""
    c = CL.WeakNetClient()
    op = _Opener()
    monkeypatch.setattr(CL.urllib.request, "urlopen", op.urlopen)
    assert c.combos() == {"ok": True}
    assert c.upresets() == {"ok": True}
    assert c.scope() == {"ok": True}
    assert c.peers() == {"ok": True}
    assert c.inbox() == {"ok": True}
    assert c.share_status() == {"ok": True}
    assert c.play_combo("cid1") == {"ok": True}
    assert json.loads(op.calls[-1]["body"]) == {"key": "c:cid1"}
    assert c.save_combo("x", [{"key": "4g", "seconds": 10}],
                        trigger={"metric": "rtt_ms", "op": ">=", "threshold": 100, "action": "next"},
                        cid="cid1") == {"ok": True}
    sent = json.loads(op.calls[-1]["body"])
    assert sent["id"] == "cid1" and sent["trigger"]["metric"] == "rtt_ms"
    assert c.delete_combo("cid1") == {"ok": True}
    assert json.loads(op.calls[-1]["body"]) == {"id": "cid1"}
    assert c.save_user_preset("p", {"down_kbps": 100}, pid="p1") == {"ok": True}
    assert c.delete_user_preset("p1") == {"ok": True}
    assert c.set_scope("only", ["chrome.exe"]) == {"ok": True}
    assert json.loads(op.calls[-1]["body"]) == {"mode": "only", "list": ["chrome.exe"]}
    for bad in ("false", 1, None):
        with pytest.raises(ValueError):
            c.set_sysproxy(bad)
    assert c.set_sysproxy(True) == {"ok": True}
    assert c.push_share({"ip": "127.0.0.1", "pin": "1234"}, ["p1"], include_rules=True) == {"ok": True}
    assert json.loads(op.calls[-1]["body"])["include_rules"] is True


def test_limited_context_always_stops(monkeypatch):
    """异常路径也必定恢复直连，不留限速给后续用例。"""
    c = CL.WeakNetClient()
    calls = []
    monkeypatch.setattr(c, "set_profile", lambda p: calls.append(("profile", p)))
    monkeypatch.setattr(c, "set_limit", lambda v: calls.append(("limit", v)))
    monkeypatch.setattr(c, "stop", lambda: calls.append(("stop",)))
    with pytest.raises(RuntimeError):
        with c.limited({"down_kbps": 300}):
            raise RuntimeError("boom")
    assert calls == [("profile", {"down_kbps": 300}), ("limit", True), ("stop",)]


def test_config_template_methods_share_root_truth(monkeypatch):
    import wn_config_tpl as TPL
    bundle = {"schema": 1, "spec_hash": TPL.CF.SPEC_HASH, "version": "x",
              "presets": [], "combos": []}
    c = CL.WeakNetClient()
    monkeypatch.setattr(TPL, "export_config", lambda *_a, **_k: bundle)
    assert c.export_config_template() == bundle
    monkeypatch.setattr(TPL, "apply_plan", lambda plan, _url, **_k: len(plan))
    assert c.import_config_template(bundle) == 0
