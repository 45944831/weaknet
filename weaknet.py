# -*- coding: utf-8 -*-
"""
WeakNet —— App 弱网测试工具（本地代理式弱网模拟器）

能力：
  - 延迟 / 抖动（上行、下行独立控制）
  - 带宽限速（令牌桶，上行、下行独立）
  - 丢包（表现为传输卡顿 / 停顿）
  - 随机断连（传输中途连接被掐断）
  - 黑洞超时（请求发出后无任何响应）
  - DNS 故障（域名解析失败）
  - 立即拒连（模拟完全断网）
  - 周期性断网（模拟基站切换 / Wi-Fi 与 4G 切换）
  - 内置 Wi-Fi / 4G / 4G 弱网 / 5G / 高铁 / 电梯 / 高丢包 / 高延迟等 17 种预设场景
  - 桌面 GUI（weaknet_gui.py）实时配置与监控；控制端口默认 http://127.0.0.1:8899（仅提供 /api）

用法：
  python weaknet.py [--host 127.0.0.1] [--proxy-port 8888] [--ctrl-port 8899]
  测试设备（手机/电脑/App）将 HTTP(S) 代理指向 本机IP:代理端口 即可生效。
"""

import wn_ports
import asyncio
import atexit
import os
import sys
import time  # noqa: F401  —— 测试冻结时钟打 W.time
import traceback

# 单位口径的**单一真值**：1 kbps = 1024 bit/s（与 docs/precision.md、
# 采集数据集 note、性能门禁的测量公式一致）。历史上令牌桶用 1024、
# 超时估算和 test_perf.py 用 1000，同一档位在测量侧被系统性低估 2.4%，
# 现在统一到这里，改口径只需改这一个常量。
#
# 2026-12-10 下沉到 wn_conf（零依赖）：`Bucket`（wn_data）与 `_send_down`
# （wn_http）都在模块内直接用，留在门面会让它们反向 import。这里 re-export
# 保证 `W.BITS_PER_KBPS` 的旧路径不变。
from wn_conf import (  # noqa: E402,F401
    BITS_PER_KBPS, DEFAULT_CTRL_PORT, DEFAULT_PROXY_PORT, SHARE_PORT)

# 日志层与 FROZEN 已下沉到 wn_base（零依赖底座）：本模块 54 处裸名 log(...)
# 调用、以及 serve/atexit 里的 flush_logs，全靠这里 re-export。
# **这些符号搬走后，打桩要打到 wn_base**（`setattr` 只改目标模块的 __dict__，
# 而 `log()` 读的是 wn_base 的 _LOG_SINK / LOG_FILE / _LogSink）——
# 见 tests/_engine_modules.PATCHED、tests/conftest.py。
from wn_ports import detect_lan_ip  # noqa: E402,F401
from wn_base import (  # noqa: E402,F401
    FROZEN, LOG_FILE, _LOG_SINK, _LogSink, _app_dir, _log_flush_loop,
    _sink_write, _warn_stderr, flush_logs, log)

# VERSION / BUILD 是版本唯一真值，GUI 标题与更新检查仍走 W.VERSION / W.BUILD。
# 门面 re-export 保持旧路径（wn_snapshot 也从这里取）。
from version import BUILD, VERSION  # noqa: E402,F401

# 打包成 EXE 后 stdout 是块缓冲，窗口里看不到任何输出 —— 强制行缓冲
try:
    sys.stdout.reconfigure(line_buffering=True)
    sys.stderr.reconfigure(line_buffering=True)
except Exception:
    pass

# Windows 定时器分辨率（钉在 Python 3.10 的关键坑）：系统默认 15.625ms 一个 tick，
# asyncio.sleep / wait_for 的实际粒度就是这个值 —— 本机实测 sleep(1ms) 睡 15.6ms、
# sleep(16ms) 睡 31ms、sleep(64ms) 睡 78ms。令牌桶的节奏睡眠与延迟注入全部被量化，
# 是带宽中位数偏高（8590 vs 8000，+7.4%）、RTT 偏高（422 vs 400ms，+5.5%）的
# 重要成分。3.11 起 time.sleep 已换高精度定时器（GH-89592），本项目钉在 3.10，
# 只能用 winmm 的 timeBeginPeriod(1) 补；Win10 2004+ 起该请求只影响本进程，
# 代价可控。WN_TIMER_RES=0 可关（省电优先时）。
_TIMER_RES_MS = 0
if sys.platform == "win32" and os.environ.get("WN_TIMER_RES", "1") != "0":
    try:
        import ctypes
        _winmm = ctypes.WinDLL("winmm")
        if _winmm.timeBeginPeriod(1) == 0:          # TIMERR_NOERROR
            _TIMER_RES_MS = 1
            atexit.register(_winmm.timeEndPeriod, 1)
    except Exception:
        pass


