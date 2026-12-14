"""HTTP framing, header rewriting and message parsing, without relay state."""
import asyncio

def _rewrite_origin_request(method, path, headers, keep_alive=True):
    """把代理格式请求改写成源站格式（去代理头，声明连接意图）

    Upgrade 请求（WebSocket 等）必须原样带上 `Connection: Upgrade`：把它改写成
    keep-alive 后，源站不会回 101，握手直接失败 —— 表现为「代理开着时网页版
    聊天/推送全挂」，而关掉代理就正常。
    """
    upgrade = _hdr_get(headers, b"upgrade") is not None
    # RFC 9112 §6.3 第 3 步：同时有 Transfer-Encoding 与 Content-Length 时，中间件
    # **必须先删掉 Content-Length 再转发**。原样转发等于把走私形态递给上游：上游
    # 若按 CL 定界，就会把 chunk 头当成正文、把剩余字节当成下一个请求。
    has_te = bool(_hdr_tokens(headers, b"transfer-encoding"))
    out = [f"{method} {path} HTTP/1.1".encode()]
    for h in headers:
        k = h.split(b":", 1)[0].strip().lower()
        if k in (b"proxy-connection", b"connection", b"keep-alive"):
            continue
        if has_te and k == b"content-length":
            continue
        # Expect 由代理应答（见 http_keepalive_relay）：把 100-continue 继续传给
        # 上游、自己却卡在读正文上，客户端要等自己的 1s 超时才发体（RFC 9110 §10.1.1
        # 要求「收到 100-continue 必须回 100 或最终状态」）。
        if k == b"expect":
            continue
        out.append(h.rstrip(b"\r\n"))
    if upgrade:
        out.append(b"Connection: Upgrade")
    elif keep_alive:
        out.append(b"Connection: keep-alive")
    else:
        out.append(b"Connection: close")
    return b"\r\n".join(out) + b"\r\n\r\n"


def _hdr_get(headers, name):
    """取请求/响应头（bytes，小写比较）。多个同名取第一个。

    用 `partition` 而不是 `split(b":", 1)[1]`：畸形头行可能没有冒号，
    后者直接 IndexError 把整条连接打挂（审计 M1）。与 `_hdr_values` 同一套切法，
    保证「头值本身含冒号」（如 Host: [::1]:8080）只按第一个冒号切、值保留原样。
    """
    for h in headers:
        k, sep, v = h.partition(b":")
        if sep and k.strip().lower() == name:
            return v.strip()
    return None


def _hdr_values(headers, name):
    """取某个头的**全部**取值（同名多行各算一个）。

    `_hdr_get` 只取第一行，用来判 Content-Length 会漏掉「重复头 + 值不一致」
    这种请求走私形态（RFC 9112 §6.3 第 5 步要求按不可恢复错误处理）。
    """
    out = []
    for h in headers:
        k, sep, v = h.partition(b":")
        if sep and k.strip().lower() == name:
            out.append(v.strip())
    return out


def _hdr_tokens(headers, name):
    """把某个头按逗号拆成小写 token 列表（跨多行合并）。

    Connection / Transfer-Encoding 都是 `#token` 语法（RFC 9110 §5.6.1），
    用子串匹配会把 `x-close`、`chunked, gzip` 这类值判错 —— 前者假关闭，
    后者把「chunked 不是最后一个编码」误当成 chunked。定界判错不会报错，
    只会让连接错位，所以这里按 token 精确比较。
    """
    out = []
    for v in _hdr_values(headers, name):
        for t in v.split(b","):
            t = t.strip().lower()
            if t:
                out.append(t)
    return out


