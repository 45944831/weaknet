# -*- coding: utf-8 -*-
"""解析与加载的边界：说明文案拆分、组合段归一化、存档加载、进程列表。

这几个都是**外部输入进来的地方**：说明文案来自 spec.json、组合段来自对端推送、
存档来自磁盘、进程列表来自系统表。它们的共同点是「坏数据不能让功能整体失效」——
一条坏记录不该让整个组合列表消失，一个畸形段不该让整支组合入库。
"""

import pytest

pytestmark = pytest.mark.unit
import json

import weaknet as W
import wn_base as B


# ---------------------------------------------------------------- 说明文案拆分

def test_split_note_empty():
    assert W.split_param_note("") == ("", [])
    assert W.split_param_note(None) == ("", [])
    assert W.split_param_note("   \n  ") == ("", [])


def test_split_note_two_paragraphs():
    """两段：第一段是「作用」，第二段按句切成「提醒」。"""
    note = "这项控制下行带宽。\n单位是 kbps。两项可以叠加。"
    head, tips = W.split_param_note(note)
    assert head == "这项控制下行带宽。", head
    assert len(tips) == 2, tips


def test_split_note_single_paragraph_falls_back_to_sentences():
    """只有一段（老存档 / 自定义文案）：首句当作用，其余当提醒。"""
    head, tips = W.split_param_note("第一句。第二句。第三句。")
    assert head == "第一句。"
    assert tips == ["第二句。", "第三句。"], tips


def test_split_note_single_sentence():
    """一句话都没有句号：整段当作用，没有提醒。"""
    head, tips = W.split_param_note("就是一段没有标点的话")
    assert head == "就是一段没有标点的话"
    assert tips == []


# ---------------------------------------------------------------- 组合段归一化

def test_norm_steps_drops_non_dict():
    """段不是 dict（对端推来的是字符串）：跳过，不让整支组合失败。"""
    out = W.norm_combo_steps(["垃圾", 1, None])
    assert out == []


def test_norm_steps_rejects_nested_combo():
    """嵌套组合一律不要：播放器不展开也不报错，只会把这一段静默跳过。"""
    rejected = []
    out = W.norm_combo_steps(
        [{"key": W.COMBO_KEY_PREFIX + "abc", "minutes": 1},
         {"key": "direct", "minutes": 1}], rejected)
    assert len(out) == 1
    assert rejected[0]["reason"] == "combo"
    assert rejected[0]["index"] == 1, "序号要从 1 起，用户数段是从 1 数的"


def test_norm_steps_drops_empty_key():
    out = W.norm_combo_steps([{"key": "   ", "minutes": 1},
                              {"minutes": 1}])
    assert out == []


def test_norm_steps_drops_zero_duration():
    """分秒都填 0：没法定时，等于没排。"""
    assert W.norm_combo_steps([{"key": "direct"}]) == []
    assert W.norm_combo_steps([{"key": "direct", "minutes": 0,
                                "seconds": 0}]) == []


def test_norm_steps_bad_numbers_become_zero():
    """minutes/seconds 是垃圾值：按 0 处理（不是抛异常，也不是当成合法）。"""
    assert W.norm_combo_steps([{"key": "direct", "minutes": "abc"}]) == []


def test_norm_steps_clamps_to_limits():
    """超过上限的时长要夹到上限，不是原样存进去。"""
    out = W.norm_combo_steps([{"key": "direct",
                               "minutes": W.STEP_MAX_MINUTES + 100}])
    assert out[0]["minutes"] == 600      # STEP_MAX_MINUTES


def test_norm_steps_truncates_to_max_steps():
    """段数超上限：裁到上限，不是拒收整支。"""
    steps = [{"key": "direct", "minutes": 1}
             for _ in range(W.MAX_COMBO_STEPS + 3)]
    assert len(W.norm_combo_steps(steps)) == 5      # MAX_COMBO_STEPS


def test_norm_steps_normalizes_shape():
    """输出的每段只有 key/minutes/seconds 三个字段。"""
    out = W.norm_combo_steps([{"key": "direct", "minutes": 2, "seconds": 30,
                               "乱七八糟": 1}])
    assert out == [{"key": "direct", "minutes": 2, "seconds": 30}], out


# ---------------------------------------------------------------- 组合存档加载

def test_load_combos_skips_corrupt_store(tmp_store):
    """存档是坏 JSON：整份跳过，不抛异常（否则界面打不开）。"""
    tmp_store.joinpath("weaknet_presets.json").write_text(
        "{这不是 JSON", encoding="utf-8")
    W.G.combos = None
    assert W.get_combos() == []


