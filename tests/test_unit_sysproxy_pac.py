# -*- coding: utf-8 -*-
"""Windows 系统代理接管测试：PAC / 企业环境与已知边界。

从 `tests/test_unit_sysproxy.py` 按分节拆出；用例体与原文件逐字一致。
假注册表、FakeK32 与 `env` 夹具在 `tests/_sysproxy_fakes.py`。

`env` 夹具从共享模块 import 进来，pytest 能正常识别；ruff 会把它误判为
「形参覆盖未使用的导入」（F811），已在 ruff.toml 对这三个文件定点豁免。
"""
import pytest

import weaknet as W
import wn_sysproxy as sysproxy

pytestmark = pytest.mark.unit

from _sysproxy_fakes import CORP, env, PAC  # noqa: E402,F401  # env 只作为用例形参出现，ruff 看不到


def test_takeover_neutralizes_pac(env):
    """接管时必须清掉 AutoConfigURL 并关掉自动检测，否则弱网完全不生效。"""
    reg, _state, _lock = env
    reg.values = dict(PAC)
    assert W.set_sysproxy(True) is True
    assert "AutoConfigURL" not in reg.values, \
        "PAC 还在 → WinINET 优先走 PAC，静态代理被忽略，接管等于没做"
    assert reg.values["AutoDetect"] == (0, 4), "自动检测（WPAD）同样会绕开静态代理"
    assert reg.values["ProxyServer"][0] == "127.0.0.1:8888"


def test_release_restores_pac(env):
    """解除后用户的 PAC 必须原样回来，不能变成「直连」或丢掉脚本地址。"""
    reg, _state, _lock = env
    reg.values = dict(PAC)
    assert W.set_sysproxy(True) is True
    assert W.set_sysproxy(False) is True
    assert reg.values == PAC, "PAC 与自动检测都要逐字段还原"


def test_takeover_survives_wininet_deleting_autodetect(env, monkeypatch):
    """WinINET 刷新后删掉 AutoDetect，不能让整套接管回滚。

    本机实测：_notify_proxy_changed() 之后 AutoDetect 无论写成 REG_DWORD 0
    还是 REG_SZ "0" 都会被 Windows 删掉。旧的自检要求逐字段全等，于是
    POST /api/sysproxy 恒返回 ok=false、ProxyEnable 永远写不进去。
    """
    reg, _state, _lock = env
    reg.values = dict(PAC)

    def wininet_refresh():
        reg.values.pop("AutoDetect", None)   # 模拟 WinINET 的字段清理

    monkeypatch.setattr(sysproxy, "_notify_proxy_changed", wininet_refresh)
    assert W.set_sysproxy(True) is True, "AutoDetect 被系统删掉不等于接管失败"
    assert reg.values["ProxyEnable"] == (1, 4)
    assert reg.values["ProxyServer"] == ("127.0.0.1:8888", 1)
    assert "AutoConfigURL" not in reg.values
    assert W.sysproxy_owned() is True


def test_release_restores_autodetect_when_wininet_deleted_it(env, monkeypatch):
    """接管期间 WinINET 删了 AutoDetect，解除时仍要把用户的原值装回去。"""
    reg, _state, _lock = env
    reg.values = dict(PAC)

    def wininet_refresh():
        reg.values.pop("AutoDetect", None)

    monkeypatch.setattr(sysproxy, "_notify_proxy_changed", wininet_refresh)
    assert W.set_sysproxy(True) is True
    assert "AutoDetect" not in reg.values
    assert W.set_sysproxy(False) is True
    assert reg.values == PAC, "用户原来的 WPAD 设置不能被 WinINET 的清理吃掉"


