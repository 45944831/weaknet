# -*- coding: utf-8 -*-
"""WeakNet 控制口 Python SDK：把 HTTP 接口包成函数调用，供 CI/自动化脚本用。

为什么是薄封装
--------------
控制接口的真源是 `wn_ctrl_api.py` 的路由表；这里**不复制任何判定逻辑**
（场景怎么选、参数怎么夹、TUN 怎么开都在引擎侧），只负责拼 URL、发 JSON、
解析响应、把异常变成可读错误。行为真值仍在服务端，SDK 不会与它漂移。

零门槛：默认连本机 `127.0.0.1:8899`，无鉴权、无 token、无配置向导。
`host`/`port` 只在显式传入时改变，便于脚本指向局域网地址（局域网访问仍由
引擎侧的开关控制，SDK 不绕过它）。标准库实现，无第三方依赖。

用法
----
    from wn_client import WeakNetClient
    c = WeakNetClient()                 # 127.0.0.1:8899
    print(c.status()["limit_on"])       # 查询
    c.select_preset("4g_lte")           # 选场景
    c.set_limit(True)                   # 开启限速
    c.set_profile({"down_kbps": 500, "latency_down_ms": 100})
    c.stop()                            # 恢复直连
"""
import json
import urllib.error
import urllib.request

from wn_conf import DEFAULT_CTRL_PORT

DEFAULT_HOST = "127.0.0.1"


class ControlError(Exception):
    """控制口不可达 / 非 2xx / 响应非法。调用方据此判 CI 输入错误。"""

    def __init__(self, message, status=None, path=None):
        self.status = status
        self.path = path
        super().__init__(message)


class WeakNetClient:
    """控制口客户端。所有方法同步、无状态，连接参数只在构造时给一次。"""

    def __init__(self, host=DEFAULT_HOST, port=DEFAULT_CTRL_PORT, timeout=5.0):
        self.host = host
        self.port = int(port)
        self.timeout = float(timeout)
        self.base = "http://%s:%d" % (self.host, self.port)

    def _request(self, path, method="GET", data=None):
        url = self.base + path
        body = (json.dumps(data, ensure_ascii=False).encode("utf-8")
                if data is not None else None)
        headers = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            # URL 由构造参数显式给出（默认 http://127.0.0.1:8899），不取自动态输入；
            # 控制口本身无鉴权是产品红线，scheme 限制交给调用方，这里只发请求。
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # nosec B310
                raw = resp.read()
        except urllib.error.HTTPError as e:
            raise ControlError("控制口 %s %s 返回 HTTP %s" % (method, path, e.code),
                               status=e.code, path=path) from e
        except Exception as e:
            raise ControlError("控制口 %s %s 不可达：%s" % (method, path, e),
                               path=path) from e
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as e:
            raise ControlError("控制口 %s 响应不是 JSON：%s" % (path, e), path=path) from e

    # 查询（GET / 无 body 的路由）
    def status(self):
        return self._request("/api/status")

    def params(self):
        return self._request("/api/params")

    def presets(self):
        return self._request("/api/presets")

    def rules(self):
        return self._request("/api/rules")

    def tun_status(self):
        return self._request("/api/tun")

    # 控制（POST；布尔参数严格校验，避免 bool("false") == True 把「关」执行成「开」）
    def set_limit(self, enable):
        if not isinstance(enable, bool):
            raise ValueError("enable 必须是 bool（避免 'false' 被当成 True）")
        return self._request("/api/run", "POST", {"enable": enable})

    def stop(self):
        return self._request("/api/stop", "POST", {})

    def set_profile(self, params, name=None):
        if not isinstance(params, dict):
            raise ValueError("params 必须是参数字典")
        data = dict(params)
        if name is not None:
            data["name"] = name
        return self._request("/api/profile", "POST", data)

    def select_preset(self, key):
        return self._request("/api/preset", "POST", {"key": str(key)})

    def set_rules(self, rules):
        if not isinstance(rules, list):
            raise ValueError("rules 必须是数组")
        return self._request("/api/rules", "POST", {"rules": rules})

    def set_tun(self, enable):
        if not isinstance(enable, bool):
            raise ValueError("enable 必须是 bool")
        return self._request("/api/tun", "POST", {"enable": enable})
