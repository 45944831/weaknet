# -*- coding: utf-8 -*-
"""安全回归：Manifest 组件导出面 + 控制口 Host/Origin 判定矩阵。

这两块过去都靠人工审阅：

  * Manifest 的 `android:exported` 一旦写错，整个 Activity/Service 就对
    任意应用开放；targetSdk 31+ 虽然强制显式声明，但「显式写错」它不管。
  * 控制口的 Host 校验是 DNS rebinding 的最后一道闸。2026-12 审计里
    `[::1]evil]` 曾因「只取 ] 之前」被判成回环放行 —— 单个手写用例
    很难穷举这类拼接，这里用矩阵 + 生成式覆盖。

全部是纯文本/纯函数断言，不需要设备。
"""
import ipaddress
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import weaknet as W

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "android" / "AndroidManifest.xml"
ANDROID_NS = "{http://schemas.android.com/apk/res/android}"

# 允许申请的全部权限。新增权限必须同步改这里 —— 这是有意的摩擦：
# 危险权限（短信/通讯录/定位）不该在没人注意的时候被加进来。
ALLOWED_PERMISSIONS = {
    "android.permission.INTERNET",
    "android.permission.ACCESS_NETWORK_STATE",
    "android.permission.ACCESS_WIFI_STATE",
    "android.permission.FOREGROUND_SERVICE",
    "android.permission.POST_NOTIFICATIONS",
    "android.permission.SYSTEM_ALERT_WINDOW",
    "android.permission.QUERY_ALL_PACKAGES",
}

# 允许 exported=true 的组件。MainActivity 要能被桌面启动；
# VpnNetService 必须 exported 才能被系统 VPN 框架绑定（靠 BIND_VPN_SERVICE 限权）。
ALLOWED_EXPORTED = {".MainActivity", ".VpnNetService"}


@pytest.fixture(scope="module")
def manifest():
    return ET.parse(MANIFEST).getroot()


def _components(root):
    app = root.find("application")
    assert app is not None
    for tag in ("activity", "activity-alias", "service", "receiver", "provider"):
        for el in app.findall(tag):
            yield tag, el


# ---------------------------------------------------------------- Manifest


def test_every_component_declares_exported_explicitly(manifest):
    """targetSdk 31+ 要求显式 exported；缺失会让安装直接失败，
    但「显式写成 true」不会 —— 那才是真正的风险。"""
    for tag, el in _components(manifest):
        name = el.get(ANDROID_NS + "name")
        assert el.get(ANDROID_NS + "exported") is not None, (tag, name)


def test_only_expected_components_are_exported(manifest):
    exported = {el.get(ANDROID_NS + "name")
                for _tag, el in _components(manifest)
                if el.get(ANDROID_NS + "exported") == "true"}
    assert exported == ALLOWED_EXPORTED, exported


def test_vpn_service_is_guarded_by_bind_permission(manifest):
    for _tag, el in _components(manifest):
        if el.get(ANDROID_NS + "name") == ".VpnNetService":
            assert el.get(ANDROID_NS + "permission") == \
                "android.permission.BIND_VPN_SERVICE"
            actions = {a.get(ANDROID_NS + "name")
                       for f in el.findall("intent-filter")
                       for a in f.findall("action")}
            assert "android.net.VpnService" in actions
            return
    pytest.fail("Manifest 里没有 VpnNetService")


def test_backup_and_debug_are_disabled(manifest):
    app = manifest.find("application")
    # allowBackup=true 会让 adb backup / 云备份把设置（含共享 PIN）带走
    assert app.get(ANDROID_NS + "allowBackup") == "false"
    assert app.get(ANDROID_NS + "debuggable") in (None, "false")


def test_sdk_levels_match_documented_values(manifest):
    uses = manifest.find("uses-sdk")
    assert uses.get(ANDROID_NS + "minSdkVersion") == "24"
    assert uses.get(ANDROID_NS + "targetSdkVersion") == "33"