# ---- L0 网络工具已拆到 wn_netutil.py；门面 re-export 保持 W.xxx 用法 ----
# can_bind / find_free_port 的调用点在门面与 wn_share/wn_sysproxy 多处：
# 门面保留 can_bind 包装（内部转 wn_ports.can_bind），find_free_port 从
# wn_netutil re-export。测试打桩 target 见 tests/_engine_modules.PATCHED。
from wn_netutil import (  # noqa: F401
    _tcp_nodelay, _tune_gc, find_free_port, is_weaknet_running)

# 网页控制台（dashboard.html）已下线：控制界面只剩桌面 GUI（weaknet_gui.py）。
# 本机 HTTP 服务保留用于自动化调用（/api/...），不再提供可视化页面。


# --------------------------------------------------------------------------
# 网络参数模型
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# 进程识别：让「接管范围」精确到单个程序（仅 Windows）
#
# 背景：Windows 的系统代理是进程无关的 —— 一旦写入注册表，所有遵循代理的程序
# 都会被接管，没有办法只对某个 exe 生效。因此「只接管指定程序」只能在代理层实现：
#   accept 拿到对端端口 -> 查 TCP 连接表得 PID -> 查进程快照得 exe 名 -> 决定是否注入弱网。
# 未命中的程序走「直通」（原样转发，不受任何弱网影响），效果等同没被接管。
#
# 只用 ctypes 调系统 API，不引入任何第三方依赖（PyInstaller 打包后同样可用）。
# --------------------------------------------------------------------------

# ---- Win32 底座已下沉到 wn_base.py（零依赖）；门面 re-export 保持 W.xxx 用法 ----
#
# 为什么下沉：`wn_proc.py` 要用 `_kernel32` / `_tcp_rows` / `IS_WIN` / `time`，
# 而它以前是 `import weaknet as W` 反向读门面的 —— 门面又在模块级
# `from wn_proc import ...`，谁先被 import 都会撞 `partially initialized module`。
# 底座独立成零依赖模块后环消失：wn_conf → wn_spec → wn_state → wn_proc → weaknet。
#
# 这里用 `from wn_base import ...` 而不是让内部改写成 `B.xxx`：门面自己这 12 处
# 裸名调用查的是 `weaknet.__dict__`，`setattr(W, "_kernel32", ...)` 仍对它们生效
# （sysproxy 的 5 个打桩用例靠这个）。真正被测对象在 `wn_proc` 的那几处打桩，
# 测试已改成打 `wn_base` —— 符号搬到哪里，补丁就得打到哪里。
from wn_base import (IS_WIN, _PROC_CACHE_TTL, _PROC_MISS_GAP,  # noqa: F401
                     _TCP_LOOKUP_GAP, _TCP_LOOKUP_RETRIES)  # noqa: F401

if IS_WIN:
    from wn_base import (_iphlpapi, _kernel32, _MAX_PATH,  # noqa: F401
                         _MIB_TCPROW_OWNER_PID, _PROCESSENTRY32W,  # noqa: F401
                         _PROCESS_QUERY_LIMITED_INFORMATION,  # noqa: F401
                         _snapshot_proc_names, _tcp_rows, wt)  # noqa: F401


# ---- L0 进程名反查已拆到 wn_proc.py；门面 re-export 保持外部用法 ----
from wn_proc import (_TCP_PID_MAP_CACHE, _TCP_PID_MAP_TTL, _lookup_proc_name,  # noqa: F401
                     _pid_exe_name, _proc_name_of_peer_async, _tcp_pid_map,  # noqa: F401
                     list_procs, proc_name_of_peer)  # noqa: F401