def test_release_keeps_pac_when_proxy_taken_over_by_others(env):
    """代理地址已被别人改走 → 不能再把 PAC 装回去。

    别人的配置是在「PAC 已被清空」的前提下写的静态代理；我们把 PAC 还原，
    等于让他的代理失效（PAC 优先）。控制类字段必须跟着所有权一起放手。
    """
    reg, _state, _lock = env
    reg.values = dict(PAC)
    assert W.set_sysproxy(True) is True
    reg.values["ProxyServer"] = ("192.168.1.5:8080", 1)
    assert W.set_sysproxy(False) is True
    assert "AutoConfigURL" not in reg.values
    assert reg.values["ProxyServer"] == ("192.168.1.5:8080", 1)


def test_legacy_record_without_pac_keys_still_restores(env):
    """v1.1.20 及更早留下的记账只有 3 个键。

    加了新字段后不能因为「记录里没有 AutoConfigURL」就判定记录失效 —— 那样
    上次强杀留下的系统代理就再也清不掉了。缺的字段按「没动过」跳过。
    """
    import json
    reg, state, _lock = env
    # 直接还原 v1.1.20 的现场：注册表里只有 3 个字段被改过，记账也只有 3 个键
    old_written = {"ProxyEnable": [1, 4],
                   "ProxyServer": ["127.0.0.1:8888", 1],
                   "ProxyOverride": [W.SYSPROXY_OVERRIDE, 1]}
    old_prev = {k: [v[0], v[1]] for k, v in CORP.items()}
    reg.values = {"ProxyEnable": (1, 4),
                  "ProxyServer": ("127.0.0.1:8888", 1),
                  "ProxyOverride": (W.SYSPROXY_OVERRIDE, 1)}
    state.write_text(json.dumps({"version": 1, "pid": 1, "port": 8888,
                                 "written": old_written, "prev": old_prev,
                                 "at": 0}), encoding="utf-8")
    assert W.release_stale_sysproxy(8888) is True
    assert reg.values == CORP, "旧记录仍要按它能还原的字段原样还原"


def test_takeover_fails_and_rolls_back_when_pac_cannot_be_removed(env):
    """AutoConfigURL 删不掉（策略 / 权限）→ 必须报失败并回滚。

    报成功的后果是：界面显示「已接管」，WinINET 却继续按 PAC 走，一点弱网都
    没加。宁可让用户看到「接管失败」，也不能让他拿着无效结果去分析。
    """
    reg, state, _lock = env
    reg.values = dict(PAC)
    reg.fail_delete = {"AutoConfigURL"}
    assert W.set_sysproxy(True) is False
    assert reg.values == PAC, "接管失败必须回到动手前的样子"
    assert not state.exists()
    assert W.G.sysproxy_written is None
    assert W.sysproxy_owned() is False


def test_repeated_takeover_with_pac_keeps_original(env, monkeypatch):
    """PAC 环境里换端口再接管一次：prev 仍是最初的用户配置。"""
    reg, _state, _lock = env
    reg.values = dict(PAC)
    assert W.set_sysproxy(True) is True
    monkeypatch.setattr(W.G, "proxy_port", 8899, raising=False)
    assert W.set_sysproxy(True) is True
    assert reg.values["ProxyServer"][0] == "127.0.0.1:8899"
    assert W.set_sysproxy(False) is True
    assert reg.values == PAC


def test_takeover_after_legacy_record_keeps_user_pac(env):
    """旧记账（3 键）在场、注册表里还有用户的 PAC，再接管一次。

    补齐分支要拿当前注册表值（这时仍是用户的原始 PAC）填进 prev；不补的话，
    这次释放会把用户真实的 PAC 当成「我们自己写的」删掉。
    """
    import json
    reg, state, _lock = env
    reg.values = dict(PAC)
    old_written = {"ProxyEnable": [1, 4],
                   "ProxyServer": ["127.0.0.1:8888", 1],
                   "ProxyOverride": [W.SYSPROXY_OVERRIDE, 1]}
    old_prev = {"ProxyEnable": [1, 4],
                "ProxyServer": ["10.0.0.9:3128", 1],
                "ProxyOverride": ["*.corp;10.*", 1]}
    state.write_text(json.dumps({"version": 1, "pid": 1, "port": 8888,
                                 "written": old_written, "prev": old_prev,
                                 "at": 0}), encoding="utf-8")
    assert W.set_sysproxy(True) is True          # 走到「已拥有 + 补齐」分支
    assert W.set_sysproxy(False) is True
    assert reg.values["AutoConfigURL"] == PAC["AutoConfigURL"], \
        "用户的 PAC 必须原样回来，不能被当成我们的写入值删掉"
    assert reg.values["AutoDetect"] == PAC["AutoDetect"]


