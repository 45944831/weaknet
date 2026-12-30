# -*- coding: utf-8 -*-
"""故障注入：磁盘满、路径不可写、端口被占、持久化失败。

这些不是「异常输入」，而是**环境坏了**。它们最容易被忽略，因为本机开发
永远遇不到；一旦遇到，正确行为是「降级 + 留一条可检索的日志」，而不是
崩掉或者静默丢数据。

本项目已有的约定：
  * `save_settings` / `_dump_store` 失败返回 False，由调用方决定怎么提示；
  * `load_user_presets` 读失败返回 []，但要 log 一行（静默会让「场景全没了」
    变成一个查不出来的现象）；
  * `log()` 自身绝不能再抛（否则日志系统坏了会把业务也带崩）；
  * 端口被占时自动顺延，顺延不到就保留原端口让上层报错，不能死循环。
"""
import errno
import socket
import time

import pytest

import weaknet as W
import wn_identity as I
import wn_ports as WP

import wn_preset as P
import wn_base as WB  # 日志层已下沉：log() 读 wn_base 的 _LOG_SINK

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------- 端口顺延


def _occupy(port=0):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", port))
    s.listen(1)
    return s, s.getsockname()[1]


def test_can_bind_false_when_port_is_taken():
    s, port = _occupy()
    try:
        assert W.can_bind(port, "127.0.0.1") is False
    finally:
        s.close()
    # 释放之后必须能重新 bind（否则顺延逻辑会把可用端口也跳过）
    assert W.can_bind(port, "127.0.0.1") is True


def test_find_free_port_skips_occupied_ones():
    s1, p1 = _occupy()
    s2, p2 = _occupy()
    try:
        # 从较小的端口开始，保证两个占用的都在搜索区间内
        start = min(p1, p2)
        got = W.find_free_port(start, "127.0.0.1", limit=500)
        assert got not in (p1, p2), (start, p1, p2, got)
        assert W.can_bind(got, "127.0.0.1") is True
    finally:
        s1.close()
        s2.close()


def test_find_free_port_gives_up_without_infinite_loop(monkeypatch):
    """200 个候选全被占时必须返回原端口，不能死循环。

    打桩目标必须是 `wn_ports.can_bind`：find_free_port 定义在 wn_netutil，
    经 `WP.can_bind` 调用；只改门面 `W.can_bind` 不会生效，一旦本机 50000
    真被占就会返回 50001 而假红（2026-12-29 远端定时 CI 实测）。
    """
    monkeypatch.setattr(WP, "can_bind", lambda *a, **k: False)
    t0 = time.monotonic()
    got = W.find_free_port(50000, "127.0.0.1", limit=50)
    assert got == 50000
    assert time.monotonic() - t0 < 2


def test_find_free_port_never_returns_excluded_port():
    """顺延不能落到「本次启动已经要用的那个端口」上。

    控制口 8899 被别的软件占着、顺延到 8900，而代理恰好被配置成 8900：
    两个服务绑同一个端口，后绑的那个 EADDRINUSE 直接崩 —— 用户看到的是
    「双击没反应」，日志里却只写着「已自动改用 8900」。
    """
    s, busy = _occupy()
    try:
        got = W.find_free_port(busy, "127.0.0.1", limit=50, exclude=(busy + 1,))
        assert got not in (busy, busy + 1), got
        assert W.can_bind(got, "127.0.0.1") is True
    finally:
        s.close()


def test_find_free_port_keeps_off_excluded_even_when_all_busy(monkeypatch):
    """一个都绑不上时也不能返回被排除的端口，否则等于自己跟自己抢。"""
    monkeypatch.setattr(WP, "can_bind", lambda *a, **k: False)
    got = W.find_free_port(50000, "127.0.0.1", limit=3, exclude=(50000,))
    assert got == 50001


def test_can_bind_patch_on_wn_ports_reaches_facade_and_find_free_port(monkeypatch):
    """wn_ports.can_bind 是门面与顺延逻辑的同一注入点：桩打在这里两边都生效。"""
    monkeypatch.setattr(WP, "can_bind", lambda port, host="127.0.0.1": False)
    assert W.can_bind(51234, "127.0.0.1") is False
    assert W.find_free_port(51234, "127.0.0.1", limit=5) == 51234
    monkeypatch.setattr(WP, "can_bind", lambda port, host="127.0.0.1": True)
    assert W.can_bind(51234, "127.0.0.1") is True
    assert W.find_free_port(51234, "127.0.0.1", limit=5) == 51234