def _resp_frame(status, resp_headers, method):
    """响应体怎么算读完。返回 (mode, length)：

    mode:
      'nobody'  —— 无正文（HEAD / 204 / 304）：头就是全部内容
      'interim' —— 1xx 临时响应：转发完还要继续读最终响应
      'cl'      —— 定长
      'chunked' —— 分块
      'eof'     —— 读到 EOF 为止；这一响应读完，上游与客户端都必须关
                    （RFC 9112 §6.3：没有 CL/TE 的响应靠连接关闭定界）

    老实现把 1xx 直接归进 'nobody'，于是转发完 103 Early Hints 就去等下一个
    请求了 —— 客户端还停在「等最终响应」上，两边状态机从此错位。
    """
    # 1xx 必须排在最前：对 HEAD 的 103 仍然是「过渡响应」，后面还有最终响应。
    # 先判 HEAD 会把 103 当成最终响应发完就等下一条请求，真正的 200 留在上游
    # 缓冲里，两边状态机从此错位（RFC 9112 §6.3 第 1 步针对的是**最终**响应）。
    if 100 <= status < 200 and status != 101:
        return "interim", 0
    if status == 101:
        # 101 Switching Protocols：之后这条连接是裸流（WebSocket 等），
        # 没有 HTTP 正文。不能落到下面的 'eof' 分支 —— 那会让调用方
        # force_close=True，把 `Connection: Upgrade` 改写成 `Connection: close`，
        # 严格的客户端会认为升级被拒绝（浏览器 DevTools 里表现为
        # 「WebSocket 握手失败」，而服务端日志一切正常）。
        return "nobody", 0
    if method == "HEAD" or status in (204, 304):
        return "nobody", 0
    te = _hdr_tokens(resp_headers, b"transfer-encoding")
    if te:
        # 只有 chunked 是**最后一个**编码时才按块读；`chunked, gzip` 这种
        # chunked 不在末尾的响应，长度只能靠连接关闭定界（§6.3 第 4 步）。
        last = te[-1].split(b";", 1)[0].strip()
        return ("chunked", 0) if last == b"chunked" else ("eof", 0)
    cl = _hdr_get(resp_headers, b"content-length")
    if cl is not None:
        try:
            return "cl", max(0, int(cl.split(b",")[0]))
        except ValueError:
            return "eof", 0
    return "eof", 0


def _resp_keepalive(status_line, resp_headers, mode):
    """这个响应读完后，上游连接还能给下一个请求用吗"""
    if mode in ("eof", "interim"):
        return False
    conn = _hdr_tokens(resp_headers, b"connection")
    if b"close" in conn:
        return False
    if status_line.startswith(b"HTTP/1.0") and b"keep-alive" not in conn:
        return False
    return True


def _client_keepalive(headers, version="HTTP/1.1"):
    """客户端是否希望这条连接继续用（决定响应发完是否关客户端侧）。

    HTTP/1.1 默认保持，除非显式 Connection: close；HTTP/1.0 默认不保持，
    除非显式 keep-alive。只判 close 会把 HTTP/1.0 客户端当成愿意复用，
    于是我们留着连接等下一个请求，它却在等 FIN。
    """
    conn = _hdr_tokens(headers, b"connection")
    if b"close" in conn:
        return False
    if str(version or "").upper().startswith("HTTP/1.0"):
        return b"keep-alive" in conn
    return True


def _req_framing_error(headers):
    """按 RFC 9112 §6.3 校验请求定界；合法返回 None，否则返回错误说明。

    请求永远不能用「连接关闭」定界（§6.3 第 7 步）：没有 TE 也没有 CL 就是无体。
    两条硬规则：

    - TE 存在但 chunked 不是最后一个编码 → 长度无法可靠确定，服务器 MUST 回 400；
    - CL 无效（非数字 / 负数 / 多个不一致的值）→ MUST 视为不可恢复错误。

    同时带 TE 和 CL **不算错**：TE 优先，但转发前要删掉 CL，且响应后必须关闭
    连接（§6.1）。这个「删 + 关」由调用方处理。
    """
    te = _hdr_tokens(headers, b"transfer-encoding")
    if te:
        last = te[-1].split(b";", 1)[0].strip()
        if last != b"chunked":
            return "transfer-encoding 必须以 chunked 结尾"
        return None
    vals = []
    for v in _hdr_values(headers, b"content-length"):
        vals.extend(x.strip() for x in v.split(b","))
    vals = [v for v in vals if v]
    if not vals:
        return None
    if any(not v.isdigit() for v in vals):
        return "content-length 不是合法十进制数"
    if len(set(vals)) > 1:
        return "多个 content-length 取值不一致"
    return None


async def _read_msg_head(reader, timeout):
    """读一条消息头（状态行/请求行 + 头行），返回原始行列表；超时/断开返回 None"""
    lines = []
    while True:
        try:
            h = await asyncio.wait_for(reader.readline(), timeout=timeout)
        except (asyncio.TimeoutError, TimeoutError, ConnectionError, OSError,
                ValueError):
            # ValueError = 单行超过 StreamReader.limit（start_server 设了 1MB）。
            # 不接住的话会冒出 handler 的兜底，日志里是一条无上下文的栈，
            # 现场只知道「代理把连接断了」。
            return None
        if not h:
            return lines if lines else None
        lines.append(h)
        if h in (b"\r\n", b"\n"):
            return lines


