# -*- coding: utf-8 -*-
"""配置模板门禁：spec_hash 校验、参数白名单、导入默认不落盘。"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import wn_config as CFG  # noqa: E402

pytestmark = pytest.mark.unit


def _bundle(**kw):
    b = {"schema": 1, "spec_hash": CFG.CF.SPEC_HASH, "version": "1.1.30",
         "presets": [{"id": "p1", "name": "测试场景",
                      "profile": {"down_kbps": 20000, "latency_down_ms": 100}}],
         "combos": [{"id": "c1", "name": "测试组合", "loop": False,
                     "steps": [{"key": "u:p1", "minutes": 0, "seconds": 5}]}]}
    b.update(kw)
    return b


def test_validate_rejects_bad_spec_unknown_param_and_empty_step():
    assert CFG.validate(_bundle()) is True
    with pytest.raises(CFG.ConfigError, match="规格哈希不匹配"):
        CFG.validate(_bundle(spec_hash="deadbeef"))
    with pytest.raises(CFG.ConfigError, match="未知参数"):
        CFG.validate(_bundle(presets=[{"name": "x", "profile": {"bad_key": 1}}]))
    with pytest.raises(CFG.ConfigError, match="空步骤"):
        CFG.validate(_bundle(combos=[{"name": "x", "steps": [{"key": ""}]}]))


def test_import_plan_order_and_apply_uses_poster():
    plan = CFG.import_plan(_bundle())
    assert list(plan[0]) == ["/api/upreset"] and list(plan[1]) == ["/api/combo"]
    seen = []

    def fake_post(path, body):
        seen.append((path, body))

    assert CFG.apply_plan(plan, "http://x", poster=fake_post) == 2
    assert seen[0][1]["name"] == "测试场景" and seen[1][1]["steps"][0]["seconds"] == 5


def test_trigger_survives_validate_and_import():
    """闭环规则必须跟着配置模板走，否则导出的组合在别的机器上变成「没规则」。"""
    trig = {"metric": "rtt_ms", "op": ">=", "threshold": 300,
            "action": "stop", "min_samples": 2}
    bundle = _bundle(combos=[{"id": "c1", "name": "闭环组合", "loop": False,
                              "steps": [{"key": "u:p1", "seconds": 5}],
                              "trigger": trig}])
    assert CFG.validate(bundle) is True
    action = CFG.import_plan(bundle)[1]["/api/combo"]
    assert action["trigger"]["metric"] == "rtt_ms"
    assert action["trigger"]["action"] == "stop"
    assert action["trigger"]["min_samples"] == 2

    bad = _bundle(combos=[{"name": "坏规则", "steps": [{"key": "wifi", "seconds": 5}],
                           "trigger": {"metric": "unknown", "op": ">=", "threshold": 1}}])
    with pytest.raises(CFG.ConfigError, match="闭环规则不合法"):
        CFG.validate(bad)


def test_export_keeps_valid_trigger_and_drops_invalid():
    good = {"metric": "loss_hits", "op": ">=", "threshold": 5, "action": "stop"}
    bad = {"metric": "rtt_ms", "op": "==", "threshold": 5, "action": "stop"}
    combos = [{"id": "c1", "name": "好规则", "steps": [{"key": "wifi", "seconds": 5}],
               "trigger": good},
              {"id": "c2", "name": "坏规则", "steps": [{"key": "wifi", "seconds": 5}],
               "trigger": bad}]
    bundle = CFG.export_config("http://x:8899", getter=lambda path: {
        "/api/params": {"spec_hash": CFG.CF.SPEC_HASH},
        "/api/upresets": [], "/api/combos": combos}[path])
    assert bundle["combos"][0]["trigger"]["threshold"] == 5
    assert "trigger" not in bundle["combos"][1]


def test_main_export_and_import_dry_run(tmp_path, capsys, monkeypatch):
    def fake_get(path):
        return {"/api/params": {"spec_hash": CFG.CF.SPEC_HASH},
                "/api/upresets": _bundle()["presets"],
                "/api/combos": _bundle()["combos"]}[path]

    monkeypatch.setattr(CFG, "_json", lambda url, payload=None, timeout=5: fake_get(url.split("8899")[-1]))
    out = str(tmp_path / "tpl.json")
    assert CFG.main(["export", "--url", "http://x:8899", "--out", out]) == 0
    assert json.loads(Path(out).read_text(encoding="utf-8"))["spec_hash"] == CFG.CF.SPEC_HASH
    Path(out).write_text(json.dumps(_bundle()), encoding="utf-8")
    assert CFG.main(["import", "--file", out]) == 0
    assert "校验通过" in capsys.readouterr().out
    bad = str(tmp_path / "bad.json")
    Path(bad).write_text('{"schema": 9}', encoding="utf-8")
    assert CFG.main(["import", "--file", bad]) == 2
    assert "配置错误" in capsys.readouterr().err


def test_validate_rejects_bad_values_and_durations():
    with pytest.raises(CFG.ConfigError, match="必须是数字"):
        CFG.validate(_bundle(presets=[{"name": "x", "profile": {"down_kbps": "fast"}}]))
    with pytest.raises(CFG.ConfigError, match="有限"):
        CFG.validate(_bundle(presets=[{"name": "x", "profile": {"down_kbps": float("nan")}}]))
    with pytest.raises(CFG.ConfigError, match="超出范围"):
        CFG.validate(_bundle(presets=[{"name": "x", "profile": {"down_kbps": 10 ** 9}}]))
    with pytest.raises(CFG.ConfigError, match="时长为空"):
        CFG.validate(_bundle(combos=[{"name": "x", "steps": [
            {"key": "wifi", "minutes": 0, "seconds": 0}]}]))
    with pytest.raises(CFG.ConfigError, match="非负数字"):
        CFG.validate(_bundle(combos=[{"name": "x", "steps": [
            {"key": "wifi", "seconds": -1}]}]))
    with pytest.raises(CFG.ConfigError, match="超出上限"):
        CFG.validate(_bundle(combos=[{"name": "x", "steps": [
            {"key": "wifi", "minutes": 99999}]}]))
    with pytest.raises(CFG.ConfigError, match="布尔值"):
        CFG.validate(_bundle(combos=[{"name": "x", "loop": "false", "steps": [
            {"key": "wifi", "seconds": 5}]}]))
    bad_trig = {"metric": "rtt_ms", "op": ">=", "threshold": float("nan"),
                "action": "next"}
    with pytest.raises(CFG.ConfigError, match="闭环规则不合法"):
        CFG.validate(_bundle(combos=[{"name": "x", "steps": [
            {"key": "wifi", "seconds": 5}], "trigger": bad_trig}]))


def test_gui_configtpl_shares_root_truth_and_validates(tmp_path):
    """GUI 配置模板入口与 CLI 共用根模块真源；导入默认只校验不落盘。"""
    import gui.configtpl as GT
    import wn_config_tpl as TPL
    assert GT.TPL is TPL
    assert TPL.validate is CFG.validate
    p = tmp_path / "tpl.json"
    p.write_text(json.dumps(_bundle()), encoding="utf-8")
    plan, bundle = GT.read_tpl_plan(str(p))
    assert len(plan) == 2 and bundle["presets"][0]["name"] == "测试场景"
    # 规格哈希不匹配必须拦下，不允许悄悄下发
    p.write_text(json.dumps(_bundle(spec_hash="deadbeef")), encoding="utf-8")
    with pytest.raises(TPL.ConfigError, match="规格哈希不匹配"):
        GT.read_tpl_plan(str(p))


def test_gui_configtpl_export_import_and_close(tmp_path, monkeypatch):
    """配置模板二级窗的导出/导入走确认与下发，异常路径有提示不崩。"""
    import gui.configtpl as GT

    class _Lab:
        def __init__(self):
            self.text = ""
            self.fg = ""

        def config(self, **kw):
            self.text = kw.get("text", self.text)
            self.fg = kw.get("fg", self.fg)

        def pack(self, **_kw):
            pass

    class _Win:
        def __init__(self):
            self.destroyed = False
            self.deiconified = 0
            self.lifted = 0

        def deiconify(self):
            self.deiconified += 1

        def lift(self):
            self.lifted += 1

        def destroy(self):
            self.destroyed = True

        def title(self, _text):
            pass

        def configure(self, **_kw):
            pass

        def transient(self, _root):
            pass

        def protocol(self, *_a):
            pass

    class _Widget:
        def pack(self, **_kw):
            pass

        def config(self, **_kw):
            pass

    class _App(GT.ConfigTplMixin):
        def __init__(self):
            self.root = object()
            self.tpl_win = None
            self.lab_tpl_tip = _Lab()
            self.reloaded = []
            self.logs = []

        def log_event(self, kind, text):
            self.logs.append((kind, text))

        def reload_mine(self):
            self.reloaded.append("mine")

        def reload_combo(self):
            self.reloaded.append("combo")

    app = _App()
    events = []
    monkeypatch.setattr(GT.W, "log_event", lambda kind, text: events.append((kind, text)))
    assert GT.tpl_base_url() == "http://127.0.0.1:%d" % GT.W.G.ctrl_port
    app._tpl_tip("提示")
    assert app.lab_tpl_tip.text == "提示"
    app._tpl_tip("错误", error=True)

    # 重复打开时只置顶，不重建
    w = _Win()
    app.tpl_win = w
    app.open_config_tpl()
    assert (w.deiconified, w.lifted) == (1, 1)
    # 置顶失败时降级重建（由 center_popup stub 接住）
    class _BadWin(_Win):
        def deiconify(self):
            raise RuntimeError("gone")
    app.tpl_win = _BadWin()
    monkeypatch.setattr(GT.tk, "Toplevel", lambda _root: _Win())
    monkeypatch.setattr(GT.tk, "Label", lambda *_a, **_k: _Lab())
    for name in ("Frame", "Button", "Checkbutton"):
        monkeypatch.setattr(GT.tk, name, lambda *_a, **_k: _Widget())

    class _Var:
        def get(self):
            return False

    monkeypatch.setattr(GT.tk, "BooleanVar", lambda *_a, **_k: _Var())
    monkeypatch.setattr(GT, "center_popup", lambda *_a, **_k: None)
    app.open_config_tpl()
    assert isinstance(app.tpl_win, _Win)

    # 导出：成功写文件 + 失败提示
    bundle = _bundle()
    monkeypatch.setattr(GT.TPL, "export_config", lambda _url, include_rules=False: bundle)
    out = tmp_path / "out.json"
    monkeypatch.setattr(GT.filedialog, "asksaveasfilename", lambda **_k: str(out))
    app.export_config_tpl()
    assert json.loads(out.read_text(encoding="utf-8")) == bundle
    assert events[-1][0] == "export" and "已导出" in app.lab_tpl_tip.text
    monkeypatch.setattr(GT.filedialog, "asksaveasfilename", lambda **_k: "")
    app.export_config_tpl()          # 取消不报错
    monkeypatch.setattr(GT.TPL, "export_config", lambda _url, include_rules=False: (
        (_ for _ in ()).throw(OSError("down"))))
    errs = []
    monkeypatch.setattr(GT.messagebox, "showerror", lambda *_a: errs.append(" ".join(str(x) for x in _a)))
    app.export_config_tpl()
    assert len(errs) == 1 and "读取本机配置失败" in errs[-1]

    # 导入：校验通过 → 确认 → 下发 → 刷新；取消确认 / 非法模板 / 下发失败
    src = tmp_path / "in.json"
    src.write_text(json.dumps(bundle), encoding="utf-8")
    monkeypatch.setattr(GT.filedialog, "askopenfilename", lambda **_k: str(src))
    applied = []
    monkeypatch.setattr(GT.TPL, "apply_plan", lambda plan, url: applied.append(plan))
    monkeypatch.setattr(GT.messagebox, "askyesno", lambda *_a: True)
    app.import_config_tpl()
    assert len(applied) == 1 and app.reloaded == ["mine", "combo"]
    assert events[-1] == ("config", "已导入配置模板（2 项）")
    monkeypatch.setattr(GT.messagebox, "askyesno", lambda *_a: False)
    app.import_config_tpl()
    assert len(applied) == 1
    src.write_text(json.dumps(_bundle(spec_hash="bad")), encoding="utf-8")
    app.import_config_tpl()
    assert len(errs) == 2 and "模板无效" in errs[-1]   # 非法模板弹错误窗
    src.write_text(json.dumps(bundle), encoding="utf-8")
    monkeypatch.setattr(GT.messagebox, "askyesno", lambda *_a: True)
    monkeypatch.setattr(GT.TPL, "apply_plan", lambda *_a: (_ for _ in ()).throw(OSError("post")))
    app.import_config_tpl()
    assert len(errs) == 3 and "下发失败" in errs[-1]   # 下发失败弹错误窗
    monkeypatch.setattr(GT.filedialog, "askopenfilename", lambda **_k: "")
    app.import_config_tpl()          # 取消选择不报错

    app.close_config_tpl()
    assert app.tpl_win is None
    app.close_config_tpl()           # 幂等


def test_config_tpl_defensive_paths(monkeypatch):
    """配置模板根模块的坏输入/HTTP 错误路径都有明确提示，不静默吞。"""
    import gui.configtpl as GT
    TPL = GT.TPL
    data = _bundle()
    assert TPL.validate(data) is True
    # 导出：非数组 / 非法元素 / 带闭环规则的组合
    bad = dict(data)
    with pytest.raises(TPL.ConfigError, match="不是数组"):
        TPL.export_config("http://x", getter=lambda _p: {} if _p == "/api/params" else "bad")
    data2 = _bundle(combos=[{"name": "c", "loop": True, "steps": [
        {"key": "wifi", "seconds": 5}],
        "trigger": {"metric": "rtt_ms", "op": ">=", "threshold": 300, "action": "next"}}])
    got = TPL.export_config("http://x", getter=lambda p: (
        {"spec_hash": TPL.CF.SPEC_HASH} if p == "/api/params"
        else [{"id": "1", "name": "p", "profile": {"down_kbps": 100}}, "skip"]
        if p == "/api/upresets" else data2["combos"]))
    assert got["presets"][0]["name"] == "p" and got["combos"][0]["trigger"]["metric"] == "rtt_ms"
    # 校验：缺数组 / 缺名称 / 缺 profile / 未知参数 / 组合缺名称 / 无步骤
    for mutate, msg in (
        (lambda d: d.update(presets={}), "缺少 presets"),
        (lambda d: d["presets"].append({"name": ""}), "缺少名称"),
        (lambda d: d["presets"].append({"name": "x"}), "缺少 profile"),
        (lambda d: d["presets"][0]["profile"].update(bogus=1), "未知参数"),
        (lambda d: d["combos"].append({"name": ""}), "缺少名称"),
        (lambda d: d["combos"][0].update(steps=[]), "没有有效步骤"),
    ):
        d = _bundle()
        mutate(d)
        with pytest.raises(TPL.ConfigError, match=msg):
            TPL.validate(d)
    # _json 真实走一遍 urlopen（假响应），与 apply_plan 的 poster 默认分支
    class _Resp:
        def read(self):
            return b'{"ok": true}'

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False
    monkeypatch.setattr(TPL.urllib.request, "urlopen", lambda *_a, **_k: _Resp())
    assert TPL._json("http://127.0.0.1:8899/api/upresets", {"name": "x"}) == {"ok": True}
    calls = []
    assert TPL.apply_plan(TPL.import_plan(_bundle()), "http://x", poster=lambda p, b: calls.append(p)) == 2
    assert TPL.apply_plan(TPL.import_plan(_bundle()), "http://x") == 2


def test_config_tpl_optional_rules_and_gui_checkbox(tmp_path, monkeypatch):
    """配置模板默认不带规则；勾选后才导出/下发，非法规则拒绝。"""
    import gui.configtpl as GT
    TPL = GT.TPL
    rule = {"match": "api.example.com", "port": 443,
            "profile": dict(CFG.CF.PARAM_DEFAULTS, latency_down_ms=120), "faults": {}}
    def getter(p):
        return ({"spec_hash": CFG.CF.SPEC_HASH} if p == "/api/params"
                else [] if p in ("/api/upresets", "/api/combos")
                else [rule])
    plain = TPL.export_config("http://x", getter=getter)
    assert "rules" not in plain
    full = TPL.export_config("http://x", getter=getter, include_rules=True)
    assert len(full["rules"]) == 1 and full["rules"][0]["match"] == "api.example.com"
    assert TPL.validate(full) is True
    assert len(TPL.import_plan(full)) == 0
    plan = TPL.import_plan(full, include_rules=True)
    assert len(plan) == 1 and "/api/rules" in plan[0]
    bad = dict(full, rules=[{"match": "", "profile": {}}])
    with pytest.raises(TPL.ConfigError, match="按域名规则非法"):
        TPL.validate(bad)
    # GUI 窗口的勾选项已接入（以桩替身验证 open/export/import 传参）
    class _Var:
        def __init__(self, value=False):
            self.v = value

        def get(self):
            return self.v

        def set(self, v):
            self.v = v

    class _W:
        def __init__(self):
            self.calls = []
            self.deiconified = 0
            self.lifted = 0

        def deiconify(self):
            self.deiconified += 1

        def lift(self):
            self.lifted += 1

        def destroy(self):
            self.calls.append("destroy")

        def title(self, *_a):
            pass

        def configure(self, **_k):
            pass

        def transient(self, *_a):
            pass

        def protocol(self, *_a):
            pass

    class _Widget:
        def __init__(self, *a, **k):
            self.cfg = {}

        def config(self, **k):
            self.cfg.update(k)

        def pack(self, **k):
            pass

        def title(self, *_a):
            pass

        def configure(self, **_k):
            pass

        def transient(self, *_a):
            pass

        def protocol(self, *_a):
            pass

    class _App(GT.ConfigTplMixin):
        def __init__(self):
            self.root = object()
            self.tpl_win = None
            self.tpl_include_rules = _Var(True)

        def reload_mine(self):
            pass

        def reload_combo(self):
            pass

    app = _App()
    monkeypatch.setattr(GT.tk, "Toplevel", lambda _r: _W())
    monkeypatch.setattr(GT.tk, "BooleanVar", _Var)
    for name in ("Label", "Frame", "Button", "Checkbutton"):
        monkeypatch.setattr(GT.tk, name, _Widget)
    monkeypatch.setattr(GT, "center_popup", lambda *_a, **_k: None)
    app.open_config_tpl()
    assert isinstance(app.tpl_include_rules, _Var)
    app.tpl_include_rules.set(True)      # 勾选「包含按域名规则」
    src = tmp_path / "tpl.json"
    import json
    src.write_text(json.dumps(full), encoding="utf-8")
    sent = []
    monkeypatch.setattr(GT.TPL, "export_config", lambda _url, include_rules=False: (
        full if include_rules else plain))
    monkeypatch.setattr(GT, "read_tpl_plan", lambda _p, include_rules=False: (
        TPL.import_plan(full, include_rules=include_rules), full))
    monkeypatch.setattr(GT.TPL, "apply_plan", lambda plan, _url: sent.append(plan))
    monkeypatch.setattr(GT.filedialog, "asksaveasfilename", lambda **_k: str(tmp_path / "out.json"))
    monkeypatch.setattr(GT.filedialog, "askopenfilename", lambda **_k: str(src))
    monkeypatch.setattr(GT.messagebox, "askyesno", lambda *_a: True)
    app.export_config_tpl()
    assert json.loads((tmp_path / "out.json").read_text(encoding="utf-8")) == full
    app.import_config_tpl()
    assert len(sent) == 1 and "/api/rules" in sent[0][0]


def test_export_import_roundtrip_strips_name_from_real_profile():
    """P0-1：真实的 _norm_user_profile 含 name，导出/导入往返不得拒绝。"""
    import wn_preset as P
    prof = P._norm_user_profile("测试场景", {"down_kbps": 2000})
    assert "name" in prof
    bundle = CFG.export_config("http://x:8899", getter=lambda path: {
        "/api/params": {"spec_hash": CFG.CF.SPEC_HASH},
        "/api/upresets": [{"id": "u1", "name": "测试场景", "profile": dict(prof)}],
        "/api/combos": []}[path])
    assert "name" not in bundle["presets"][0]["profile"]
    assert CFG.validate(bundle, False) is True
    # 兼容含 name 的旧模板：validate 规范化后下发参数一致且不含 name
    legacy = dict(bundle, presets=[{"id": "u1", "name": "测试场景", "profile": dict(prof)}])
    assert CFG.validate(legacy, False) is True
    assert "name" not in legacy["presets"][0]["profile"]
    plan = CFG.import_plan(legacy)
    assert "name" not in plan[0]["/api/upreset"]["profile"]
    assert plan[0]["/api/upreset"]["profile"]["down_kbps"] == prof["down_kbps"]


def test_cross_machine_import_maps_u_refs_and_never_overwrites_by_id():
    """P0-2：模板 id 与目标机解耦；u: 引用重写、撞 id 不覆盖、内置 key 不变。"""
    prof = {"down_kbps": 2000}
    bundle = _bundle(
        presets=[{"id": "ORIG111", "name": "场景A", "profile": dict(prof)}],
        combos=[{"id": "CB999", "name": "组合A", "loop": False, "steps": [
            {"key": "u:ORIG111", "minutes": 0, "seconds": 5},
            {"key": "4g", "minutes": 0, "seconds": 3}]}])
    assert CFG.validate(bundle, False) is True
    plan = CFG.import_plan(bundle)
    seen = []

    def poster(path, body):
        seen.append((path, json.loads(json.dumps(body))))
        if path == "/api/upreset":
            assert "id" not in body and body["profile"] == prof
            return {"ok": True, "id": "NEWID999"}
        assert "id" not in body
        return {"ok": True}

    assert CFG.apply_plan(plan, "http://x", poster=poster) == 2
    assert len(seen) == 2
    assert seen[1][1]["steps"][0]["key"] == "u:NEWID999"
    assert seen[1][1]["steps"][1]["key"] == "4g"


def test_import_rejects_dangling_u_ref_before_any_write():
    """P0-2：悬空 u: 引用在导入前整体拒绝，零写入、无半成品。"""
    bad = _bundle(combos=[{"id": "c1", "name": "坏组合", "steps": [
        {"key": "u:NOT_EXIST", "minutes": 0, "seconds": 5}]}])
    with pytest.raises(CFG.ConfigError, match="悬空引用"):
        CFG.validate(bad, False)
    seen = []
    with pytest.raises(CFG.ConfigError, match="未导入任何项"):
        CFG.apply_plan(CFG.import_plan(_bundle(combos=bad["combos"])), "http://x",
                       poster=lambda p, b: seen.append(p))
    assert seen == []


def test_apply_plan_reports_partial_failure_with_done_count():
    """P0-2：中途失败报出已完成项数与失败序号，不笼统「下发失败」。"""
    plan = CFG.import_plan(_bundle())

    def poster(path, body):
        if path == "/api/combo":
            raise OSError("post failed")
        return {"ok": True, "id": "NEWID1"}

    with pytest.raises(CFG.ConfigError, match=r"已导入前 1 项，第 2 项（/api/combo）失败"):
        CFG.apply_plan(plan, "http://x", poster=poster)


def test_validate_error_messages_use_one_based_indices():
    """校验报错必须给出 1 起的场景/组合/段序号，方便定位模板里的具体条目。"""
    ok_combo = {"name": "好组合", "steps": [{"key": "wifi", "seconds": 5}]}
    bad_presets = [{"id": "p1", "name": "好场景", "profile": {"down_kbps": 2000}},
                   {"id": "p2", "name": "坏场景", "profile": {"unknown_key": 1}}]
    with pytest.raises(CFG.ConfigError, match="第 2 个自定义场景含未知参数：unknown_key"):
        CFG.validate(_bundle(presets=bad_presets))
    with pytest.raises(CFG.ConfigError, match="第 2 个组合的 loop 必须是布尔值"):
        CFG.validate(_bundle(combos=[ok_combo, dict(ok_combo, loop="false")]))
    with pytest.raises(CFG.ConfigError, match="第 2 个组合有空步骤"):
        CFG.validate(_bundle(combos=[ok_combo, {"name": "坏", "steps": [{"key": ""}]}]))
    with pytest.raises(CFG.ConfigError, match="第 2 个组合第 2 段的 minutes 必须是非负数字"):
        CFG.validate(_bundle(combos=[ok_combo, {"name": "坏", "steps": [
            {"key": "wifi", "seconds": 5}, {"key": "wifi", "minutes": -1}]}]))
    with pytest.raises(CFG.ConfigError, match="第 2 个组合第 2 段时长为空"):
        CFG.validate(_bundle(combos=[ok_combo, {"name": "坏", "steps": [
            {"key": "wifi", "seconds": 5}, {"key": "wifi"}]}]))
    with pytest.raises(CFG.ConfigError, match="第 2 条按域名规则非法"):
        CFG.validate(_bundle(rules=[{"match": "example.com", "profile": {"down_kbps": 2000}},
                                    {"host": "", "bad": 1}]))


def test_import_plan_rejects_invalid_rule_with_clean_error():
    """include_rules 时非法规则要报可读 ConfigError，而不是拼接异常。"""
    bad = _bundle(rules=[{"host": "", "port": "bad"}])
    with pytest.raises(CFG.ConfigError, match="按域名规则非法："):
        CFG.import_plan(bad, include_rules=True)


def test_apply_plan_dangling_error_uses_one_based_action_and_step_indices():
    """预检报错给出 1 起的动作序号与段序号。"""
    plan = [
        {"/api/upreset": {"name": "场景", "profile": {"down_kbps": 2000}, "id": "p1"}},
        {"/api/combo": {"name": "组合", "steps": [
            {"key": "wifi", "seconds": 5},
            {"key": "u:GHOST", "seconds": 5}]}},
    ]
    with pytest.raises(CFG.ConfigError, match="第 2 项组合第 2 段引用的自定义场景「GHOST」"):
        CFG.apply_plan(plan, "http://x", poster=lambda p, b: None)


def test_apply_plan_does_not_rewrite_non_combo_payloads():
    """只有 /api/combo 才剥 id/重写 u: 引用；规则等其它动作原样下发。"""
    seen = []
    rules = {"id": "should-stay", "steps": [{"key": "u:p1", "seconds": 5}],
             "rules": [{"host": "example.com"}]}
    plan = [{"/api/rules": rules}]
    assert CFG.apply_plan(plan, "http://x", poster=lambda p, b: seen.append((p, b))) == 1
    assert seen == [("/api/rules", rules)]
