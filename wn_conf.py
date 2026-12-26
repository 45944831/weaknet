# -*- coding: utf-8 -*-
"""规格常量底座：`spec/spec.json` 的载入结果与派生常量。

**本模块零兄弟依赖**——只 import 标准库，不 import `weaknet`、不 import 任何
`wn_*`。它是解循环依赖的地基：

    wn_conf.py          零依赖（本文件）
      ↑
    wn_spec.py          规格判定纯函数（LossState / loss_rate / limit_item_name）
      ↑
    weaknet.py          门面，re-export 全部符号

拆出来之前，`wn_spec.py` 是 `import weaknet as W` 再去读 `W.COMBO_SPEC` 的，
而 `weaknet.py` 又在模块级 `from wn_spec import COMBO_DOC` —— 两边互为上游。
只要有人先 `import wn_spec`（而不是先 `import weaknet`），就会拿到
`partially initialized module`。把常量下沉后这个环消失：`wn_spec` 只依赖本模块。

**为什么这些常量不能继续留在门面**：它们被 `wn_spec` 在**模块级**求值
（`COMBO_DOC = COMBO_DOC_SEP.join(...)`），不是函数体内。模块级求值意味着
import 时就要求值，那就必须能在 import 期拿到 —— 只有零依赖模块做得到。

外部用法不变：`weaknet.py` 把这里的符号全部 re-export，`W.NAME_MAX` / `W.COMBO_SPEC`
照旧可用。这些符号**没有一个**在测试里被打桩（见 `tests/_engine_modules.py` 的
`PATCHED`），所以下沉对打桩语义零影响。
"""
import hashlib
import json
from pathlib import Path

# 单位口径的**单一真值**：1 kbps = 1024 bit/s（与 docs/precision.md、
# 采集数据集 note、性能门禁的测量公式一致）。历史上令牌桶用 1024、
# 超时估算和 test_perf.py 用 1000，同一档位在测量侧被系统性低估 2.4%，
# 现在统一到这里，改口径只需改这一个常量。
#
# 2026-12-10 从门面头部下沉：`Bucket.sync` 与 `wn_http` 的 `http_keepalive_relay`
# 都要在模块级 import 期之后立刻用到它，留在门面就迫使两个下游模块反向 import。
BITS_PER_KBPS = 1024.0

# 默认端口只在这里定义一次：CLI 参数默认值、G 的初始值、系统代理还原
# 的匹配串、控制口/共享口的「禁止转发」判定都引用它，避免四处硬编码漂移。
# 放在本模块是为了让 `wn_state`（G 的初始值）不必反向 import 门面。
DEFAULT_PROXY_PORT = 8888
DEFAULT_CTRL_PORT = 8899

# TCP 共享端口（接收别人推送用）。2026-12-10 从 L4 共享块下沉：
# `_forbidden_target_ports()`（wn_http 的目标校验）要把它列进「绝不该被转发」
# 的黑名单，而它原来定义在 L4 —— 那是 wn_http → L4 的反向边。
SHARE_PORT = 8900

SPEC_PATH = Path(__file__).resolve().parent / "spec" / "spec.json"
try:
    _SPEC_BYTES = SPEC_PATH.read_bytes()
    SPEC = json.loads(_SPEC_BYTES.decode("utf-8"))
except Exception as e:
    raise RuntimeError("规格文件读取失败：%s（%s）" % (SPEC_PATH, e))

SPEC_HASH = hashlib.sha256(_SPEC_BYTES).hexdigest()[:8]
PRESETS = {p["key"]: (p["name"], p["cat"], dict(p.get("params") or {}))
           for p in SPEC["presets"]}
PRESET_SHORT = {p["key"]: p.get("short") or p["name"] for p in SPEC["presets"]}
PRESET_NOTES = dict(SPEC["notes"])
PARAM_SPECS = [dict(p) for p in SPEC["params"]]
PARAM_DEFAULTS = {p["key"]: p["default"] for p in PARAM_SPECS}
# 参数下限：目前只有「丢包突发」不是 0（0 块没有意义）。单独给一份是为了
# 不动 FIELDS 的元组结构 —— 那份结构被 GUI 与多个测试按 4 元组解包。
PARAM_MINS = {p["key"]: int(p.get("min", 0) or 0) for p in PARAM_SPECS}
PARAM_NOTES = dict(SPEC["param_notes"])
# 接管范围：Windows 与 Android 各一句，都来自 spec.json 的 scope 段。
# 分开写是因为两端能力本来就不同（Windows 只有 TCP 代理，Android 有 TUN），
# 合成一句必然有一端说错 —— 而这句话恰恰是用来防止误读结论的。
SCOPE_WIN = (SPEC.get("scope") or {}).get("win", "")
SCOPE_ANDROID = (SPEC.get("scope") or {}).get("android", "")
PROF_LIMITS = {p["key"]: int(p["max"]) for p in PARAM_SPECS}
DEFAULT_PROFILE_NAME = PRESETS.get("direct", ("直连（不限制）",))[0]

# 出厂默认：首次启动时一次性写进「我的自定义」与「弱网组合」的示例条目。
# 与内置预设同在 spec.json 里，Windows 直读、Android 由 gen_spec.py 生成常量，
# 两端拿到的名字和参数永远不会漂移。seed 改一次才会重新注入一轮（见 _ensure_seeded）。
DEFAULTS = SPEC["defaults"]
DEFAULT_SEED = str(DEFAULTS["seed"])
DEFAULT_SCENES = DEFAULTS["scenes"]
DEFAULT_COMBOS = DEFAULTS["combos"]

COMBO_SPEC = SPEC["combo"]
MAX_COMBO_STEPS = int(COMBO_SPEC["max_steps"])
STEP_MAX_MINUTES = int(COMBO_SPEC["max_minutes"])
STEP_MAX_SECONDS = int(COMBO_SPEC["max_seconds"])

CLOSED_LOOP_SPEC = SPEC["closed_loop"]
CL_WINDOW_SEC = int(CLOSED_LOOP_SPEC["window_sec"])
CL_MIN_SAMPLES = int(CLOSED_LOOP_SPEC["min_samples"])
CL_COOLDOWN_SEC = int(CLOSED_LOOP_SPEC["cooldown_sec"])
CL_METRICS = tuple(CLOSED_LOOP_SPEC["metrics"])
CL_OPS = tuple(CLOSED_LOOP_SPEC["ops"])
CL_ACTIONS = tuple(CLOSED_LOOP_SPEC["actions"])
# 下行吞吐字节采样节拍（秒）：固定间隔记累计字节，防止高吞吐把 300 点挤成零点几秒
BYTES_SAMPLE_STEP_SEC = 0.2

SHARE_SPEC = SPEC["share"]
SHARE_VER = int(SHARE_SPEC["ver"])
PIN_LEN = int(SHARE_SPEC["pin_len"])
MAX_INBOX = int(SHARE_SPEC["inbox_max"])
MAX_SHARED_STEPS = int(SHARE_SPEC["max_shared_steps"])

# 自定义场景 / 弱网组合的「取名」上限（字符数，中文一个算一个）。
# 只管用户起的这两类名字：内置预设的显示名最长 14 字（如「弱 Wi-Fi（隔墙/远端）」），
# 设备昵称走 clean_name（24 字），都不归这里管。
NAME_MAX = int(SPEC["name_max"])
