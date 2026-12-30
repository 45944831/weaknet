# -*- coding: utf-8 -*-
"""门禁编排与真机脚本隔离的回归用例（无设备、不碰真实 adb/EXE，全部 mock）。

覆盖的缺陷（2026-12-30 复审发现）：
1. CI artifact job 只打包 EXE，跑 `--require-artifacts` 必因缺 APK 而红；
   需要 `--exe-only` / `--require-exe`：EXE 缺失仍 FAIL，APK 缺失 PASS 跳过。
2. device 层 `device_ready` 用子串匹配 `serial in out`，offline 设备会被误判在线。
3. 脚本返回环境限制退出码时曾被当普通 FAIL；现统一 77 → SKIP（不进 failed）。
4. device 脚本用固定 18888/18899/9126 端口、依赖 cwd 隔离 EXE（无效）、
   收件箱调用不存在的 /api/inbox/del、无 try/finally 清理。这里锁住源码契约。
"""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parent.parent


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, str(ROOT / rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def ca():
    return _load("_check_all_test", "tools/check_all.py")


@pytest.fixture()
def tv(monkeypatch):
    mod = _load("_t_version_test", "tests/_t_version.py")
    monkeypatch.setattr(mod, "R", [])
    present = set()
    real_exists = mod.os.path.exists
    real_getmtime = mod.os.path.getmtime

    def fake_exists(p):
        np = str(p)
        if np.endswith("WeakNet.exe") or np.endswith("WeakNet.apk"):
            return np in present
        return real_exists(p)

    def fake_getmtime(p):
        np = str(p)
        if np.endswith("WeakNet.exe") or np.endswith("WeakNet.apk"):
            return 1000.0
        return real_getmtime(p)

    monkeypatch.setattr(mod.os.path, "exists", fake_exists)
    monkeypatch.setattr(mod.os.path, "getmtime", fake_getmtime)
    monkeypatch.setattr(mod, "_newest", lambda _srcs: 1.0)
    monkeypatch.setattr(mod.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(returncode=0, stdout="ok", stderr=""))
    return mod, present


def test_check_artifacts_default_skips_missing(tv):
    mod, _present = tv
    mod.check_artifacts()
    fails = [r for r in mod.R if not r[1]]
    assert fails == []
    assert any(r[0].startswith("C5") and "跳过" in r[2] for r in mod.R)
    assert any(r[0].startswith("C6") and "跳过" in r[2] for r in mod.R)


def test_check_artifacts_require_artifacts_fails_both_missing(tv):
    mod, _present = tv
    mod.check_artifacts(require_artifacts=True)
    tags = [r[0] for r in mod.R if not r[1]]
    assert sum(1 for t in tags if t.startswith("C5")) == 1
    assert sum(1 for t in tags if t.startswith("C6")) == 1


def test_check_artifacts_require_exe_only_requires_exe(tv):
    mod, _present = tv
    mod.check_artifacts(require_exe=True)
    bad_c5 = [r for r in mod.R if r[0].startswith("C5") and not r[1]]
    ok_c6 = [r for r in mod.R if r[0].startswith("C6") and r[1]]
    assert len(bad_c5) == 1 and "--require-exe" in bad_c5[0][2]
    assert len(ok_c6) == 1 and "跳过" in ok_c6[0][2]


def test_check_artifacts_require_exe_with_exe_present_passes_c5(tv):
    mod, present = tv
    present.add(str(ROOT / "WeakNet.exe"))
    mod.check_artifacts(require_exe=True)
    fails = [r for r in mod.R if not r[1]]
    assert fails == []
    assert any("C5 EXE 代码与构建清单内容一致" == r[0] for r in mod.R)


def test_perf_yml_artifact_job_uses_exe_only():
    text = (ROOT / ".github" / "workflows" / "perf.yml").read_text(encoding="utf-8")
    start = text.index("  artifact:\n")
    end = text.index("  soak:\n")
    block = text[start:end]
    assert "--layer artifact --exe-only" in block
    assert "--layer artifact\n" not in block
    assert "PyInstaller" in block and "android/build.sh" not in block


def test_artifact_layer_literal_still_whitelisted():
    import re
    src = (ROOT / "tools" / "check_all.py").read_text(encoding="utf-8")
    m = re.search(r'"artifact"\s*:\s*\[(.*?)\n\s*\],', src, re.S)
    assert m is not None
    names = set(re.findall(r"tests/(_t_[a-zA-Z0-9_]+)\.py", m.group(1)))
    assert len(names) >= 5 and "_t_version" in names


def test_parse_adb_online_serials_exact_status(ca):
    text = (
        "List of devices attached\n"
        "SERIAL_A\tdevice\n"
        "SERIAL_B\toffline\n"
        "SERIAL_C\tunauthorized\n"
        "SERIAL_SHORT2\tdevice product:foo\n"
    )
    online = ca.parse_adb_online_serials(text)
    assert online == {"SERIAL_A", "SERIAL_SHORT2"}
    assert "SERIAL_SHORT" not in online and "SERIAL_B" not in online
    assert ca.parse_adb_online_serials("") == set()


def test_device_ready_rejects_offline_device(ca, monkeypatch):
    monkeypatch.setenv("ANDROID_SERIAL", "ABC123")
    monkeypatch.setattr(ca.shutil, "which", lambda _n: "adb")
    out_offline = "List of devices attached\nABC123\toffline\n"
    monkeypatch.setattr(ca.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(stdout=out_offline))
    ok, reason = ca.device_ready()
    assert ok is False and "在线" in reason

    out_online = "List of devices attached\nABC123\tdevice\n"
    monkeypatch.setattr(ca.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(stdout=out_online))
    assert ca.device_ready() == (True, "ABC123")


def test_run_one_maps_exit_77_to_skip_not_fail(ca, monkeypatch):
    results, executed, skipped = [], [], []
    monkeypatch.setattr(ca.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(returncode=ca.EXIT_SKIP))
    ok = ca.run_one("tun", ["fake_tun.py"], {}, results, executed, skipped=skipped)
    assert ok is True
    assert results[0][1] == "SKIP"
    assert len(skipped) == 1 and "不算覆盖" in skipped[0]
    assert len(executed) == 1

    monkeypatch.setattr(ca.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(returncode=1))
    assert ca.run_one("boom", ["fake.py"], {}, results) is False
    assert results[-1][1] == "FAIL"


def test_device_restore_removes_only_added_mappings_and_restores_state(ca, monkeypatch):
    removed = []
    calls = []

    def fake_adb_lines(adb, args, timeout=20):
        if args[:2] == ["forward", "--list"]:
            return "S1 tcp:11111 tcp:8899\nS1 tcp:22222 tcp:8899\n"
        if args[:4] == ["-s", "S1", "reverse", "--list"]:
            # 真实格式首列是传输名（UsbFfs），不是 tcp:（2026-12-30 真机实测）
            return "UsbFfs tcp:33333 tcp:33333\nUsbFfs tcp:44444 tcp:44444\n"
        if "--remove" in args:
            removed.append(args)
        return ""

    def fake_ctrl(adb, serial, lp, method, path, body=None):
        calls.append((method, path, body))
        if method == "GET":
            return {"vpn_active": False}
        return {"ok": True}

    monkeypatch.setattr(ca, "_adb_lines", fake_adb_lines)
    monkeypatch.setattr(ca, "_ctrl_json", fake_ctrl)
    monkeypatch.setattr(ca, "_free_local_port", lambda: 55555)

    snap = {"adb": "adb", "serial": "S1",
            "forwards": ["tcp:11111"], "reverses": ["tcp:33333"],
            "status": {"vpn_active": True, "preset_key": "high_loss", "limit_on": True}}
    ca.device_restore(snap)

    # 只删测试新增的 tcp:22222 与 tcp:44444（外加最后临时 forward 55555）
    removed_str = [" ".join(r) for r in removed]
    assert any("tcp:22222" in s for s in removed_str)
    assert any("tcp:44444" in s for s in removed_str)
    assert not any("tcp:11111" in s and "--remove" in s for s in removed_str)
    assert not any("tcp:33333" in s and "--remove" in s for s in removed_str)

    paths = [(c[1], c[2]) for c in calls]
    # 先停限速 -> 开 VPN -> 恢复预设 -> 恢复 limit_on=True
    assert paths[0] == ("/api/run", {"enable": False})
    assert ("/api/vpn", {"enable": True}) in paths
    assert ("/api/preset", {"key": "high_loss"}) in paths
    assert paths[-1] == ("/api/run", {"enable": True})
    assert paths.index(("/api/vpn", {"enable": True})) < paths.index(("/api/preset", {"key": "high_loss"}))


def test_device_reverses_parses_real_adb_output_format(ca, monkeypatch):
    # 真机实测 `adb -s X reverse --list` 输出 `UsbFfs tcp:19999 tcp:19999`，
    # 首列是传输名而非 tcp:；旧解析只认 parts[0].startswith("tcp:") 会永远返回空。
    seen = {}

    def fake_adb_lines(adb, args, timeout=20):
        seen["args"] = args
        return "UsbFfs tcp:33333 tcp:33333\nUsbFfs tcp:44444 tcp:44444\n"

    monkeypatch.setattr(ca, "_adb_lines", fake_adb_lines)
    assert ca._device_reverses("adb", "S1") == ["tcp:33333", "tcp:44444"]
    assert seen["args"] == ["-s", "S1", "reverse", "--list"]


def test_dual_wait_peer_polls_until_discovered(monkeypatch):
    mod = _load("_dual_test", "tools/dual_device_check.py")
    r = mod.DualRunner("S_A", "S_B")
    calls = {"n": 0}

    def fake_get_peer(serial, ip):
        calls["n"] += 1
        return None if calls["n"] < 3 else {"ip": ip, "ago": 1}

    monkeypatch.setattr(r, "get_peer", fake_get_peer)
    monkeypatch.setattr(mod.time, "sleep", lambda _s: None)
    assert r.wait_peer("S_A", "1.2.3.4", timeout=10) == {"ip": "1.2.3.4", "ago": 1}
    assert calls["n"] == 3

    calls["n"] = -100
    monkeypatch.setattr(r, "get_peer", lambda serial, ip: None)
    assert r.wait_peer("S_A", "1.2.3.4", timeout=0) is None


def test_exe_exists_but_not_ready_is_fail_not_skip():
    for rel in ("tests/_t_behavior_parity.py", "tests/_t_closed_loop_live.py"):
        txt = (ROOT / rel).read_text(encoding="utf-8")
        assert "EXE 已存在但控制口未就绪" in txt, rel
    live = (ROOT / "tests/_t_closed_loop_live.py").read_text(encoding="utf-8")
    assert 'print("SKIP：APK 控制口未就绪' in live
    assert 'rec("APK 环境就绪", False' not in live


def test_isolated_exe_copy_copies_real_file(tmp_path, monkeypatch):
    bp = _load("_bp_test", "tests/_t_behavior_parity.py")
    src_exe = tmp_path / "src" / "WeakNet.exe"
    src_exe.parent.mkdir()
    src_exe.write_bytes(b"binary-payload")
    monkeypatch.setattr(bp, "EXE", src_exe)
    work = tmp_path / "isolated"
    work.mkdir()
    dst = bp.isolated_exe_copy(work)
    assert dst.parent == work and dst.read_bytes() == b"binary-payload"


def test_device_scripts_source_contracts():
    for rel in ("tests/_t_behavior_parity.py", "tests/_t_closed_loop_live.py",
                "tests/_t_phone_proxy_e2e.py", "tests/_t_apk_tun_real.py"):
        txt = (ROOT / rel).read_text(encoding="utf-8")
        assert "EXIT_SKIP" in txt and "return EXIT_SKIP" in txt, rel
    tun = (ROOT / "tests/_t_apk_tun_real.py").read_text(encoding="utf-8")
    assert '"-s", SERIAL' in tun and "command -v nc" in tun and "command -v timeout" in tun
    assert "wn_real_*.bin" in tun and "api(\"/api/vpn\", {\"enable\": False})" in tun
    phone = (ROOT / "tests/_t_phone_proxy_e2e.py").read_text(encoding="utf-8")
    assert '"-s", SERIAL' in phone and "set_scene(\"direct\", enable=False)" in phone
    # 本脚本要跑一两分钟，远超 60s 息屏超时；ColorOS 息屏会冻结 App 进程（控制口不回包），
    # 必须守屏，否则会整段假失败。收尾清理逐条容错，避免一条 adb 超时吞掉其余清理。
    assert "from _device_awake import keep_awake" in phone
    assert "keep_awake(ADB, SERIAL)" in phone
    assert "_adb_quiet(" in phone
    live = (ROOT / "tests/_t_closed_loop_live.py").read_text(encoding="utf-8")
    assert live.count("finally:") >= 2  # run_side 与 main 均有 finally 清理
    assert "KEYCODE_WAKEUP" in live
    bp = (ROOT / "tests/_t_behavior_parity.py").read_text(encoding="utf-8")
    assert "KEYCODE_WAKEUP" in bp


def test_dual_device_tool_clean_and_no_hardcoded_serials():
    from test_security_redaction import KNOWN_DEVICE_SERIALS
    txt = (ROOT / "tools/dual_device_check.py").read_text(encoding="utf-8")
    assert all(s not in txt for s in KNOWN_DEVICE_SERIALS)
    assert "/api/inbox/resolve" in txt and "/api/inbox/del" not in txt
    assert '"force-stop"' not in txt
    assert "EXIT_SKIP = 77" in txt


def test_java_trigger_contract_fixed_and_divergences_cleared():
    java = (ROOT / "android/src/com/weaknet/app/ConfigTpl.java").read_text(encoding="utf-8")
    assert 'if (action.isEmpty()) action = "next";' in java
    assert "MyCombos.Trigger.validThreshold(threshold)" in java
    mod = _load("_parity_test", "tools/check_cross_lang_parity.py")
    assert mod.KNOWN_DIVERGENCES == {}