def test_takeover_never_writes_connections_blob(env):
    """`Connections\\DefaultConnectionSettings` 不在记账范围内（已知边界）。

    WinINET 读取代理时以这份二进制 blob 为准；我们只写散值，blob 由系统自己
    同步。这不是「忘了」，是明确不做：正确写法要走 InternetSetOption 写
    per-connection 配置，改动面太大（见 docs/ownership.md 四·1）。

    用例锁两件事：
      * 接管 / 还原不得写坏这份 blob —— 写坏比残留更难恢复，整机代理配置会烂；
      * 它确实没被纳入字段表 —— 若将来纳入，必须同时处理二进制格式与回滚，
        这条会红，提醒作者同步文档与跨端契约。
    """
    reg, _state, _lock = env
    blob = b"\x46\x00\x00\x00\x01\x00\x00\x00" + b"\x00" * 24
    reg.values["DefaultConnectionSettings"] = (blob, 3)   # REG_BINARY

    assert W.set_sysproxy(True) is True
    assert reg.values["DefaultConnectionSettings"] == (blob, 3)
    assert W.set_sysproxy(False) is True
    assert reg.values["DefaultConnectionSettings"] == (blob, 3), \
        "blob 必须逐字节不变：我们既不读也不写它"

    assert all(n != "DefaultConnectionSettings" for n, _v in reg.writes), \
        "blob 未纳入记账，任何写入都说明字段表被改过而格式没跟上"
    assert "DefaultConnectionSettings" not in W.SYSPROXY_REGS


def test_lost_record_falls_back_to_disable_only(env):
    """记账被删 / 磁盘损坏：只能关开关，用户原代理救不回来（KNOWN）。

    这是崩溃探针里唯一标 KNOWN 的场景：接管已经把散值覆盖成我们的，原值只
    存在于记账文件；文件没了就没有任何依据。退化路径按端口精确匹配认领，
    只写 ProxyEnable=0 —— 先让用户能上网，但 ProxyServer / ProxyOverride /
    PAC / 自动检测都维持我们写入后的样子。

    探针把同一场景标 KNOWN 而不是 PASS；这里用假注册表把降级结果钉死，防止
    「只关开关」被悄悄改成「猜一个原值写回去」。将来若真能从 Connections blob
    反查原配置，这条会红：那时应改成断言原值回来，并删掉 crash.md 的 KNOWN。
    """
    reg, state, _lock = env
    reg.values = dict(PAC)
    assert W.set_sysproxy(True) is True
    state.unlink()                       # 记账没了（手工删 / 磁盘损坏）
    W.G.sysproxy_prev = None             # 进程也被杀过：内存里的原值同样没有
    W.G.sysproxy_written = None
    W.G.sysproxy_on = False
    n = len(reg.writes)

    assert W.release_stale_sysproxy(8888) is True
    assert reg.writes[n:] == [("ProxyEnable", 0)], "退化路径只允许关开关"
    assert reg.values["ProxyEnable"] == (0, 4)
    assert reg.values["ProxyServer"] == ("127.0.0.1:8888", 1), \
        "已知降级：原 10.0.0.9:3128 已经丢了，不能假装还原"
    assert reg.values["ProxyOverride"] == (W.SYSPROXY_OVERRIDE, 1)
    assert "AutoConfigURL" not in reg.values, "PAC 也回不来（原值随记账一起丢）"
    assert reg.values["AutoDetect"] == (0, 4)
    assert not state.exists()