# ---- 规格常量已下沉到 wn_conf.py（零依赖底座）；门面 re-export 保持 W.xxx 用法 ----
#
# 为什么下沉：`wn_spec.py` 的 `COMBO_DOC` 是在**模块级**求值的（`join(...)`），
# import 期就要拿到 `COMBO_SPEC`。以前它 `import weaknet as W` 反向读门面，
# 而门面又在模块级 `from wn_spec import COMBO_DOC` —— 谁先被 import 都会撞上
# 「partially initialized module」。常量放进零依赖模块后环消失。
# 这些符号都没有被测试打桩（见 tests/_engine_modules.PATCHED），下沉对打桩语义零影响。
from wn_conf import (CL_ACTIONS, CL_COOLDOWN_SEC, CL_METRICS, CL_MIN_SAMPLES,  # noqa: F401
                     CL_OPS, CL_WINDOW_SEC, CLOSED_LOOP_SPEC,  # noqa: F401
                     COMBO_SPEC, DEFAULTS, DEFAULT_COMBOS, DEFAULT_PROFILE_NAME,  # noqa: F401
                     DEFAULT_SCENES, DEFAULT_SEED, MAX_COMBO_STEPS, MAX_INBOX,  # noqa: F401
                     MAX_SHARED_STEPS, NAME_MAX, PARAM_DEFAULTS, PARAM_MINS,  # noqa: F401
                     PARAM_NOTES, PARAM_SPECS, PIN_LEN, PRESETS, PRESET_NOTES,  # noqa: F401
                     PRESET_SHORT, PROF_LIMITS, SCOPE_ANDROID, SCOPE_WIN, SHARE_SPEC,  # noqa: F401
                     SHARE_VER, SPEC, SPEC_HASH, SPEC_PATH, STEP_MAX_MINUTES,  # noqa: F401
                     STEP_MAX_SECONDS, _SPEC_BYTES)  # noqa: F401


# ---- L1 规格层已拆到 wn_spec.py；门面 re-export 保持外部 W.xxx 用法 ----
from wn_spec import (COMBO_DOC, COMBO_DOC_SEP, COMBO_EXAMPLES, COMBO_INTRO,  # noqa: F401
                     COMBO_TIPS, LossState, default_profile, has_limits,  # noqa: F401
                     limit_item_name, loss_rate, reorder_extra_delay)  # noqa: F401


# ---- L1 组合文档/预设/组合存储已拆到 wn_preset.py；门面 re-export 保持 W.xxx ----
#
# 为什么能整块搬：这一块只引用上游（wn_base 的日志、wn_conf 的常量、
# wn_spec 的判定、wn_state 的 G、wn_scope 的 log_event），没有任何一条引用
# 指向 L2~L5。`_find_preset_by_name` 原本定义在 L4 共享块，被这里的
# `_resolve_shared_step` 调用，属于 L1 → L4 的反向边，已先归位到本块内。
#
# ⚠️ `_PRESET_FILES` / `_seeded` 是 wn_preset 的**可变全局**，这里拿到的只是
# 初值副本。`setattr(W, "_PRESET_FILES", ...)` 从拆分后起不再影响内部读取，
# 测试必须打 wn_preset（见 tests/_engine_modules.PATCHED）。
#
# 门面里对这 4 个会被打桩的函数（`_preset_files` / `find_combo` / `get_combos` /
# `upsert_combo`）改用 `wn_preset.xxx()` 限定调用：裸名查的是本模块 `__dict__`，
# 只改 wn_preset 的全局时裸名仍指向旧对象，补丁会静默失效。
import wn_preset  # noqa: E402,F401
from wn_preset import (  # noqa: F401
    COMBO_KEY_PREFIX, USER_PRESET_KEY_PREFIX, _PRESET_FILES,  # noqa: F401
    _combos_payload, _dump_store, _dump_user_presets, _ensure_seeded,  # noqa: F401
    _find_combo_by_name, _find_preset_by_name, _items_payload, _new_pid,  # noqa: F401
    _norm_user_profile, _preset_files, _resolve_shared_step,  # noqa: F401
    _resolve_shared_steps, _safe_int, _seeded, _share_clean,  # noqa: F401
    _split_sentences, _store_seeded, _unique_name, build_preset_profile,  # noqa: F401
    build_user_profile, closed_loop_parts, combo_doc_parts, combo_missing_refs,  # noqa: F401
    combo_playable_steps, combo_summary, combos_using_scene, delete_combo,  # noqa: F401
    delete_user_preset, find_combo, find_user_preset, get_combos,  # noqa: F401
    get_user_presets, load_combos, load_user_presets, norm_combo_steps,  # noqa: F401
    scene_name, scene_profile, share_steps, split_param_note,  # noqa: F401
    step_seconds, step_text, upsert_combo, upsert_user_preset,  # noqa: F401
    cl_action_labels, cl_code_to_label, cl_label_to_code, cl_metric_labels)  # noqa: F401