def test_load_combos_skips_nameless_and_empty(tmp_store):
    """无名组合与空壳组合都不显示，正常的那条要留下。"""
    store = {"combos": [
        {"name": "", "steps": [{"key": "direct", "minutes": 1}]},
        {"name": "空壳", "steps": []},
        {"name": "好的", "steps": [{"key": "direct", "minutes": 1}]},
    ]}
    tmp_store.joinpath("weaknet_presets.json").write_text(
        json.dumps(store), encoding="utf-8")
    W.G.combos = None
    names = [c["name"] for c in W.get_combos()]
    assert names == ["好的"], names


def test_load_combos_assigns_missing_ids(tmp_store):
    """存档里缺 id：自动分配，且不重复（播放器按 id 定位当前段）。"""
    store = {"combos": [
        {"name": "甲", "steps": [{"key": "direct", "minutes": 1}]},
        {"name": "乙", "steps": [{"key": "direct", "minutes": 1}]},
    ]}
    tmp_store.joinpath("weaknet_presets.json").write_text(
        json.dumps(store), encoding="utf-8")
    W.G.combos = None
    ids = [c["id"] for c in W.get_combos()]
    assert all(ids), ids
    assert len(set(ids)) == len(ids), ids


def test_load_combos_dedups_names(tmp_store):
    """同名组合：加载时自动改名，避免界面上两条一模一样的条目。"""
    store = {"combos": [
        {"name": "同名", "steps": [{"key": "direct", "minutes": 1}]},
        {"name": "同名", "steps": [{"key": "direct", "minutes": 2}]},
    ]}
    tmp_store.joinpath("weaknet_presets.json").write_text(
        json.dumps(store), encoding="utf-8")
    W.G.combos = None
    names = [c["name"] for c in W.get_combos()]
    assert len(set(names)) == 2, names


# ---------------------------------------------------------------- 进程列表

def test_list_procs_empty_on_non_windows(monkeypatch):
    """非 Windows：只能「接管全部」，列表为空而不是报错。

    打的是 `wn_base.IS_WIN` 而不是 `W.IS_WIN`：`list_procs` 定义在 `wn_proc`，
    它读的是 `wn_base.__dict__` 里的名字（`LOAD_GLOBAL` 查函数定义所在模块），
    打门面改不到它 —— 这是拆分后必须跟着搬的打桩点。门面那份也一并打，
    免得 `weaknet.py` 里同名的分支仍按 Windows 走。
    """
    monkeypatch.setattr(B, "IS_WIN", False)
    monkeypatch.setattr(W, "IS_WIN", False)
    assert W.list_procs() == []


def test_list_procs_swallows_errors(monkeypatch):
    """系统表读不到（权限 / API 变化）：返回空列表，界面照常能开。

    同上，`_tcp_rows` 的定义与调用点都在 `wn_base` / `wn_proc`。
    """
    def boom():
        raise OSError("GetExtendedTcpTable 失败")
    monkeypatch.setattr(B, "_tcp_rows", boom)
    assert W.list_procs() == []


def test_list_procs_includes_common_apps():
    """常见浏览器/应用始终在列表里：用户不必等它们先发起连接。"""
    if not W.IS_WIN:
        import pytest
        pytest.skip("仅 Windows")
    names = W.list_procs()
    assert "chrome.exe" in names
    assert names == sorted(names), "列表要排序，否则每次刷新顺序都在变"


# ---------------------------------------------------------------- 脏存档兜底
# 手改 / 旧版本 / 半截写入的存档都可能带着非数字字段。这些函数在引擎热路径上，
# 抛一次就是「点开启没反应」，所以一律降级成 0 而不是崩。

def test_step_seconds_treats_garbage_as_zero():
    assert W.step_seconds({"minutes": "abc", "seconds": 30}) == 30
    assert W.step_seconds({"minutes": 1, "seconds": "x"}) == 60
    assert W.step_seconds({}) == 0


def test_loss_rate_ignores_garbage():
    # 方向项坏了：退回总丢包率，而不是把整条连接判成 0 丢包
    assert W.loss_rate({"loss_up_pct": "abc", "loss_pct": 5}, "up") == 5
    # 总丢包率坏了：按 0 处理（宁可少丢，不能抛）
    assert W.loss_rate({"loss_up_pct": 0, "loss_pct": "abc"}, "up") == 0


def test_share_steps_skips_nameless_and_unresolvable():
    out = W.share_steps({"steps": [{"minutes": 1},
                                   {"key": "u:dead", "minutes": 1}]})
    assert [s["key"] for s in out] == ["u:dead"], out
    assert out[0]["scene"] == "u:dead", "解析不出场景名时要退回 key，不能空着"
    assert out[0]["profile"] is None, "自定义段解析不到就必须显式给 None"