def _down_head(head_lines, force_close=False, drop_content_length=False):
    """响应头下行前的整理：必要时把 Connection 改成 close / 去掉 CL。

    响应没有长度边界（EOF 定界）时，客户端只能靠连接关闭判断正文结束。此时若
    还告诉它 keep-alive，它会一直等下去 —— 浏览器表现就是「一直转圈」。

    `drop_content_length` 用于上游同时给了 TE 和 CL 的响应：RFC 9112 §6.3 第 3 步
    要求中间件先删掉 CL 再转发。留着它，下游会按 CL 读完就停，chunked 的结尾
    留在连接里，下一个响应必然错位。
    """
    if not force_close and not drop_content_length:
        return b"".join(head_lines)
    skip = {b"connection", b"proxy-connection"}
    if drop_content_length:
        skip.add(b"content-length")
    out = []
    for i, h in enumerate(head_lines):
        if i > 0 and h.split(b":", 1)[0].strip().lower() in skip:
            continue
        out.append(h if h.endswith(b"\r\n") else h + b"\r\n")
    while out and out[-1] in (b"\r\n", b"\n"):
        out.pop()
    out.append(b"Connection: close\r\n")
    out.append(b"\r\n")
    return b"".join(out)


# 上游连不上时的固定回包；403 专门用于「目标是本机/控制口，拒绝转发」，
# 与 502 区分开，脚本一眼能看出是被策略挡下的，不是目标服务挂了。
UPSTREAM_502 = b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
# 拒绝转发到本机/控制口目标时用 403：与「上游连不上」的 502 区分开，
# 脚本一眼能看出是被策略挡下的，不是目标服务挂了。
UPSTREAM_403 = b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"


# RFC 9110 §9.2.2：只有幂等方法才能在「请求可能已经被处理」时安全重放。
# 带请求体的请求即便方法幂等，也要正文还能重放才行 —— 这里保守地不重试。
_IDEMPOTENT_METHODS = frozenset(("GET", "HEAD", "OPTIONS", "TRACE", "PUT", "DELETE"))


async def _client_502(writer):
    """上游给不出响应时明确回 502。

    旧实现在这里直接 return：客户端收不到任何字节，只能挂到自己的超时，
    排查时看起来像「代理没响应」，而不是「上游连不上」。
    """
    try:
        writer.write(UPSTREAM_502)
        await writer.drain()
    except Exception:
        pass


def _redact_url(text):
    """日志 / 事件环 / 报告里的 URL：只保留路径与参数名，参数值一律打码。

    代理的 connect 事件会进 weaknet.log、/api/status 的事件环，并随报告
    导出给开发者。query 里的 token、一次性 code、搜索词不该跟着外发；
    但参数名要保留 —— 排查「哪个接口慢」还需要它。
    """
    s = str(text or "")
    q = s.find("?")
    if q < 0:
        return s
    base, rest = s[:q], s[q + 1:]
    if not rest:
        return base + "?"
    # 查询串到空白 / 引号为止：事件文本里 URL 后面可能还跟着说明
    end = len(rest)
    for i, ch in enumerate(rest):
        if ch in " \t\r\n\"'":
            end = i
            break
    query, tail = rest[:end], rest[end:]
    names = []
    for seg in query.split("&"):
        if seg:
            names.append(seg.split("=", 1)[0] + "=***")
    return base + "?" + "&".join(names) + tail


def _split_host_port(target, default_port=443):
    """把 `host:port` / `[v6]:port` / `host` 拆成 (host, port)。

    CONNECT 的目标可以是方括号包起来的 IPv6 字面量（RFC 3986 §3.2.2）：
    `[::1]:443`。老实现按第一个冒号切分，得到 host="["、port 解析失败 ——
    整条 IPv6 隧道路径直接不可用。

    畸形输入一律收敛到 default_port，不做「尽力猜测」：
      - 端口必须是 1..65535。`host:-1` / `host:999999` 交给下游会变成
        OverflowError（被外层 catch 成 502），日志里却是一条看似正常的
        目标 —— 排查时会被误导。
      - 方括号后面只允许 `:端口` 或什么都不跟。`[::1]evil]:443` 宽松解析
        会得到 host="::1"，等于把畸形目标当成合法回环地址；这里判无效，
        与 CtrlHostCheck 的收紧口径保持一致。
    """
    t = str(target or "").strip()

    def _port(raw):
        try:
            n = int(raw)
        except (TypeError, ValueError):
            return default_port
        return n if 1 <= n <= 65535 else default_port

    if t.startswith("["):
        end = t.find("]")
        if end < 0:
            return t, default_port
        host = t[1:end]
        rest = t[end + 1:]
        if not rest:
            return host, default_port
        if not rest.startswith(":"):
            return "", default_port
        return host, _port(rest[1:]) if rest[1:] else default_port
    if t.count(":") == 1:
        h, _, p = t.partition(":")
        return h, _port(p) if p else default_port
    # 0 个冒号（裸主机名）或 ≥2 个（没有方括号的 IPv6 字面量）：没有端口可拆
    return t, default_port


