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
from contextlib import contextmanager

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

    # 组合 / 自定义场景 / 范围 / 共享（与 wn_ctrl_api 路由一一对应，不复制判定逻辑）
    def combos(self):
        return self._request("/api/combos")

    def upresets(self):
        return self._request("/api/upresets")

    def scope(self):
        return self._request("/api/scope")

    def targets(self):
        return self._request("/api/targets")

    def peers(self):
        return self._request("/api/peers")

    def inbox(self):
        return self._request("/api/inbox")

    def share_status(self):
        return self._request("/api/share/status")

    def save_user_preset(self, name, profile, pid=None):
        if not isinstance(profile, dict):
            raise ValueError("profile 必须是参数字典")
        body = {"name": str(name), "profile": dict(profile)}
        if pid is not None:
            body["id"] = str(pid)
        return self._request("/api/upreset", "POST", body)

    def delete_user_preset(self, pid):
        return self._request("/api/upreset/del", "POST", {"id": str(pid)})

    def save_combo(self, name, steps, loop=False, trigger=None, cid=None):
        """保存组合；trigger=None 保留已有规则（老入口语义），显式 {} 清空规则。"""
        if not isinstance(steps, list):
            raise ValueError("steps 必须是数组")
        body = {"name": str(name), "loop": bool(loop), "steps": steps}
        if trigger is not None:
            body["trigger"] = trigger
        if cid is not None:
            body["id"] = str(cid)
        return self._request("/api/combo", "POST", body)

    def delete_combo(self, cid):
        return self._request("/api/combo/delete", "POST", {"id": str(cid)})

    def play_combo(self, cid):
        """选中并播放一支弱网组合；删当前组合会由引擎统一收口停播并回直连。"""
        key = str(cid)
        if not key.startswith("c:"):
            key = "c:" + key
        return self.select_preset(key)

    def set_scope(self, mode, items=None):
        return self._request("/api/scope", "POST",
                             {"mode": str(mode), "list": list(items or [])})

    def set_sysproxy(self, enable):
        if not isinstance(enable, bool):
            raise ValueError("enable 必须是 bool")
        return self._request("/api/sysproxy", "POST", {"enable": enable})

    def export_config_template(self, include_rules=False):
        """从控制口导出配置模板（与 GUI 配置模板、CLI tools/wn_config.py 共用真源）。"""
        import wn_config_tpl as TPL
        return TPL.export_config(self.base, timeout=self.timeout,
                                 include_rules=bool(include_rules))

    def import_config_template(self, bundle, allow_other_spec=False):
        """校验并下发模板；与 GUI/CLI 同一套白名单与 spec_hash 校验。"""
        import wn_config_tpl as TPL
        TPL.validate(bundle, allow_other_spec=bool(allow_other_spec))
        plan = TPL.import_plan(bundle, include_rules=bool(bundle.get("rules")))
        return TPL.apply_plan(plan, self.base, timeout=self.timeout,
                              poster=lambda path, body: self._request(path, "POST", body))

    def push_share(self, peer, item_ids=None, combo_ids=None, include_rules=False):
        """向局域网对端推送场景/组合；include_rules 默认 False，不静默覆盖对方规则。"""
        body = {"peer": peer, "ids": list(item_ids or []),
                "combo_ids": list(combo_ids or [])}
        if include_rules:
            body["include_rules"] = True
        return self._request("/api/push", "POST", body)

    @contextmanager
    def limited(self, profile=None, preset_key=None):
        """上下文内开启弱网，退出（含异常）必定 stop() 恢复直连，避免 CI 遗留限速。"""
        if preset_key is not None:
            self.select_preset(preset_key)
        elif profile is not None:
            self.set_profile(profile)
        self.set_limit(True)
        try:
            yield self
        finally:
            self.stop()
