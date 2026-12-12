# -*- coding: utf-8 -*-
"""升级路径：老版本留下的组合 / 存档，升级后第一次启动还能用。

已有 `test_compat_archive.py` 逐项验过**场景档位**怎么补新字段；这一组补的是
它没覆盖的两块：

  1. **组合格式**：v1.1.21 之前没有 `seconds`、`loop` 也不一定写，有的条目
     连 `id` 都没有。这些组合不能因为「格式不全」就被整支丢掉 —— 用户升级后
     打开软件，最怕的就是「我排的东西不见了」。
  2. **首次启动端到端**：把真实历史格式的存档放进一个新进程的配置目录，
     起真的 `weaknet.py`，再从控制接口读回来。单测里调 `load_combos()` 绿，
     不等于用户双击 EXE 时读的是同一份文件（`_preset_files()` 的候选顺序、
     出厂默认注入、缓存初始化都在中间这一层）。

系统代理的老残留（`v1.1.20` 及更早、没有记账文件）由
`test_unit_sysproxy.py::test_legacy_residue_*` 逐项覆盖；这里不重复，更不会
在回归里真去改本机注册表。
"""
import json
import shutil
from pathlib import Path

import pytest

import weaknet as W

import wn_preset as P
from e2e_proc import Proc, fetch_via_proxy

pytestmark = pytest.mark.integration

FIXTURE = (Path(__file__).resolve().parent / "fixtures" / "profiles"
           / "v1_1_20_combos.json")
SMALL = b"weaknet-origin-small"


def _install_old_store(tmp_path, name="weaknet_presets.json"):
    """把历史格式复制到临时目录，避免测试污染仓库里的真实存档。"""
    dst = Path(tmp_path) / name
    shutil.copyfile(FIXTURE, dst)
    return dst


# ---------------------------------------------------------------- 组合格式

def test_old_combo_minutes_only_gets_seconds_field(tmp_path, monkeypatch):
    """只有 minutes 的老段：补 seconds=0，整支组合不能消失。"""
    store = _install_old_store(tmp_path)
    monkeypatch.setattr(P, "_preset_files", lambda: [store])
    W.G.combos = None

    combos = W.load_combos()
    by_name = {c["name"]: c for c in combos}
    assert "升级前组合" in by_name, combos
    c = by_name["升级前组合"]
    assert c["steps"] == [{"key": "4g", "minutes": 1, "seconds": 0}], c
    # 老格式没有 loop 字段：默认不循环，不能因为 None 就把播放状态搞乱
    assert c["loop"] is False
    assert c["id"] == "c_upgrade01"


def test_old_combo_without_id_gets_one_generated(tmp_path, monkeypatch):
    """没有 id 的组合会被补一个新的 —— 否则界面点它永远找不到对应项。"""
    store = _install_old_store(tmp_path)
    monkeypatch.setattr(P, "_preset_files", lambda: [store])
    W.G.combos = None

    combos = W.load_combos()
    c = next(x for x in combos if x["name"] == "没有 id 的老组合")
    assert c["id"], "缺 id 的组合被读进来却没补号，点了不会播放"
    assert c["steps"] == [{"key": "direct", "minutes": 0, "seconds": 5}]
    assert len({x["id"] for x in combos}) == len(combos), "补的 id 跟老 id 撞了"


def test_old_combo_survives_write_back_roundtrip(tmp_path, monkeypatch):
    """升级后随便改一次设置就写回：老组合必须原样留在文件里。"""
    store = _install_old_store(tmp_path)
    monkeypatch.setattr(P, "_preset_files", lambda: [store])
    W.G.combos = None
    W.G.user_presets = None

    before = W.load_combos()
    assert W._dump_store(items=W.load_user_presets(), combos=before) is True
    W.G.combos = None
    W.G.user_presets = None
    after = W.load_combos()
    assert [(c["name"], c["steps"], c["loop"]) for c in after] == [
        (c["name"], c["steps"], c["loop"]) for c in before]
    # 写回后仍是同一份可被老客户端读的 JSON 结构，不是另一个私有格式
    assert isinstance(json.loads(store.read_text(encoding="utf-8")), dict)


# ---------------------------------------------------------------- 首次启动

def test_first_launch_after_upgrade_reads_old_store(tmp_path, http_origin):
    """把旧存档放进配置目录后起真进程：场景与组合都在，代理还能转发。"""
    child_dir = tmp_path / "upgraded"
    child_dir.mkdir()
    _install_old_store(child_dir)

    p = Proc(child_dir)
    try:
        st = p.wait_ready()
        assert st["listen"]["port"] == p.proxy_port

        items = p.api.get("/api/upresets").body["items"]
        old = next((x for x in items if x["name"] == "升级前保存的场景"), None)
        assert old is not None, "升级后旧场景不见了：%r" % items
        # 六字段老档位补成新档位（字段数由 spec 决定，这里只查那几个新字段存在）
        prof = old["profile"]
        assert prof["latency_down_ms"] == 300
        # 用 spec 的参数表当真值，而不是手抄一份字段名：以后加参数时这条
        # 会自动跟着变，老档位缺任何一个字段都会红
        for spec in W.PARAM_SPECS:
            assert spec["key"] in prof, "老档位缺新字段 %s" % spec["key"]

        combos = p.api.get("/api/combos").body["items"]
        old_combo = next((x for x in combos if x["name"] == "升级前组合"), None)
        assert old_combo is not None, "升级后老组合不见了：%r" % combos
        assert old_combo["steps"] == [
            {"key": "4g", "minutes": 1, "seconds": 0}], old_combo

        # 读得到不等于用得上：经代理发一个请求，确认升级后的引擎是活的
        n, _elapsed = fetch_via_proxy(p.proxy_port, http_origin.port, "/small")
        assert n == len(SMALL)
    finally:
        p.stop()