# ---- 说明文案排版（text_layout.py）的门面 re-export ----
# 这些是纯函数、可单测，与组合存储无关。搬组合块时这段 re-export 因为夹在
# 业务代码中间被整段带走，已归位：`W.wrap_note_lines` 等旧路径必须留在门面，
# GUI 与报告层都是按 `W.xxx` 取的。
from text_layout import (  # noqa: E402,F401
    split_note_atoms, wrap_note_lines, _is_note_cjk, _is_note_word_char,
    _note_group_units, _note_units_text, _note_safe_chunks, _note_hard_split,
    _NOTE_QUOTE_PAIRS, _NOTE_NO_START, _NOTE_NO_END, _NOTE_NO_START_GLUE,
    _NOTE_WORD_CONNECT, _NOTE_SPACE_CHARS)


# --------------------------------------------------------------------------
# 全局状态
# --------------------------------------------------------------------------

# ---- 全局状态 G 已下沉到 wn_state.py（依赖 wn_conf + wn_spec，无环）----
# 门面只 import 同一个类对象，不重新定义：50 个属性靠类对象当单例容器，
# 各模块共享同一份引用才不会分叉。
from wn_state import G  # noqa: E402,F401


def can_bind(port, host="127.0.0.1"):
    """门面包装：转发 wn_ports.can_bind；门面内多处裸名调用查这里。"""
    return wn_ports.can_bind(port, host)


# ---- BYPASS_PROFILE 已下沉到 wn_spec（纯规格派生值）；门面 re-export ----
from wn_spec import BYPASS_PROFILE  # noqa: F401,E402


# ---- 接管范围 + 事件环已下沉到 wn_scope.py（依赖 wn_base + wn_state，无环）----
# 只 re-export 不改名：weaknet 内部 94 处 log_event(...) / 10 处 nap(...) 查的
# 都是本模块全局，保留同名引用后行为与拆分前一致，测试里的 setattr(W, ...)
# 与直接赋值（W.nap = instant）也继续生效。
from wn_scope import (  # noqa: E402,F401
    _CUM_FAULT_TYPES, log_event, nap, scope_hit, set_scope)


# --------------------------------------------------------------------------
# Windows 系统代理一键接管（免手动设置）
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# Windows 系统代理一键接管（免手动设置）
#
# 注册表里只有「当前代理是谁」，没有「谁改的」。所以接管状态必须自己记账，
# 否则两个后果都会真实发生：
#   1) 用户本来开着公司代理，打开本工具随即退出 —— 退出时无条件把 ProxyEnable
#      置 0，公司代理被关掉，而用户完全不知道是谁干的；
#   2) 进程被强杀后原始配置只留在内存里 —— 下次启动只能靠「回环地址 + 端口」
#      的子串去猜残留，猜错就误改别人的代理，猜漏就整机断网。
# 记账文件 weaknet_sysproxy.json 与 weaknet_settings.json 同目录。
# --------------------------------------------------------------------------

from wn_sysproxy import (  # noqa: F401
    SYSPROXY_STATE_NAME,
    SYSPROXY_LOCK_NAME,
    SYSPROXY_REGS,
    SYSPROXY_ROUTE_REGS,
    SYSPROXY_OVERRIDE,
    _REG_PATH,
    _sysproxy_sidecar,
    _reg_snapshot,
    _reg_current,
    _reg_same,
    _reg_same_after_refresh,
    _notify_proxy_changed,
    _sysproxy_state_read,
    _sysproxy_state_write,
    _sysproxy_state_clear,
    _pid_alive,
    _sysproxy_lock_acquire,
    _sysproxy_lock_release,
    sysproxy_enabled,
    _sysproxy_owned_written,
    _sysproxy_owned_prev,
    sysproxy_owned,
    sysproxy_owned_by_this_process,
    _sysproxy_write,
    _sysproxy_takeover,
    _sysproxy_release,
    _sysproxy_disable_only,
    _auto_release_sysproxy,
    set_sysproxy,
    release_stale_sysproxy,
)

# detect_lan_ip 已下沉到 wn_ports，门面从那里 re-export（见文件头）

# ---- L2 Windows 整机接管（TUN）：门面 re-export 保持 W.tun_* 用法 ----
# 真正实现与状态都在 wn_tun.py；GUI/脚本通过 W.tun_enable / W.tun_status 访问。
from wn_tun import (  # noqa: F401,E402
    TUN_SCOPE_NOTE, build_filter as tun_build_filter,
    disable as tun_disable, enable as tun_enable,
    find_windivert as tun_find_windivert, is_active as tun_is_active,
    probe as tun_probe, scope_note as tun_scope_note, status as tun_status)

