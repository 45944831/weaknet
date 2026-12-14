# -*- coding: utf-8 -*-
"""控制接口契约用例：畸形/超限请求 / C1 C2 端到端。

畸形请求必须被明确拒绝（400/403/413），不能挂着或静默成功。
基础契约与收敛契约在 `test_integration_ctrl.py`。
原始 HTTP 辅助 `_raw_http` / `_code` 在 `tests/_ctrl_support.py`。
"""

import pytest

import report_gen as R
import weaknet as W
from _ctrl_support import _code, _raw_http  # noqa: F401,E402

pytestmark = pytest.mark.integration

# ---- 畸形/超限请求必须被明确拒绝，而不是挂着或静默成功 ----

BAD = [
    ("内容长度为负", b"POST /api/profile HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                    b"Content-Length: -1\r\n\r\n", 400),
    ("内容长度非数字", b"POST /api/profile HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                      b"Content-Length: abc\r\n\r\n", 400),
    ("内容长度超上限", b"POST /api/profile HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                      b"Content-Length: 1099511627776\r\n\r\n", 413),
    ("分块编码不支持", b"POST /api/profile HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                      b"Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n", 400),
    ("浏览器 Origin 一律拒绝", b"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                             b"Origin: http://evil.example\r\n\r\n", 403),
    ("主机名非回环拒绝", b"GET /api/status HTTP/1.1\r\nHost: evil.example\r\n\r\n", 403),
]


@pytest.mark.parametrize("name,payload,want", BAD, ids=[b[0] for b in BAD])
def test_malformed_request_is_rejected(engine, name, payload, want):
    assert _code(_raw_http(engine, payload)) == want, name


def test_non_ascii_digit_content_length_rejected(engine):
    """`①` 能过 str.isdigit()，但 int() 抛 ValueError —— 必须回 400，不能崩断。

    这是 isascii() 存在的理由：只判 isdigit() 时，一个畸形头就能把连接打成
    未捕获异常。
    """
    payload = ("POST /api/profile HTTP/1.1\r\nHost: 127.0.0.1\r\n"
               "Content-Length: ①\r\n\r\n").encode("utf-8")
    assert _code(_raw_http(engine, payload)) == 400


def test_push_with_array_body_returns_400(engine):
    """`[]` 是合法 JSON 但没有 .get()：解析后必须按空对象处理，回 400 而不是崩断。"""
    payload = (b"POST /api/push HTTP/1.1\r\nHost: 127.0.0.1\r\n"
               b"Content-Length: 2\r\n\r\n[]")
    assert _code(_raw_http(engine, payload)) == 400


def test_inbox_resolve_with_null_body_does_not_crash(engine):
    """`null` 同理：/api/inbox/resolve 要正常回包，不能抛 AttributeError。"""
    payload = (b"POST /api/inbox/resolve HTTP/1.1\r\nHost: 127.0.0.1\r\n"
               b"Content-Length: 4\r\n\r\nnull")
    assert _code(_raw_http(engine, payload)) == 200


def test_oversized_header_line_rejected(engine):
    pad = b"X-Pad: " + b"a" * (17 * 1024) + b"\r\n"
    raw = _raw_http(engine, b"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                    + pad + b"\r\n")
    assert _code(raw) == 431


def test_too_many_header_lines_rejected(engine):
    lines = b"".join(b"X-N%d: 1\r\n" % i for i in range(101))
    raw = _raw_http(engine, b"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                    + lines + b"\r\n")
    assert _code(raw) == 431

# ---------------------------------------------------------------- C1/C2 端到端

def _config_messages(body):
    return [e.get("msg", "") for e in body.get("events", [])
            if isinstance(e, dict) and e.get("type") == "config"]


def test_preset_selection_without_limit_is_not_reported_as_tested(engine):
    """未开限速 POST /api/preset：记「选择场景：」，报告不列为测过（C1/C2）。"""
    name = W.build_preset_profile("wifi")["name"]
    r = engine.api.post("/api/preset", {"key": "wifi"})
    assert r.status == 200 and r.body["ok"] is True
    body = engine.status()
    assert body["limit_on"] is False
    assert body["last_profile"] is None, "只是选中却污染了报告兜底"
    msgs = _config_messages(body)
    assert ("选择场景：" + name) in msgs
    assert ("切换场景：" + name) not in msgs
    text = R.build(body)
    assert "| 本次测过的场景 | (仅直连，未施加弱网) |" in text


def test_preset_switch_while_running_is_reported_as_tested(engine):
    """已开限速 POST /api/preset：记「切换场景：」，报告列为测过（C1）。"""
    name = W.build_preset_profile("wifi")["name"]
    assert engine.api.post("/api/run", {"enable": True}).status == 200
    r = engine.api.post("/api/preset", {"key": "wifi"})
    assert r.status == 200 and r.body["ok"] is True
    body = engine.status()
    assert body["limit_on"] is True
    assert body["last_profile"] == W.build_preset_profile("wifi")
    msgs = _config_messages(body)
    assert ("切换场景：" + name) in msgs
    assert ("选择场景：" + name) not in msgs
    text = R.build(body)
    row = next(line for line in text.splitlines() if "本次测过的场景" in line)
    assert name in row and "(仅直连" not in row
