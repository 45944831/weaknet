# -*- coding: utf-8 -*-
"""配置模板 schema=1 的 Hypothesis 属性测试。

手写用例只能枚举想得到的输入；这里断言「任意输入下必成立的性质」：
  1. 畸形 bundle 校验只抛 ConfigError（不能漏出 KeyError/TypeError/AttributeError）；
  2. clean_profile 只保留白名单参数、剥掉 name、且幂等；
  3. 合法生成的模板能通过 validate 并生成等长计划，profile 永不含 name；
  4. 跨机导入（apply_plan）后组合步骤里所有 u: 引用都指向本机新分配的 id；
  5. 悬空引用在写入任何一项之前整体拒绝（零 post）。
"""
import copy
import string

import pytest
from hypothesis import given, settings, strategies as st

import wn_config_tpl as T
import wn_conf as CF

pytestmark = pytest.mark.unit

FAST = settings(max_examples=60, deadline=None)

# 合法参数值取自真实规格范围，避免把「随机值恰好越界」误当合法样本
VALID_PROFILES = st.fixed_dictionaries({}, optional={
    "latency_down_ms": st.integers(min_value=0, max_value=100),
    "down_kbps": st.integers(min_value=100, max_value=5000),
})

NAMES = st.text(alphabet=string.ascii_letters + "中文场景😀", min_size=1, max_size=12) \
    .filter(lambda s: s.strip() != "")

# 模板 id 用简单可见 ASCII，避免与 u: 前缀解析/空 id 边界混淆
IDS = st.text(alphabet=string.ascii_lowercase + string.digits, min_size=1, max_size=6)


def _json_scalar():
    return st.one_of(
        st.none(), st.booleans(),
        st.integers(min_value=-10 ** 6, max_value=10 ** 6),
        st.floats(allow_nan=True, allow_infinity=True, width=32),
        st.text(max_size=12),
    )


def _json_value(depth=0):
    if depth >= 2:
        return _json_scalar()
    return st.one_of(
        _json_scalar(),
        st.lists(_json_value(depth + 1), max_size=3),
        st.dictionaries(st.text(max_size=6), _json_value(depth + 1), max_size=3),
    )


def _bundle():
    return st.fixed_dictionaries({
        "schema": st.one_of(st.just(1), st.just(2), st.none(), st.text(max_size=3)),
        "spec_hash": st.one_of(st.just(CF.SPEC_HASH), st.text(max_size=10)),
        "presets": st.lists(_json_value(), max_size=3),
        "combos": st.lists(_json_value(), max_size=3),
    })


@FAST
@given(_bundle())
def test_validate_malformed_bundle_only_raises_config_error(bundle):
    b = copy.deepcopy(bundle)
    try:
        T.validate(b, False)
    except T.ConfigError:
        pass
    except Exception as e:  # noqa: BLE001 - 属性测试就是要抓漏出的原始异常
        pytest.fail("validate 漏出非 ConfigError：%s: %s" % (type(e).__name__, e))


@FAST
@given(st.dictionaries(st.text(max_size=8), _json_value(), max_size=8))
def test_clean_profile_whitelist_strips_name_and_idempotent(prof):
    cleaned = T.clean_profile(prof)
    assert set(cleaned) <= set(T.PARAM_KEYS or ())
    assert "name" not in cleaned
    assert T.clean_profile(cleaned) == cleaned