def test_permission_set_is_whitelisted(manifest):
    got = {el.get(ANDROID_NS + "name")
           for el in manifest.findall("uses-permission")}
    extra = got - ALLOWED_PERMISSIONS
    assert not extra, "新增了未登记的权限：%r" % sorted(extra)
    # 反向也要查：白名单里的权限被删掉时提醒（可能误删了 VPN/网络所需）
    missing = ALLOWED_PERMISSIONS - got
    assert not missing, "白名单里的权限在 Manifest 中不存在：%r" % sorted(missing)


def test_version_matches_version_py(manifest):
    """versionCode / versionName 必须与 version.py 同源，否则商店/侧载判断错版本。"""
    import version
    assert manifest.get(ANDROID_NS + "versionCode") == str(version.BUILD)
    assert manifest.get(ANDROID_NS + "versionName") == version.VERSION


# ---------------------------------------------------------------- Host 矩阵


LOOPBACK_HOSTS = [
    "127.0.0.1",
    "127.0.0.1:8899",
    "localhost",
    "localhost:8899",
    "LOCALHOST",
    "[::1]",
    "[::1]:8899",
    "[0:0:0:0:0:0:0:1]",
    "  127.0.0.1  ",
]

NON_LOOPBACK_HOSTS = [
    None,
    "",
    "   ",
    "0.0.0.0",
    "[::]",
    "192.168.1.5",
    "10.0.0.1",
    "example.com",
    "127.0.0.2",              # 回环网段但非字面量白名单（有意从严）
    "127.1",                  # 省略写法不是合法 IP 字面量
    "127.0.0.1.evil.com",
    "localhost.evil.com",
    "evil-localhost",
    "[::1]evil]",
    "[::1]evil]:8899",
    "[::1]:8899extra",        # 端口后带垃圾：不是端口
    "[::1]:",                 # 空端口
    "[::ffff:127.0.0.1]",     # IPv4-mapped 也是本机，但没人这么写 Host；从严
    "[::ffff:8.8.8.8]",
    "::1",                    # 裸 IPv6 不是合法 Host 写法
    "[::1",                   # 方括号不闭合
]


@pytest.mark.parametrize("host", LOOPBACK_HOSTS)
def test_loopback_hosts_are_accepted(host):
    assert W.ctrl_host_ok({"host": host}) is True, host


@pytest.mark.parametrize("host", NON_LOOPBACK_HOSTS)
def test_non_loopback_hosts_are_rejected(host):
    assert W.ctrl_host_ok({"host": host}) is False, host


@pytest.mark.parametrize("origin", [
    "null", "http://127.0.0.1:8899", "https://evil.example",
    "file://", "http://localhost:8899", "  ",
])
def test_any_origin_header_is_rejected(origin):
    """控制口只服务 curl / adb 这类无 Origin 请求；浏览器带 Origin 一律拒。

    不要求 token / 自定义头 —— 那会增加使用门槛（产品红线）。
    """
    assert W.ctrl_host_ok({"host": "127.0.0.1:8899", "origin": origin}) is False


@given(st.text(max_size=120))
@settings(max_examples=200, deadline=None,
          suppress_health_check=[HealthCheck.too_slow])
def test_generated_host_never_raises_and_only_loopback_passes(host):
    ok = W.ctrl_host_ok({"host": host})
    assert isinstance(ok, bool)
    if ok:
        # 放行的必须真的能解析成回环地址（防「前缀匹配」类误判）
        h = host.strip().lower()
        if h.startswith("["):
            assert ipaddress.ip_address(h[1:h.find("]")]).is_loopback
        else:
            base = h.rpartition(":")[0] if ":" in h else h
            assert base in ("127.0.0.1", "localhost"), host


def test_android_ctrl_host_check_matches_desktop_matrix():
    """双端口径一致性：Java 侧测试的输入集合必须覆盖桌面端的关键拒绝项。

    这里不执行 Java，只断言「桌面端拒绝清单」被写进了 Java 测试源码 ——
    防止有人只改一端、另一端忘了补用例（历史上 IPv6 方括号就是这么漏的）。
    """
    java = (ROOT / "android" / "_jw" / "com" / "weaknet" / "app"
            / "_CtrlHostCheckTest.java").read_text(encoding="utf-8")
    for token in ("[::1]evil]", "127.0.0.2", "localhost.evil.com"):
        assert token in java, "Java 侧缺少用例：%s" % token
