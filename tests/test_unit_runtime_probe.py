# -*- coding: utf-8 -*-
"""诊断开关与端口探测：`_enable_slow_callback_probe` / `is_weaknet_running`。

两个都不在正常链路上，但各有一个「静默失效」的风险：

* 慢回调探针是排查「切场景不即时」的唯一直接证据。它如果没真正打开 debug，
  日志里什么都不会出现 —— 排查的人会以为是「没有慢回调」，而不是「探针没生效」。
* `is_weaknet_running` 决定「端口被占时是提示用户还是直接报错」。系统代理指向
  自己时，第一次请求会失败，必须靠直连再试一次；漏了这条，用户会看到
  「端口被占用」，实际是自己的代理在挡。
"""

import pytest

pytestmark = pytest.mark.unit
import asyncio
import urllib.request

import weaknet as W
from support import run_async


# ---------------------------------------------------------------- 慢回调探针

def test_slow_probe_is_off_without_env(monkeypatch):
    """默认关闭：没设 WN_SLOW_CB_MS 就不许打开 debug（会明显拖慢吞吐）。"""
    monkeypatch.delenv("WN_SLOW_CB_MS", raising=False)

    async def go():
        W._enable_slow_callback_probe()
        return asyncio.get_running_loop().get_debug()

    assert run_async(go()) is False


def test_slow_probe_sets_threshold_and_debug(monkeypatch):
    """设了阈值：同时打开 debug 并写入 slow_callback_duration。

    只写阈值不开 debug 的话，asyncio 根本不会打印慢回调 —— 探针形同虚设。
    """
    monkeypatch.setenv("WN_SLOW_CB_MS", "50")

    async def go():
        W._enable_slow_callback_probe()
        loop = asyncio.get_running_loop()
        return loop.get_debug(), loop.slow_callback_duration

    debug, duration = run_async(go())
    assert debug is True, "没开 debug，慢回调不会被打印"
    assert duration == 0.05, duration


def test_slow_probe_ignores_garbage_value(monkeypatch):
    """值不是数字：静默跳过，不抛异常（不能因为一个诊断开关起不来服务）。"""
    monkeypatch.setenv("WN_SLOW_CB_MS", "abc")

    async def go():
        W._enable_slow_callback_probe()
        return asyncio.get_running_loop().get_debug()

    assert run_async(go()) is False


def test_slow_probe_without_running_loop_is_noop(monkeypatch):
    """在同步上下文（没有运行中的循环）调用：直接返回。"""
    monkeypatch.setenv("WN_SLOW_CB_MS", "50")
    W._enable_slow_callback_probe()          # 不抛就是通过


# ---------------------------------------------------------------- 端口探测

class _Resp:
    def __init__(self, body=b'{"profile": {}}'):
        self.body = body

    def read(self, n=None):
        return self.body[:n] if n else self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Opener:
    def __init__(self, resp=None, exc=None):
        self.resp = resp
        self.exc = exc

    def open(self, url, timeout=None):
        if self.exc:
            raise self.exc
        return self.resp


def test_running_true_when_status_answers(monkeypatch):
    """直接请求就能拿到 /api/status：端口上是 WeakNet。"""
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: _Resp())
    assert W.is_weaknet_running(8888) is True


def test_running_detected_through_direct_opener(monkeypatch):
    """第一次请求失败（本机系统代理指向失效端口）：直连再试一次要能认出来。

    漏了这条，用户会看到「端口被占用」，实际是自己的代理在挡 —— 而他刚
    关掉 WeakNet 的接管，正处在「代理还指着旧端口」的状态里。
    """
    def fail(*a, **k):
        raise OSError("proxy 连不上")
    monkeypatch.setattr(urllib.request, "urlopen", fail)
    monkeypatch.setattr(urllib.request, "build_opener",
                        lambda *a: _Opener(_Resp()))
    assert W.is_weaknet_running(8888) is True


def test_running_false_when_body_is_not_weaknet(monkeypatch):
    """端口上有个 HTTP 服务，但响应里没有 profile / vpn_active：不是 WeakNet。"""
    def fail(*a, **k):
        raise OSError("proxy 连不上")
    monkeypatch.setattr(urllib.request, "urlopen", fail)
    monkeypatch.setattr(urllib.request, "build_opener",
                        lambda *a: _Opener(_Resp(b'{"hello": 1}')))
    assert W.is_weaknet_running(8888) is False


def test_running_false_when_nothing_listens(monkeypatch):
    """两次都连不上：端口空着，可以正常启动。"""
    def fail(*a, **k):
        raise OSError("连接被拒绝")
    monkeypatch.setattr(urllib.request, "urlopen", fail)
    monkeypatch.setattr(urllib.request, "build_opener",
                        lambda *a: _Opener(exc=OSError("连接被拒绝")))
    assert W.is_weaknet_running(1) is False
