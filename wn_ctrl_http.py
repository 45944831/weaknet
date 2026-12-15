"""Control/share HTTP framing, JSON responses and local-origin validation.

No engine or GUI state; facade keeps the overridable origin-check entry point.
"""
import asyncio
import ipaddress
import json

MAX_HEADER_BYTES = 16 * 1024
MAX_HEADER_LINES = 100

REASON = {200: "OK", 400: "Bad Request", 403: "Forbidden", 404: "Not Found",
          405: "Method Not Allowed", 408: "Request Timeout", 409: "Conflict",
          413: "Payload Too Large", 429: "Too Many Requests",
          431: "Request Header Fields Too Large",
          501: "Not Implemented"}


class HttpError(Exception):
    """请求读取阶段的错误：handler 直接按 code 回一个 JSON 响应"""

    def __init__(self, code, msg=""):
        Exception.__init__(self, msg or str(code))
        self.code = code
        self.msg = msg


MAX_BODY_SHARE = 256 * 1024      # 共享推送：20 条环境 + 20 支组合远用不到 256KB
MAX_BODY_CTRL = 1 << 20          # 控制台：留足余量，但仍必须有上限


async def read_http_request(reader, max_body, header_timeout=10.0, body_timeout=30.0):
    """读取并校验一个 HTTP/1.1 请求，返回 (method, path, headers, body)。

    超限 / 畸形 / 超时一律抛 HttpError，由 handler 转成具体状态码并关闭连接。
    明确不支持 chunked：猜测长度比拒绝更危险，调用方都是自家客户端，没有兼容包袱。
    """
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), header_timeout)
    except asyncio.IncompleteReadError:
        raise HttpError(400, "incomplete request")
    except asyncio.LimitOverrunError:
        raise HttpError(431, "header too large")
    except (asyncio.TimeoutError, TimeoutError):
        raise HttpError(408, "header timeout")
    if len(head) > MAX_HEADER_BYTES:
        raise HttpError(431, "header too large")
    lines = head.decode("latin1").split("\r\n")
    while lines and not lines[-1]:
        lines.pop()
    if not lines:
        raise HttpError(400, "empty request")
    parts = lines[0].split()
    if len(parts) < 2:
        raise HttpError(400, "bad request line")
    method, path = parts[0].upper(), parts[1].split("?")[0]
    if len(lines) - 1 > MAX_HEADER_LINES:
        raise HttpError(431, "too many headers")
    headers = {}
    for h in lines[1:]:
        if ":" not in h:
            raise HttpError(400, "bad header")
        k, v = h.split(":", 1)
        k = k.strip().lower()
        if k in headers:
            if k == "content-length":
                raise HttpError(400, "duplicate content-length")
            headers[k] = headers[k] + ", " + v.strip()
        else:
            headers[k] = v.strip()
    if headers.get("transfer-encoding"):
        raise HttpError(400, "chunked not supported")
    raw_cl = headers.get("content-length", "0").strip()
    # isascii() 不能省：str.isdigit() 对全角数字（"１２"）也返回 True，
    # 但 int() 会抛 ValueError，直接把连接打成未捕获异常。
    if not (raw_cl.isascii() and raw_cl.isdigit()):
        raise HttpError(400, "bad content-length")
    cl = int(raw_cl)
    if cl > max_body:
        raise HttpError(413, "body too large")
    body = b""
    if cl:
        try:
            body = await asyncio.wait_for(reader.readexactly(cl), body_timeout)
        except asyncio.IncompleteReadError:
            raise HttpError(400, "incomplete body")
        except (asyncio.TimeoutError, TimeoutError):
            raise HttpError(408, "body timeout")
    return method, path, headers, body