def test_can_bind_monkeypatch_never_targets_facade():
    """源码守卫：本文件禁止再用 monkeypatch.setattr(W, "can_bind", ...) 打门面。"""
    import ast
    from pathlib import Path

    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    bad = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or getattr(node.func, "attr", "") != "setattr":
            continue
        if len(node.args) < 2:
            continue
        key = node.args[1]
        if isinstance(key, ast.Constant) and key.value == "can_bind":
            tgt = node.args[0]
            if isinstance(tgt, ast.Name) and tgt.id == "W":
                bad.append(node.lineno)
    assert bad == []


# ---------------------------------------------------------------- 持久化失败


def test_save_settings_returns_false_when_path_is_directory(tmp_path, monkeypatch):
    d = tmp_path / "weaknet_settings.json"
    d.mkdir()                       # 同名目录：写入必然失败
    monkeypatch.setattr(I, "_settings_file", lambda: d)
    assert W.save_settings({"name": "x"}) is False


def test_save_settings_returns_false_on_unserializable_value(tmp_path, monkeypatch):
    """set 不是 JSON 可序列化类型：返回 False，不能把异常抛给调用方。"""
    f = tmp_path / "weaknet_settings.json"
    monkeypatch.setattr(I, "_settings_file", lambda: f)
    assert W.save_settings({"bad": {1, 2, 3}}) is False
    assert not f.exists()


def test_dump_store_returns_false_when_no_candidate_writable(tmp_path, monkeypatch):
    d = tmp_path / "weaknet_presets.json"
    d.mkdir()
    monkeypatch.setattr(P, "_preset_files", lambda: [d])
    assert W._dump_store(items=[], combos=[]) is False


def test_dump_store_survives_disk_full(tmp_path, monkeypatch):
    """磁盘满（ENOSPC）：返回 False，不抛；不能留下半截文件让下次读崩。"""
    f = tmp_path / "weaknet_presets.json"
    monkeypatch.setattr(P, "_preset_files", lambda: [f])

    def boom(_data):
        raise OSError(errno.ENOSPC, "No space left on device")

    import wn_store
    monkeypatch.setattr(wn_store.os, "fsync", boom)
    assert W._dump_store(items=[], combos=[]) is False
    # 写失败时不应留下可被误读的残缺文件
    assert not f.exists() or f.stat().st_size == 0


def test_load_user_presets_returns_empty_when_path_is_directory(tmp_path, monkeypatch):
    d = tmp_path / "weaknet_presets.json"
    d.mkdir()
    monkeypatch.setattr(P, "_preset_files", lambda: [d])
    assert W.load_user_presets() == []


def test_load_user_presets_returns_empty_on_permission_error(tmp_path, monkeypatch):
    f = tmp_path / "weaknet_presets.json"
    f.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(P, "_preset_files", lambda: [f])

    real = type(f).read_text

    def deny(self, *a, **k):
        raise PermissionError(errno.EACCES, "denied")

    monkeypatch.setattr(type(f), "read_text", deny, raising=False)
    assert W.load_user_presets() == []
    monkeypatch.setattr(type(f), "read_text", real, raising=False)


def test_load_user_presets_falls_back_to_second_candidate(tmp_path, monkeypatch):
    """第一个候选坏了，必须继续尝试第二个 —— 不能因为一个坏路径就丢全部场景。"""
    bad = tmp_path / "bad.json"
    bad.mkdir()
    good = tmp_path / "good.json"
    good.write_text('{"items":[{"id":"p1","name":"好存档","profile":{}}]}',
                    encoding="utf-8")
    monkeypatch.setattr(P, "_preset_files", lambda: [bad, good])
    items = W.load_user_presets()
    assert len(items) == 1 and items[0]["name"] == "好存档"


# ---------------------------------------------------------------- 日志自身


def test_log_never_raises_when_sink_is_broken(monkeypatch):
    """日志系统坏掉时 log() 必须吞掉异常，否则会连带业务一起崩。"""
    class _Boom:
        def write(self, _msg):
            raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(WB, "_LOG_SINK", _Boom())
    W.log("这条日志写不下去，但不能抛")   # 不抛即通过


def test_log_never_raises_when_stdout_is_none(monkeypatch):
    """GUI（--windowed）模式下 sys.stdout 为 None，print 会抛 AttributeError。"""
    monkeypatch.setattr(W.sys, "stdout", None)
    monkeypatch.setattr(WB, "_LOG_SINK", None)
    W.log("windowed 模式")