@FAST
@given(
    n_presets=st.integers(min_value=0, max_value=3),
    seed=st.integers(min_value=0, max_value=10 ** 6),
)
def test_valid_generated_bundle_plans_without_name(n_presets, seed):
    # 用 seed 派生确定性的 id / 名称，保证策略可控且可复现
    presets = []
    for i in range(n_presets):
        presets.append({
            "id": "p%d_%d" % (seed % 97, i),
            "name": "场景%d-%d" % (seed % 13, i),
            "profile": {"latency_down_ms": (seed + i) % 50, "name": "旧机脏字段"},
        })
    combos = []
    if presets:
        steps = [{"key": "u:" + presets[0]["id"], "minutes": 0, "seconds": 10}]
        steps.append({"key": "4g", "minutes": 1, "seconds": 0})
        combos.append({"id": "c%d" % (seed % 31), "name": "组合%d" % (seed % 7),
                       "loop": bool(seed % 2), "steps": steps})
    bundle = {
        "schema": 1, "spec_hash": CF.SPEC_HASH,
        "presets": presets, "combos": combos,
    }
    assert T.validate(bundle, False) is True
    # 幂等：validate 已原地剥掉 name，再校验一次仍通过
    assert T.validate(bundle, False) is True
    plan = T.import_plan(bundle)
    assert len(plan) == len(presets) + len(combos)
    for act in plan:
        if "/api/upreset" in act:
            body = act["/api/upreset"]
            assert "name" not in body["profile"]
        if "/api/combo" in act:
            body = act["/api/combo"]
            for s in body["steps"]:
                assert isinstance(s["key"], str) and s["key"]


@FAST
@given(seed=st.integers(min_value=0, max_value=10 ** 6))
def test_apply_plan_rewrites_all_u_refs_to_new_ids(seed):
    presets = [
        {"id": "old_a_%d" % (seed % 53), "name": "A", "profile": {"latency_down_ms": 10}},
        {"id": "old_b_%d" % (seed % 59), "name": "B", "profile": {"latency_down_ms": 20}},
    ]
    combos = [{
        "id": "old_c_%d" % (seed % 61), "name": "含引用组合", "loop": False,
        "steps": [{"key": "u:" + presets[0]["id"], "minutes": 1, "seconds": 0},
                  {"key": "4g", "minutes": 0, "seconds": 15},
                  {"key": "u:" + presets[1]["id"], "minutes": 0, "seconds": 5}],
    }]
    bundle = {"schema": 1, "spec_hash": CF.SPEC_HASH,
              "presets": presets, "combos": combos}
    T.validate(bundle, False)
    plan = T.import_plan(bundle)
    posted = []
    issued = []

    def fake_post(path, body):
        posted.append((path, copy.deepcopy(body)))
        if path == "/api/upreset":
            nid = "new_%d_%d" % (len(issued), seed % 17)
            issued.append(nid)
            return {"ok": True, "id": nid}
        return {"ok": True, "id": "combo_new"}

    assert T.apply_plan(plan, "http://127.0.0.1:1", poster=fake_post) == 3
    combo_posts = [b for p, b in posted if p == "/api/combo"]
    assert len(combo_posts) == 1
    keys = [s["key"] for s in combo_posts[0]["steps"]]
    u_keys = [k for k in keys if k.startswith("u:")]
    assert sorted(u_keys) == sorted("u:" + nid for nid in issued)
    assert "4g" in keys
    # 导入模板副本：不得把模板原 id 当作本机 id 直接下发
    preset_posts = [b for p, b in posted if p == "/api/upreset"]
    assert all("id" not in b for b in preset_posts)


@FAST
@given(seed=st.integers(min_value=0, max_value=10 ** 6))
def test_apply_plan_dangling_ref_rejected_before_any_write(seed):
    presets = [{"id": "p%d" % (seed % 11), "name": "P",
                "profile": {"latency_down_ms": 10}}]
    combos = [{"id": "c", "name": "悬空组合", "loop": False,
               "steps": [{"key": "u:missing_%d" % (seed % 7), "minutes": 1, "seconds": 0}]}]
    bundle = {"schema": 1, "spec_hash": CF.SPEC_HASH,
              "presets": presets, "combos": combos}
    # validate 阶段就拒绝
    with pytest.raises(T.ConfigError):
        T.validate(copy.deepcopy(bundle), False)
    # 即使绕过 validate 直接拿 import_plan 的计划，apply_plan 也必须在任何 post 前拒绝
    plan = T.import_plan(bundle)
    posted = []

    def fake_post(path, body):
        posted.append(path)
        return {"ok": True, "id": "x"}

    with pytest.raises(T.ConfigError):
        T.apply_plan(plan, "http://127.0.0.1:1", poster=fake_post)
    assert posted == []