def _ctrl_host_is_loopback(host):
    """Host 头是否指向回环。只做判定，不返回/记录原值（原值会被展示并随报告导出）。

    方括号写法必须严格是 `[v6]` 或 `[v6]:port`：旧实现只取 `]` 之前的部分，
    `[::1]evil]` 会被判成 `[::1]` 而放行 —— 判定逻辑写错，不是风格问题。
    """
    h = (host or "").strip().lower()
    if not h:
        return False
    if h.startswith("["):
        end = h.find("]")
        if end < 0:
            return False
        rest = h[end + 1:]
        if rest:
            # 只允许 `[v6]` 或 `[v6]:纯数字端口`。
            # `[::1]evil]`（拼接）与 `[::1]:8899extra`（端口后带垃圾）都必须拒 ——
            # 后者曾被放行：只看 rest 是否以 ":" 开头，等于承认 `:8899extra`
            # 是一个端口。安全判定只收不放。
            if not rest.startswith(":") or not (rest[1:].isascii()
                                                 and rest[1:].isdigit()):
                return False
        try:
            ip = ipaddress.ip_address(h[1:end])
        except ValueError:
            return False
        # 项目口径只认原生回环写法：IPv4-mapped（[::ffff:127.0.0.1]）一律拒绝。
        # 不能直接依赖 is_loopback —— CPython 3.12.4+ 把 IPv4-mapped 也算作回环，
        # 同一份代码在不同小版本上结论不同（复审 10）。
        if getattr(ip, "ipv4_mapped", None) is not None:
            return False
        return ip.is_loopback
    if ":" in h:
        # 端口不参与判定（与 Android CtrlHostCheck 同口径）：adb forward 会把
        # Host 端口改写成转发端口，要求端口一致会把调试通道挡成 403。
        # 但冒号后必须是纯 ASCII 数字：`127.0.0.1:8899extra` 不是合法 Host，
        # 旧实现用 rpartition 直接取前半段，等于承认「8899extra 是端口」。
        h, _, port_part = h.rpartition(":")
        if not (port_part.isascii() and port_part.isdigit()):
            return False
    # 只认这两个字面量，不按 127.0.0.0/8 网段放宽：`127.0.0.2`、`127.1` 确实
    # 也是本机，但放行它们对正常使用毫无收益（没有任何客户端会这么写 Host），
    # 只会扩大「能被 DNS rebinding 利用的写法」集合。安全校验只收不放。
    return h in ("127.0.0.1", "localhost")




def send_response(writer, code, ctype, body, extra=""):
    head = (f"HTTP/1.1 {code} {REASON.get(code, 'OK')}\r\n"
            f"Content-Type: {ctype}\r\n"
            f"Content-Length: {len(body)}\r\n"
            f"{extra}"
            f"Connection: close\r\n\r\n").encode()
    writer.write(head + body)


JSON_CT = "application/json; charset=utf-8"


def _json_ok(writer, obj):
    """回 200 + JSON（紧凑格式，与历史响应逐字节一致）。"""
    send_response(writer, 200, JSON_CT,
                  json.dumps(obj, ensure_ascii=False).encode())


def _json_err(writer, code, msg, extra=""):
    """回错误 JSON：`{"error":"<msg>"}`。手写格式而非 json.dumps，
    是为了保住历史上没有空格的紧凑写法（脚本按字面串匹配时不会突然失配）。"""
    send_response(writer, code, JSON_CT,
                  ('{"error":%s}' % json.dumps(msg, ensure_ascii=False)).encode(),
                  extra=extra)


def _parse_json(body):
    """解析请求体 JSON，失败一律返回 None（调用方各自判定类型）。"""
    try:
        return json.loads(body)
    except Exception:
        return None


# 只有 GET 就能改状态的端点。浏览器里的任意网页可以用
# `<img src="http://127.0.0.1:8899/api/stop">` 静默触发它（简单请求，无 Origin，
# 也拿不到响应），所以这层必须单独挡：浏览器发出的请求一定带 Sec-Fetch-Site，
# 直接导航是 none，页面里的 img/script/fetch 是 cross-site / same-origin /
# same-site；curl / adb / 脚本不带这个头，照常可用（不加任何鉴权门槛）。
_GET_WRITE_PATHS = frozenset(("/api/stop",))


def _browser_get_write_blocked(method, path, headers):
    """GET 写操作是否来自浏览器（含 Sec-Fetch-Site 且不是直接导航）。"""
    if method != "GET" or path not in _GET_WRITE_PATHS:
        return False
    site = headers.get("sec-fetch-site")
    if site is None:
        return False
    return site.strip().lower() != "none"


