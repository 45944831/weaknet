# -*- coding: utf-8 -*-
"""引擎模块清单与职责块映射（拆分就绪门禁的唯一真源）。

为什么需要它
------------
拆分前 `weaknet.py` 是 6241 行 / 254 个 def / 17 个职责块；拆分后门面 440 行，
31 个职责块分散在 29 个引擎模块（`ENGINE_MODULES` / `BLOCKS` 是当前真源）。
当时真正的成本不在「搬代码」，而在**门禁与打桩**：

* 5 个门禁把 `weaknet.py` 这个文件名写死了（`_t_expect.load_symbols`、
  `test_unit_no_proxy_auth` 的源码扫描、`_t_version` 的 C5、`_t_mutation`、
  `_t_exe_fresh`）。拆完它们要么直接红，要么**静默变弱**——后者更危险。
* 45 个符号被 `monkeypatch.setattr` / 直接赋值打桩。符号搬进兄弟模块后，
  Python 模块属性无法代理：补丁只改门面上的名字，兄弟模块内部仍调自己的全局，
  **测试会假绿**。

所以在动任何产品代码之前，先把「哪些模块算引擎」「每个符号归谁」变成一张
可检查的表。这个文件本身不参与打包、不被产品代码 import，只给门禁读。

设计取舍
--------
* **块用锚点符号定义，不用行号。** 行号会随任何一次增删漂移，写死等于给自己
  埋一个必然腐化的门禁。锚点是「这一块的第一个顶层定义」，代码增删不影响它。
* **拆分前 `ENGINE_MODULES` 只有一个 `weaknet.py`，现在列全 29 个引擎模块。**
  门禁按这个清单工作，而不是按 `weaknet.py` 这个名字——新增模块时在这里加一行，
  门禁自动跟上。
* **不递归、不做包目录。** `_t_version` 的 C5 用 `os.listdir(ROOT)` 取源码，
  不递归；做成 `weaknet/` 包会同时踩 C5 脱管和 5 处路径硬编码。所以拆分方向
  是根目录平铺的 `wn_*.py` 兄弟模块（见 docs/architecture.md）。**这条约束只管
  引擎**：`gui/` 是 GUI 视图层包，不进引擎清单，C5 已单独把它并进源码时间戳。
* **打桩符号必须登记归属块。** 未登记就打桩，等于门禁不知道补丁该往哪个模块
  打——这正是「假绿」的成因，所以 `tests/_t_split_ready.py` 会把它判红。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------- 引擎模块

# 参与引擎门禁的模块（相对仓库根）。
#
# **第一个必须是门面 `weaknet.py`**：`_t_expect.SRC` 与 `_t_mutation.SRC` 都取
# `ENGINE_MODULES[0]` 作兼容旧引用，真正的扫描走 `engine_paths()`。
#
# 依赖单向。模块已达 27 个，下面的拓扑序由 AST 实测（2026-12-11）：
#   wn_base, wn_conf, wn_ctrl_http, wn_http_codec, wn_ports, wn_store,
#   wn_netutil, wn_spec, wn_notes, wn_state, wn_metrics, wn_proc, wn_scope,
#   wn_data, wn_loops, wn_preset, wn_session, wn_http, wn_identity,
#   wn_sysproxy, wn_proxy, wn_snapshot, wn_ctrl, wn_share, wn_ctrl_api,
#   wn_serve, weaknet（排在前的被排在后的依赖，如 wn_data 依赖 wn_metrics）。
# 下方登记顺序只是书写顺序，**不是**拓扑序，不要拿它判反向边。
# 真正的不变量是：DAG 无环 + 无 wn_* import weaknet。
# 全部 `wn_*.py` 都**不 import weaknet**——这正是解掉循环依赖的关键：
# 以前 `wn_spec` / `wn_proc` 反向 `import weaknet as W`，而门面在模块级
# `from wn_spec import ...`，谁先被 import 都会拿到 partially initialized module。
#
# 不要把 gui/*.py / report_gen.py 等放进这里：它们不在 _t_exe_fresh 的比对
# 范围，也不在 _t_expect 的符号登记基线里（gui/ 只参与 C5 的产物时间戳）。
ENGINE_MODULES = ["weaknet.py", "wn_conf.py", "wn_base.py", "wn_spec.py",
                  "wn_state.py", "wn_proc.py", "wn_scope.py", "wn_preset.py",
                  "wn_data.py", "wn_http.py", "wn_http_codec.py", "wn_metrics.py",
                  "wn_session.py", "wn_store.py", "wn_notes.py", "wn_ports.py", "wn_sysproxy.py", "wn_ctrl_http.py", "wn_loops.py", "wn_proxy.py", "wn_rules.py", "wn_tun.py", "wn_netutil.py", "wn_identity.py", "wn_snapshot.py", "wn_ctrl.py", "wn_share.py", "wn_ctrl_api.py", "wn_serve.py"]

# 门面模块：serve/main 已下沉到 wn_serve.py，门面 re-export 全部旧符号，
# 使 `import weaknet` / `import weaknet as W` 的既有调用路径零改动。
FACADE = "weaknet.py"


def engine_paths():
    """引擎模块的绝对路径列表（按 ENGINE_MODULES 顺序）。"""
    return [ROOT / m for m in ENGINE_MODULES]


def engine_relpaths():
    """引擎模块的相对路径列表，供门禁打印与比对用。"""
    return list(ENGINE_MODULES)


# ---------------------------------------------------------------- 职责块

# (块名, 锚点符号, 目标模块, 职责说明)
#
# 锚点 = 该块的第一个顶层定义。块的行区间由 _t_split_ready 按「下一个锚点的
# 行号 - 1」算出，所以增删代码不会让映射失效，只有新增顶层定义才会。
#
# 目标模块 = 拆分后这一块归属的模块。拆分前全部指向 weaknet.py，
# 现在已逐块落到各 wn_*.py；门面只保留少量胶水块。
BLOCKS = [
    ("L0 头部常量/端口", "_tcp_nodelay", "wn_netutil.py",
     "TCP_NODELAY、GC/定时器调优、find_free_port/is_weaknet_running 端口探测"),
    ("L0 Win32 底座", "IS_WIN", "wn_base.py",
     "平台开关、ctypes 绑定、TCP 连接表与进程快照、公共时钟、"
     "日志落盘（log/_LogSink/LOG_FILE）与 FROZEN"),
    ("L0 进程名反查", "_pid_exe_name", "wn_proc.py",
     "ctypes 调 Win32 连接表反查进程名（_tcp_pid_map / proc_name_of_peer）"),
    ("L1 规格常量", "DEFAULT_PROXY_PORT", "wn_conf.py",
     "spec/spec.json 载入结果与派生常量、默认端口"),
    ("L1 规格判定", "limit_item_name", "wn_spec.py",
     "默认档、LossState、丢包与限速判定、组合文档串"),
    ("L1 文案与时长格式", "combo_doc_parts", "wn_notes.py", "纯文案与时长格式，无运行状态"),
    ("L1 组合文档/预设/组合存储", "build_preset_profile", "wn_preset.py",
     "组合说明文案、用户预设与组合的增删改查与落盘"),
    ("L1 全局状态 G", "G", "wn_state.py",
     "50 个类属性做单例容器：profile/计数/缓存/接管范围/共享状态"),
    ("L1 接管范围 + 事件环", "scope_hit", "wn_scope.py",
     "scope_hit/set_scope 范围判定、log_event 事件环、nap 可打断 sleep"),
    ("L1 门面常量与 re-export 胶水", "can_bind", "weaknet.py",
     "BYPASS_PROFILE 直通档常量 + 下沉模块的 re-export 语句（无业务逻辑）"),
    ("L0 端口探测", "can_bind", "wn_ports.py", "共享端口占用探测，无反向导入"),
    ("L2 系统代理 sysproxy", "SYSPROXY_STATE_NAME", "wn_sysproxy.py",
     "接管记账文件名与注册表字段全集、注册表读写、残留检测与还原、锁、"
     "set_sysproxy 接管与释放"),
    ("L3 数据面（桶/上下文/延迟线/管道/隧道）", "Bucket", "wn_data.py",
     "令牌桶 Bucket、ConnCtx、DelayLine 延迟线、pipe 转发、run_tunnel"),
    ("L3 转发目标校验", "_forbidden_target_ports", "wn_http.py",
     "禁止转发的目标端口、回环/控制口判定、主机解析与 IP 字面量判断（纯函数）"),
    ("L3 HTTP 协议层", "_rewrite_origin_request", "wn_http_codec.py",
     "请求改写、头解析、响应成帧、keep-alive 判定、报文体转发"),
    ("L3 HTTP 中继", "_forward_req_body", "wn_http.py", "正文转发与 keep-alive 生命周期"),
    ("L3 RTT 往返采样", "RttTracker", "wn_metrics.py", "一次往返计时器：上行首读打点、下行写尽结算 RTT 样本"),
    ("L3 写出指标", "_record_stage", "wn_metrics.py", "分阶段指标与成功写出计量"),
    ("L1 原子存储", "atomic_write", "wn_store.py", "原子替换、跨进程事务锁"),
    ("L3 代理入口", "read_proxy_headers", "wn_proxy.py",
     "请求头读取上限、handle_proxy：CONNECT 隧道与普通 HTTP 转发入口"),
    ("L3 按目标规则", "normalize_rule", "wn_rules.py",
     "按主机/端口挑选连接参数；连接级故障别名映射到已有引擎动作"),
    ("L2 Windows 整机接管（TUN）", "parse_ipv4", "wn_tun.py",
     "WinDivert 抓包解析、TCP RST 构造、过滤器与包级损伤引擎 TunEngine/TunRunner"),
    ("L2 TUN 驱动后端与生命周期", "WinDivertBackend", "wn_tun.py",
     "WinDivert ctypes 后端、probe/find_windivert 与 enable/disable/status 单实例"),
    ("L4 后台循环", "flap_loop", "wn_loops.py",
     "flap_loop 抖动、idle_reap_loop 空闲回收（打桩打 wn_loops）"),
    ("L4 运行时控制（场景/组合/限速/重启）", "set_profile", "wn_ctrl.py",
     "set_profile/select_scene、组合播放、set_limit、restart_proxy"),
    ("L4 设置与身份", "_settings_file", "wn_identity.py",
     "设置文件读写、clean_name、ensure_identity、分享 PIN（打桩打 wn_identity）"),
    ("L4 局域网共享与发现", "_DiscoverProtocol", "wn_share.py",
     "UDP 发现协议、广播存在、收件箱、推送给对端、handle_share（块内 5 符号打 SH）"),
    ("L5 会话统计", "full_fault_counts", "wn_session.py",
     "故障计数、测试会话、status_payload 状态载荷"),
    ("L5 状态快照", "snapshot_status", "wn_snapshot.py",
     "引擎线程生成状态快照（GUI /api/status 同源）"),
    ("L5 控制 HTTP 编解码", "HttpError", "wn_ctrl_http.py",
     "HTTP framing、JSON 响应与来源校验，无运行状态"),
    ("L5 控制路由服务", "ctrl_host_ok", "wn_ctrl_api.py",
     "控制口请求体解析、_route 路由表、30 个 _h_* 处理函数、handle_ctrl"),
    ("L5 入口 serve/main", "serve", "wn_serve.py",
     "serve 启动、慢回调探针、main 入口（__main__ 留门面）"),
]

# 块行数上限：超过就判红，防止单块继续膨胀。
# 当前最大块 703 行（L1 组合存储，已在 wn_preset.py），留 97 行余量。
BLOCK_MAX_LINES = 800


def block_anchor_map():
    """{锚点符号: (块名, 目标模块)}"""
    return {anchor: (name, mod) for name, anchor, mod, _desc in BLOCKS}


def block_of(anchor):
    """锚点 → (块名, 目标模块)；未登记返回 (None, None)。"""
    m = block_anchor_map()
    return m.get(anchor, (None, None))


# ---------------------------------------------------------------- 打桩符号

# monkeypatch.setattr(W, "符号", ...) 打到引擎模块属性上的全部符号。
#
# 每一项：(符号, 归属块锚点, 说明)。归属块必须真的定义这个符号，
# _t_split_ready 会校验——否则「补丁打错模块」这件事没人能发现。
#
# 拆分时这张表是**迁移清单**：符号搬进哪个模块，测试里的 setattr 就要改成
# 打那个模块（或由门面 re-export 且确认兄弟模块内部不再直接引用它）。
PATCHED = [
    # ---- L0 头部常量/日志/端口 ----
    ("IS_WIN", "IS_WIN", "平台判定（定义在 wn_base）；打桩用来模拟非 Windows 分支"),
    ("LOG_FILE", "IS_WIN", "日志落盘路径（2026-12-10 随日志层下沉到 wn_base）"),
    ("_LOG_SINK", "IS_WIN", "日志 sink 对象，测试里换成收集器（读它的 log() 在 wn_base）"),
    ("can_bind", "can_bind", "端口占用探测（定义在 wn_ports）；测试里换成假实现"),
    ("find_free_port", "_tcp_nodelay", "端口顺延，测试里换成固定值"),
    ("log", "IS_WIN", "日志函数；文件内 54 处调用，跨块风险最高（2026-12-10 下沉到 wn_base）"),
    ("time", "IS_WIN", "模块级 time 引用（定义在 wn_base）；打桩用来冻结时钟"),
    # ---- L0 进程名反查 ----
    ("_kernel32", "IS_WIN", "ctypes Win32 句柄（定义在 wn_base 的 if IS_WIN 块）；_pid_exe_name 打桩 5 处"),
    ("_tcp_rows", "IS_WIN", "连接表读取结果（定义在 wn_base 的 if IS_WIN 块）；list_procs 打桩 1 处"),
    ("_proc_name_of_peer_async", "_pid_exe_name", "异步反查进程名（wn_proc.py）"),
    ("_pid_exe_name", "_pid_exe_name", "PID → exe 名（wn_proc.py）；缓存命中用例打桩验证不再查系统 API"),
    ("nap", "scope_hit", "可打断的睡眠（wn_scope.py）；黑洞隧道用例替换成瞬时返回"),
    ("flush_logs", "IS_WIN", "日志刷盘（wn_base.py）；关闭流程用例验证确实被调用"),
    ("push_to_peer", "_DiscoverProtocol", "向对端推送（wn_share.py）；GUI 推送用例替换成记录器"),
    ("resolve_inbox", "_DiscoverProtocol", "处理收件箱条目（wn_share.py）；覆盖率第三档单测打门面替身"),
    ("set_share_pin", "_settings_file", "设置共享 PIN（wn_identity.py）；覆盖率第三档单测打门面替身"),
    ("set_allow_legacy", "_settings_file", "旧版推送开关（wn_identity.py）；覆盖率第三档单测打门面替身"),
    # ---- L1 规格载入与参数表 ----
    ("MAX_INBOX", "DEFAULT_PROXY_PORT", "收件箱上限常量（定义在 wn_conf）"),
    # ---- L1 组合文档/预设/组合存储 ----（2026-12-10 整块下沉到 wn_preset.py：
    # 这 6 个符号是 wn_preset 的全局/函数，必须打 P（import wn_preset as P），
    # 打门面 W 只改副本，内部调用读不到 → 测试假绿）
    ("_PRESET_FILES", "build_preset_profile", "预设文件候选路径（wn_preset 的可变全局）"),
    ("_preset_files", "build_preset_profile", "预设文件路径（wn_preset）"),
    ("_seeded", "build_preset_profile", "种子标记（wn_preset 的可变全局）"),
    ("find_combo", "build_preset_profile", "按 id 查组合（wn_preset）"),
    ("scene_profile", "build_preset_profile", "按 key 取场景参数（wn_preset）"),
    ("get_combos", "build_preset_profile", "组合列表（wn_preset）"),
    ("upsert_combo", "build_preset_profile", "新增/更新组合（wn_preset）"),
    ("upsert_user_preset", "build_preset_profile", "新增/更新自定义环境（wn_preset）；收件箱重试用例打桩模拟失败"),
    ("combo_playable_steps", "build_preset_profile", "组合可播段过滤（wn_preset）；跨段冷却单测替换为固定步表"),
    ("delete_combo", "build_preset_profile", "删除组合存储（wn_preset）；停播收口用例打桩验证只删存储"),
    # ---- L1 全局状态 G + 接管范围 + 事件 ----
    ("log_event", "scope_hit", "事件环写入；报告与 GUI 都读它"),
    # ---- L2 系统代理 sysproxy ----
    ("_reg_current", "SYSPROXY_STATE_NAME", "读注册表当前值"),
    ("_sysproxy_state_write", "SYSPROXY_STATE_NAME", "写状态文件"),
    ("_sysproxy_sidecar", "SYSPROXY_STATE_NAME", "状态文件路径"),
    ("_notify_proxy_changed", "SYSPROXY_STATE_NAME", "通知代理已变更"),
    ("_pid_alive", "SYSPROXY_STATE_NAME", "进程存活判定"),
    ("_sysproxy_lock_acquire", "SYSPROXY_STATE_NAME", "接管锁"),
    ("_sysproxy_takeover", "SYSPROXY_STATE_NAME", "执行接管"),
    ("_sysproxy_disable_only", "SYSPROXY_STATE_NAME", "只关不还原"),
    ("set_sysproxy", "SYSPROXY_STATE_NAME", "接管/释放入口"),
    # ---- L3 按目标规则 ----
    ("RULES", "normalize_rule", "规则表单例（wn_rules）；TUN 域名规则单测注入命中规则"),
    # ---- L3 数据面 ----
    ("DelayLine", "Bucket", "延迟线类；打桩替换整个类"),
    ("pipe", "Bucket", "双向转发管道"),
    ("task_failed", "Bucket", "任务失败回调"),
    # ---- L4 后台循环 ----
    ("TUNNEL_IDLE_SEC", "flap_loop", "隧道空闲超时（定义在回收循环旁，idle_reap_loop 读它）"),
    ("IDLE_REAP_INTERVAL", "flap_loop", "空闲回收间隔"),
    # ---- L4 运行时控制 ----
    ("set_profile", "set_profile", "切参数档"),
    ("stop_combo", "set_profile", "停掉组合播放（wn_ctrl）；删组合收口用例打桩验证停播顺序"),
    ("_sleep_step", "set_profile", "组合每段等待（wn_ctrl）；组合会话用例替换成立刻返回"),
    # ---- L4 设置与身份 ----
    ("_settings_file", "_settings_file", "设置文件路径"),
    # ---- L4 局域网共享与发现 ----
    ("_bind_discover", "_DiscoverProtocol", "绑定发现端口"),
    ("_broadcast_presence", "_DiscoverProtocol", "广播存在"),
    ("discovery_loop", "_DiscoverProtocol", "发现循环"),
    ("receive_share", "_DiscoverProtocol", "收分享载荷"),
    ("_post_share", "_DiscoverProtocol", "向对端 POST"),
    ("_lan_netmask", "_DiscoverProtocol", "本机子网掩码查询（wn_share）；广播地址单测注入指定掩码"),
    ("start_sharing", "_DiscoverProtocol", "启动分享（wn_share，serve 裸名调用打门面）"),
    # ---- L5 控制口 HTTP 服务 ----
    ("ctrl_host_ok", "ctrl_host_ok", "控制口来源校验"),
    # ---- L2 Windows 整机接管（TUN）----
    ("is_admin", "parse_ipv4", "管理员判定（wn_tun）；单测替换成恒真/恒假"),
    ("MAX_FLOWS", "parse_ipv4", "流表上限；单测压到 2 条验证淘汰"),
    ("MAX_HELD", "parse_ipv4", "乱序押包上限；单测压到 1 验证尾释放"),
    ("MAX_QUEUE_PACKETS", "parse_ipv4", "队列包数上限；单测压到 1 验证尾丢弃"),
    ("MAX_QUEUE_BYTES", "parse_ipv4", "队列字节上限；单测压到 50 字节验证尾丢弃"),
]


def patched_map():
    """{符号: (归属块锚点, 说明)}"""
    return {sym: (anchor, why) for sym, anchor, why in PATCHED}


# ---------------------------------------------------------------- 硬编码清单

# 把 weaknet.py 这个**文件名**写死的地方。拆分后这些位置必须逐个改成读
# ENGINE_MODULES，否则门禁会红或静默变弱。_t_split_ready 会校验它们没有
# 漏改（按「引擎模块清单里出现的文件名」判断，而不是按 weaknet.py 字面量）。
#
# 每一项：(文件, 用途, 现在的写法, 拆分后必须怎么做)
HARDCODED = [
    ("tests/_t_expect.py", "符号登记基线（X4 镜像 / X5 过期判定）",
     "SRC = ROOT / 'weaknet.py'，load_symbols 只扫这一个文件的 AST",
     "改为遍历 engine_paths()，符号集合是全部引擎模块的并集"),
    ("tests/test_unit_no_proxy_auth.py", "「代理层无鉴权」源码级兜底",
     "只读 weaknet.py 文本，扫 Proxy-Authorization",
     "改为遍历全部引擎模块——否则拆分后这条产品承诺静默失效"),
    ("tests/_t_version.py", "C5 产物比源码新",
     "os.listdir(ROOT) 取根目录 *.py，不递归",
     "必须包含全部引擎模块；做包目录会脱离检查（所以不做包）"),
    ("tests/_t_mutation.py", "变异测试",
     "SRC = ROOT / 'weaknet.py'，TARGETS 的 qualname 只在这一个文件里找",
     "改为按引擎模块逐个定位函数；变异得分需重跑基线"),
    ("tests/_t_exe_fresh.py", "EXE 内嵌引擎与源码一致",
     "只比对 PYZ 里的 weaknet 模块 code object",
     "改为比对全部引擎模块"),
    ("tests/_eng_sub.py", "子进程引擎探针",
     "按路径引用 weaknet.py",
     "改为按 ENGINE_MODULES"),
    ("tools/perf_profile.py", "性能采样",
     "按路径引用 weaknet.py",
     "改为按 ENGINE_MODULES"),
]