# --------------------------------------------------------------------------
# L3 数据面（令牌桶/上下文/延迟线/管道/隧道）
# --------------------------------------------------------------------------
# 整块已搬进 wn_data.py，这里 re-export 保持 `W.Bucket` / `W.pipe` /
# `W.task_failed` / `W.DelayLine` 等旧路径可用。
# **打桩要打到 wn_data**（`import wn_data as D`）：这些函数的内部调用读的是
# wn_data 自己的全局，打门面只改副本。
from wn_data import (  # noqa: F401
    Abort, Bucket, ConnCtx, DelayLine, _count_bytes, _latency_delay,
    abort_writer, pipe, run_tunnel, task_failed)


# --------------------------------------------------------------------------
# L3 转发目标校验 + HTTP 协议层
# --------------------------------------------------------------------------
# 整块已搬进 wn_http.py，这里 re-export 保持旧路径可用：
#   * `handle_proxy`（本文件，代理入口）要用 `_proxy_target_blocked` /
#     `_is_ip_literal` / `_target_host` 与两个固定回包；
#   * 测试里 `W._rewrite_origin_request` / `W.http_keepalive_relay` 等仍在用。
# **打桩要打到 wn_http**：`http_keepalive_relay` 内部读的是那个模块的全局。
from wn_http import (  # noqa: F401
    TargetRejected, UPSTREAM_403, UPSTREAM_502, _client_502, _client_keepalive,
    _down_head,
    _forbidden_target_ports, _forward_req_body, _hdr_get, _hdr_tokens,
    _hdr_values, _is_ip_literal, _proxy_exposed, _proxy_target_blocked,
    _read_msg_head, _redact_url, _req_framing_error, _resp_frame,
    _resp_keepalive, _rewrite_origin_request, _split_host_port,
    _target_forbidden, _target_host, http_keepalive_relay,
    open_proxy_target, resolve_proxy_target)




# --------------------------------------------------------------------------
# 代理协议处理（CONNECT 隧道 + 普通 HTTP 转发）
# --------------------------------------------------------------------------

# 请求行/请求头的读取超时。正常客户端毫秒级就发完请求头，30s 只掐
# 「连上来就晾着」的半开连接；已建立的长连接早过了读头阶段，完全不受影响。
# REQ_HEADER_TIMEOUT 随代理入口下沉到 wn_proxy，门面从那里 re-export

# 请求头上限：控制口与代理共用同一组口径。代理侧原来只靠上面的超时，
# 客户端只要每行都在超时前到达，就能一行接一行地把内存顶上去。


# ---- L3 代理入口已拆到 wn_proxy.py；门面 re-export 保持 W.xxx 用法 ----
from wn_proxy import (  # noqa: F401
    REQ_HEADER_TIMEOUT, handle_proxy, read_proxy_headers)

# ---- L4 后台循环已拆到 wn_loops.py；门面 re-export 保持 W.xxx 用法 ----
# 装配点已随入口下沉：idle_reap_loop 由 wn_serve.serve 启动，flap_loop 由
# wn_ctrl.set_profile 启动。两者都读 wn_loops 的全局，所以打桩必须打
# wn_loops：`setattr(W, "IDLE_REAP_INTERVAL", v)` 改不到 wn_loops.__dict__。
from wn_loops import (  # noqa: F401
    IDLE_REAP_INTERVAL, TUNNEL_IDLE_SEC, flap_loop, idle_reap_loop)

# ---- L4 运行时控制已拆到 wn_ctrl.py；门面 re-export 保持 W.xxx 用法 ----
# set_profile 有两类打桩需求：GUI 走 `W.set_profile`（模块属性，打 W 有效）；
# wn_ctrl 内部的组合播放走自己的全局（打 wn_ctrl）。见 PATCHED 的归属说明。
from wn_ctrl import (  # noqa: F401
    _combo_runner, _sleep_step, combo_state, delete_combo_and_stop, restart_proxy,
    select_combo, select_scene, set_limit, set_profile, start_combo, stop_combo)

# --------------------------------------------------------------------------
# Web 控制台 / API
# --------------------------------------------------------------------------

# ==========================================================================
# 环境共享：发现同一个局域网里的其他 WeakNet 用户，互相推送自定义测试环境
#
# 发现走 UDP 广播：每 3 秒喊一句「我是谁、我的共享端口是多少」，同时听别人的。
# 推送则是本机主动 HTTP POST 到对方的共享端口 —— 这样对方不必把整个控制台
# 暴露到局域网上，只开一个只认 /api/share 和 /api/hello 的小服务。
# ==========================================================================
# DISCOVER_* / PEER_TTL 已随运行时控制下沉到 wn_ctrl，门面从那里 re-export。


# ---- L4 设置与身份已拆到 wn_identity.py；门面 re-export 保持 W.xxx 用法 ----
# 打桩 _settings_file 要打 wn_identity —— 调用点全在那个模块的函数体内。
from wn_identity import (  # noqa: F401
    SHARE_FAIL_FREE, SHARE_FAIL_LOCK, SHARE_FAIL_MAX, _default_user_name,
    _settings_file, _share_fail_cleanup, clean_name, ensure_identity,
    init_identity, load_settings, new_share_pin, normalize_pin,
    note_share_fail, note_share_ok, save_settings, set_allow_legacy,
    set_share_pin, set_user_name, share_auth_error, share_proto_ver,
    share_throttle_left)

# ---- L5 状态快照已拆到 wn_snapshot.py；门面 re-export 保持 W.xxx 用法 ----
from wn_snapshot import (  # noqa: F401
    _share_peer_rows, _share_status_payload, snapshot_status, status_payload)

# ---- L4 局域网共享与发现已拆到 wn_share.py；门面 re-export 保持 W.xxx 用法 ----
# 5 个块内符号的打桩必须打 wn_share（别名 SH）；start_sharing 由门面包装转发。
from wn_share import (  # noqa: F401
    COMBO_SHARE_MARK, _DiscoverProtocol, _bind_discover, _broadcast_presence,
    _inbox_put, _post_share, _reap_peers, discovery_loop, handle_share,
    DISCOVER_PORT, DISCOVER_SPAN, DISCOVER_TAG, PEER_TTL,
    push_to_peer, receive_share, resolve_inbox, start_sharing)



from wn_ctrl_http import (  # noqa: F401
    REASON,
    HttpError,
    MAX_BODY_SHARE,
    MAX_BODY_CTRL,
    read_http_request,
    _ctrl_host_is_loopback,
    send_response,
    JSON_CT,
    _json_ok,
    _json_err,
    _parse_json,
    _GET_WRITE_PATHS, _browser_get_write_blocked,
)


# ---- L5 控制路由服务已拆到 wn_ctrl_api.py；门面 re-export 保持 W.xxx 用法 ----
# ctrl_host_ok 的调用点在 handle_ctrl（wn_ctrl_api 内），打桩必须打 wn_ctrl_api。
from wn_ctrl_api import (  # noqa: F401
    _CTRL_ROUTES, _LISTEN_HOSTS,
    _h_combo_delete, _h_combo_save, _h_combos, _h_inbox, _h_inbox_resolve,
    _h_listen, _h_me, _h_params, _h_peers, _h_platform_unsupported,
    _h_preset_select, _h_presets, _h_profile, _h_push, _h_root, _h_run,
    _h_scope, _h_share_pin, _h_share_status, _h_status, _h_stop, _h_sysproxy,
    _h_targets, _h_upreset_del, _h_upreset_save, _h_upresets, _route,
    ctrl_host_ok, handle_ctrl)

# ---- L5 入口 serve/main 已拆到 wn_serve.py；门面 re-export 保持 W.xxx 用法 ----
from wn_serve import (  # noqa: F401
    _enable_slow_callback_probe, main, serve)

# ---- 历史 API 符号 re-export：外部测试/GUI 仍按 W.xxx 访问 ----
from wn_ctrl_http import MAX_HEADER_BYTES, MAX_HEADER_LINES  # noqa: F401,E402
from wn_session import (  # noqa: F401,E402
    ALL_EVENT_TYPES, FAULT_EVENT_TYPES, begin_test_session,
    end_test_session, ensure_test_session, full_fault_counts,
    record_test_scene, test_session_payload)
from wn_store import atomic_json, read_json  # noqa: F401,E402

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log("Bye.")
    except Exception:
        traceback.print_exc()
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(traceback.format_exc())
        except Exception:
            pass
        if FROZEN:
            try:
                input("\n启动失败，详情见 weaknet.log。按回车关闭窗口...")
            except Exception:
                pass
        sys.exit(1)
