# 引擎架构与职责地图

2026-12-11 结构拆分后、2026-12-17 补规则层与 Windows 整机接管：**29 个引擎模块（门面 + 28 个 `wn_*.py`）、31 个职责块**。边界以 `tests/_engine_modules.py` 为准，
门面只剩 re-export 胶水与 `__main__`（443 行 / 全部引擎 9697 行，行数统计于 2026-12-25 工作区）；下层模块不反向导入 `weaknet`，`wn_state.G` 保持唯一真值。

## 1. 当前模块与职责

| 模块 | 行数 | 职责 |
|---|---:|---|
| `weaknet.py` | 443 | re-export 胶水、门面 `can_bind` 包装与 `__main__` 入口（全部业务块已下沉） |
| `wn_conf.py` | 108 | 规格常量 |
| `wn_base.py` | 280 | Win32 底座 |
| `wn_spec.py` | 198 | 规格判定 |
| `wn_state.py` | 148 | 全局状态 G |
| `wn_proc.py` | 180 | 进程名反查 |
| `wn_scope.py` | 105 | 接管范围 + 事件环 |
| `wn_preset.py` | 827 | 组合文档/预设/组合存储 |
| `wn_data.py` | 743 | 数据面（桶/上下文/延迟线/管道/隧道） |
| `wn_http.py` | 733 | 转发目标校验；HTTP 中继 |
| `wn_http_codec.py` | 325 | HTTP 协议层 |
| `wn_metrics.py` | 82 | 写出指标 |
| `wn_session.py` | 124 | 会话统计 |
| `wn_store.py` | 141 | 原子存储 |
| `wn_notes.py` | 136 | 文案与时长格式 |
| `wn_ports.py` | 28 | 端口探测 |
| `wn_sysproxy.py` | 686 | 系统代理 sysproxy |
| `wn_ctrl_http.py` | 191 | 控制 HTTP 编解码 |
| `wn_loops.py` | 71 | 后台循环（flap/空闲回收） |
| `wn_proxy.py` | 349 | 代理入口（CONNECT 隧道与普通 HTTP 转发） |
| `wn_rules.py` | 281 | 按目标主机/端口的差异化参数与连接级故障（opt-in，`/api/rules`） |
| `wn_tun.py` | 1089 | Windows 整机接管（TUN）：WinDivert ctypes 后端、IPv4 包解析/RST、包级损伤引擎与开关生命周期（需管理员 + 官方驱动） |
| `wn_netutil.py` | 98 | 网络工具（TCP_NODELAY/GC/端口顺延/实例探测） |
| `wn_identity.py` | 241 | 设置与身份（用户名/PIN/分享节流） |
| `wn_snapshot.py` | 135 | 状态快照（GUI /api/status 同源） |
| `wn_ctrl.py` | 549 | 运行时控制（场景/组合/限速/重启） |
| `wn_share.py` | 610 | 局域网共享与发现 |
| `wn_ctrl_api.py` | 601 | 控制路由服务（_route 与 _h_*） |
| `wn_serve.py` | 195 | 入口 serve/main（CLI） |

最大职责块 768 行（上限 800 行）。`python tests/_t_split_ready.py --map` 输出当前锚点和范围；模块行数随版本变动，以当前源码为准。

上表只列引擎模块（`tests/_engine_modules.py` 的 29 个）。根目录还有非引擎产品模块：
`weaknet_gui.py`（GUI 入口）、`report_gen.py`（报告生成）、`text_layout.py`（排版纯函数）、
`update_check.py`（更新检查）、`usb_transport.py` / `usb_journal.py` / `usb_phone.py`（USB）、
`i18n_runtime.py`（多语言运行时，读 `i18n/glossary.json`）、`wn_client.py`（脚本/CI 用 SDK，
GUI 不 import，打包时靠 `hiddenimports` 收进 EXE）与 `version.py`（版本真值）。
`product_manifest.python_sources()` 当前共 **56 个产品模块**（根目录 39 + `gui/` 17）。

### 1.1 源码里的模块别名速查

引擎与测试里大量使用 `import wn_x as X`。**别名只在当前文件的 import 行有效**，
不要跨文件套用；同名不同模块的情况确实存在，下面是当前仓库的实际用法。

| 别名 | 指向 | 备注 |
|---|---|---|
| `W` | `weaknet` | 门面；旧调用路径 `W.xxx` 保持可用 |
| `G` | `wn_state.G` | 状态容器**类**，不是模块别名 |
| `B` / `WB` | `wn_base` | Win32 底座、日志层；`WB` 主要出现在测试 |
| `S` | `wn_state` | 多数引擎模块的状态引用 |
| `D` | `wn_data` | 桶、延迟线、管道、`run_tunnel` |
| `H` | `wn_http` | HTTP 目标校验与中继 |
| `P` | `wn_preset` | 多数文件如此；**例外**：`wn_proxy.py` 与部分进程反查测试里 `P = wn_proc` |
| `PX` | `wn_proxy` | 代理 accept 侧 |
| `Tun` / `TUN` | `wn_tun` | 整机接管（本机测试里统一用 `Tun`，门面 re-export 为 `W.tun_*`） |
| `SP` | `wn_spec` | 规格判定与直通档 |
| `SC` / `L` | `wn_scope` | 接管范围、事件环、可打断睡眠 |
| `LO` | `wn_loops` | flap / 空闲回收后台循环 |
| `ID` / `I` | `wn_identity` | 设置、身份、分享 PIN |
| `SH` | `wn_share` | 局域网共享与发现 |
| `SY` | `wn_sysproxy` | 系统代理事务 |
| `NU` / `N` | `wn_netutil` | 端口顺延、实例探测、TCP_NODELAY |
| `WP` | `wn_ports` | 端口占用探测 |
| `ST` | `wn_store` | 原子存储与事务锁 |
| `SV` | `wn_serve` | CLI 入口 |
| `SE` | `wn_session` | 会话统计与封账 |
| `SN` | `wn_snapshot` | GUI / `/api/status` 同源快照 |
| `CT` / `C` | `wn_ctrl` | 运行时控制、组合播放 |
| `CH` | `wn_ctrl_http` | 控制口 HTTP 编解码与来源校验 |
| `PR` | `wn_proc` | 进程名反查 |
| `CF` | `wn_conf` | 规格常量 |
| `API` | `wn_ctrl_api` | 控制路由表与 `_h_*` |

打桩时必须打到**调用点所在模块**的别名（见 §3.2），不能只看符号定义处。

## 2. 状态与依赖边界

- `wn_metrics` 管本地写出指标，`wn_session` 管会话基线、场景履历与封账；二者只引用状态和下层工具。
- `wn_http_codec` 管代理 HTTP 报文；`wn_ctrl_http` 管控制/分享 HTTP framing 与 JSON 响应；它们不访问 GUI 或门面。
- `wn_http` 保留连接生命周期和 body 中继，`wn_data` 保留桶、队列与隧道收尾，避免为缩行而复制限速规则。
- `wn_sysproxy` 管系统代理事务，复用 `wn_ports` 的端口探测；`wn_store` 管原子替换和文件事务锁。系统代理原有 PID 锁协议仍保留。
- USB 另外拆出 `usb_transport`（adb 定位/调用）与 `usb_journal`（owner 记录）；`usb_phone` 负责接管和释放流程。
- Android 的 `SessionTracker`、`TransferMetrics`、`ProfileSnapshot`、`StatusSnapshot` 分别负责会话、字节阶段、参数映射和快照；控制 API 与报告共享快照。
- Android `TakeoverGuard` 收敛前台服务的生命周期与通知权限纯决策：两个服务均为 `START_NOT_STICKY`（异常崩溃后不复活成「端口通但未限速」的代理或无 tun 的前台空壳），非显式启动且 tun 未跑时立即收壳；通知权限被拒时由 `MainActivity` 状态卡下方的常驻提示条引导跳转系统通知设置（`/api/status` 另暴露 `notify_enabled`）。
- Android `MonoClock` 统一持续时长；`DelayLine` 的排空屏障包含 queued/held/inFlight，关闭只对未执行项记丢弃，回调不持队列锁。
- 构建输入由 `product_manifest.py` 管理；EXE 校验入口、58 个产品模块（根目录 40 + `gui/` 18，含 `wn_config_tpl.py` 与 `gui/configtpl.py`）与资源清单（`spec/spec.json`、`i18n/glossary.json`、图标等），APK 校验内嵌源码/资源清单。

2026-12-11 已把门面剩余 10 块全部下沉：控制路由、共享编排、运行时控制、入口均已独立成模块。
门面 `weaknet.py` 只剩 re-export 胶水与 `__main__`，`import weaknet as W` 的旧调用路径全部保持。
Android 大面板、ShareNet、VPN 生命周期仍有后续拆分空间；它们需以应用服务接口、协议编解码和
I/O owner 为边界继续迁移，本轮未为追求行数把全局单例扩散到更多模块。
下文保留此前拆分的动机和实例，其中旧行数、路径和数量只表示当时状态；当前归属以上表及门禁为准。

## 3. 拆分成本落在哪里

拆分的成本不在「搬代码」，在**门禁与打桩**。这一节把两者都列清，是为了
让「拆不拆」这个决定有据可依。

### 3.1 五个门禁写死了 `weaknet.py`

> **状态（2026-12-10）**：下表 5 条**已全部改为多模块感知**——都走
> `tests/_engine_modules.py` 的 `ENGINE_MODULES` / `engine_paths()`。
> 这张表保留的是「为什么必须改」的推理，不是待办清单。
> 新增引擎模块时只需在 `ENGINE_MODULES` 加一行，5 个门禁自动跟上。

| 门禁 | 当时的写法 | 只扫单文件的后果 | 现在的写法 |
|---|---|---|---|
| `_t_expect.load_symbols()` | `SRC = ROOT / "weaknet.py"`，只扫这一个文件的 AST | X4 镜像漏检、MIRRORS 报 X5 过期 | `for path in _EM.engine_paths()`，符号集合是并集 |
| `test_unit_no_proxy_auth.py` | 只读 `weaknet.py` 文本扫 `Proxy-Authorization` | **「代理层无鉴权」这条产品承诺静默失效** | 遍历 `EM.ENGINE_MODULES` |
| `_t_version.py` C5 | `os.listdir(ROOT)` 取根目录 `*.py`，**不递归** | 包目录会脱离检查 | `product_manifest.py` 递归产品清单 + 内嵌构建指纹 |
| `_t_mutation.py` | `SRC` 与 `TARGETS` 的 qualname 只在这一个文件里找 | 变异测试找不到函数，得分失真 | `_EM.engine_paths()` 逐个定位；临时树连 `gui/` 一起复制 |
| `_t_exe_fresh.py` | 只比对 PYZ 里的 `weaknet` 模块 code object | 新模块脱离「EXE 与源码一致」校验 | 比对产品清单全部模块及入口，再校验资源 SHA-256 |

清单见 `tests/_engine_modules.py` 的 `HARDCODED`。

### 3.2 45 个打桩符号

打桩共 **45 个不同符号**，两种写法：`monkeypatch.setattr(目标, 符号, ...)` 与
直接赋值 `目标.符号 = ...`（探针脚本大量用后者）。
Python 模块属性无法代理：符号搬进兄弟模块后，`setattr(W, "_preset_files", fake)`
只改门面上的名字，兄弟模块内部仍调自己的全局 → **补丁无效，测试假绿**。

**解环之后这条规则升级成「符号搬到哪里，补丁就得打到哪里」**：

| 符号归属 | 打桩目标 | 例 |
|---|---|---|
| `weaknet.py`（门面） | `W`（`import weaknet as W`） | `setattr(W, "log", ...)` |
| `wn_base.py`（底座） | `B`（`import wn_base as B`） | `setattr(B, "_kernel32", ...)` |
| `wn_proc.py` | `B` 或 `W`（看调用点在哪个模块） | `_proc_name_of_peer_async` 只在门面被调用 → 打 `W` 就够 |
| `wn_preset.py`（组合存储） | `P`（`import wn_preset as P`） | `setattr(P, "_preset_files", ...)`；门面里 4 个被打桩函数已改 `wn_preset.xxx()` 限定调用，只打 `P` 即全覆盖 |
| `wn_data.py`（数据面） | `D`（`import wn_data as D`） | `setattr(D, "DelayLine", ...)`、`setattr(D, "pipe", ...)`、`setattr(D, "task_failed", ...)`；`run_tunnel` 内部的裸名调用只有打 `D` 才生效 |
| `wn_http.py`（HTTP 层） | `H`（`import wn_http as H`） | `DelayLine` 的测试替身要 `D` + `H` 双打：`http_keepalive_relay` 也 import 了一份副本 |

这不是约定而是 `LOAD_GLOBAL` 的语义：函数体里的裸名查的是**函数定义所在模块**的
`__dict__`，`setattr` 改哪个模块的 `__dict__`，就只有那个模块里的裸名会看到。

`tests/_t_patch_runtime.py` 守两件事：打桩目标必须落在「符号归属 / 门面 / 求值来源」
之内（否则 RISK 判红）；另有求值点没被覆盖时给 NOTE 提示（不阻断，因为不同测试
打同一符号、各自覆盖自己那条路径是正常的）。

每个符号的归属块登记在 `tests/_engine_modules.py` 的 `PATCHED`，
`tests/_t_split_ready.py` 会校验「归属块确实定义了这个符号」。

**扫描范围也必须是「会真正跑起来的全部打桩位置」**：除 `test_*.py` 与
`conftest.py`，还包括 `_gui_*_probe.py` / `_crash_child.py` / `_eng_sub.py`
这类被当子进程拉起的探针。2026-12-11 就因只扫用例、且只认 `setattr(`，
漏掉了 8 处直接赋值补丁 —— 它们全部打在门面上，而符号早已下沉：

| 漏掉的补丁点 | 真实归属 | 后果 |
|---|---|---|
| `W._settings_file` | `wn_identity` | 探针把设置写进了用户真实配置目录，隔离失效 |
| `W._tcp_rows` / `W._pid_exe_name` | `wn_base` / `wn_proc` | 「不再查系统 API」的断言仍然通过（假绿） |
| `W._post_share` / `W.push_to_peer` | `wn_share` | 手动工具会真的发 HTTP 到对端 |
| `W.TUNNEL_IDLE_SEC` / `W.IDLE_REAP_INTERVAL` | `wn_loops` | 空闲回收压不到 3s，B6 观测失真 |
| `W._sysproxy_write` 等 6 个 | `wn_sysproxy` | **崩溃注入从未发生**，整组恢复断言全部空转 |

`_t_split_ready` 的 `_PATCH_RE` 已补 `_ASSIGN_RE`（直接赋值）与探针文件扫描，
`_t_patch_runtime` 的 `scan_patched` 同样识别赋值形式。

跨块风险最高的三个：

* `log` —— 文件内 **54 处调用**，几乎每块都调
* `can_bind` —— 7 处调用
* `_kernel32` —— 5 处打桩，全部测 `_pid_exe_name`（解环时发现它们打错了模块，
  其中 3 条仍在假绿，见 `docs/verification.md` 的「结构整理」一节）

### 3.2.1 组合块下沉的前置：`_find_preset_by_name` 归位

`_find_preset_by_name` 原本定义在 L4 局域网共享块，却被 L1 组合块的
`_resolve_shared_step` 调用——这是一条 **L1 → L4 的反向引用**，会让「组合块整块
下沉」必然成环。2026-12-10 把它移到 L1 组合块内（`find_user_preset` 之后），
函数体逐语句未变，只是换了定义位置。

归位后组合块的 23 个跨块引用全部朝上游（`wn_base` 的 `log`/`_app_dir`、
`wn_spec` 的常量与 `default_profile`/`limit_item_name`、`wn_state` 的 `G`、
`wn_scope` 的 `log_event`），因此它可以整块搬进 `wn_preset.py`，插在 `wn_scope`
之后即保持单向：`wn_scope → wn_preset → weaknet`。

**已搬完（2026-12-10）**：整块 775 行 + 4 个模块级名字（`_PRESET_FILES` /
`USER_PRESET_KEY_PREFIX` / `_seeded` / `COMBO_KEY_PREFIX`）进了 `wn_preset.py`，
门面只剩 45 个 `from wn_preset import ...`，`weaknet.py` 5603 → 4857 行。

搬完暴露的真问题：门面里还有 14 处**裸名**调用 `find_combo` / `get_combos` /
`upsert_combo` / `_preset_files`。裸名查的是门面自己的 `__dict__`，测试改打
`wn_preset` 后这些调用仍指向旧函数 —— 补丁静默失效。已全部改成
`wn_preset.xxx()` 限定调用，`_t_patch_runtime` 从 7 条 NOTE 收敛到 0。

另一个坑：`from text_layout import ...` 那段（14 个排版符号的 re-export）
夹在组合块中间，按行切分时被一起带进了 `wn_preset.py`。它不是组合存储的
职责，搬走后 `W.wrap_note_lines` 直接消失，GUI 补丁探针与 5 个 GUI 用例
当场报 `AttributeError`。已归位到门面 —— **按块边界切代码时，必须把
「夹在业务代码里的 re-export」单独摘出来**。

### 3.2.2 L3 数据面 + HTTP 协议层下沉（2026-12-10）

按依赖顺序做了两块，**顺序不能颠倒**：HTTP 层的 `http_keepalive_relay` 依赖
`Abort` / `DelayLine` / `_count_bytes` / `_latency_delay` / `run_tunnel`，
这些都在数据面。先搬 HTTP 就会 `from weaknet import ...`，形成反向边。

| | 前 | 后 |
|---|---|---|
| `weaknet.py` | 4857 | **3393** |
| `wn_data.py` | — | **683**（块 645 行） |
| `wn_http.py` | — | **889**（校验 102 + 协议 743） |
| 引擎模块 | 8 | **10** |
| 21 块合计 | 6571 | **6309** |

搬之前先解了两条反向边：

1. **`SHARE_PORT` 与 `BITS_PER_KBPS` 上移到 `wn_conf`。** 前者定义在 L4 共享块
   （3124 行），却被 HTTP 层的 `_forbidden_target_ports()` 拿去查黑名单；后者
   在门面 45 行的头部常量区（不属于任何块），被 `Bucket.sync` 与 `_send_down`
   同时使用。两个都是跨层被引用的纯常量，留在原地就是「上游模块 import 下游」。
2. **目标校验 6 个纯函数整体上移到 HTTP 块之前**，并单列成「L3 转发目标校验」
   块。它们被 `http_keepalive_relay`（HTTP）与 `handle_proxy`（代理入口）共用，
   留在代理入口就是 HTTP → 代理入口 的反向边。代理入口块的锚点随之改为
   `read_proxy_headers`。

搬完暴露的两个真问题：

* **门面代理入口的裸名调用**：`handle_proxy` 仍裸名用 `_proxy_target_blocked` /
  `_is_ip_literal` / `_target_host` / `UPSTREAM_40x`。门面 re-export 了它们，
  运行时是对的；但若将来有人打桩 `wn_http` 里的这些符号，门面这条路径不会
  跟着变 —— 已写进 §3.2 的打桩表。
* **`W.nap = instant` 这种直接属性赋值**：`test_unit_keepalive_relay_recovery`
  用它把黑洞等待换成立即返回。`http_keepalive_relay` 搬走后持有自己的 `nap`
  副本，给门面赋值不再影响它，用例真的睡了 600 秒（`TimeoutError`）。
  已改为 `H.nap`。`_t_patch_runtime` 现在同时扫描 `setattr(...)` 与直接属性赋值
  （`Assign` / `AnnAssign`），`W.nap = ...` 这类写法会被门禁覆盖
  （见 `_t_patch_runtime.py` 的直接赋值分支）。

### 3.3 为什么不能靠注释锚点固化边界

给每个职责块加一行 `# === L3 数据面 ===` 注释看似零成本，实际会**强制重打包**：

* `_t_version.py` 的 C5 拿根目录所有 `*.py` 的 mtime 与 EXE 比——改 `weaknet.py`
  任何一行，产物立刻「旧于源码」，判红。
* `_t_exe_fresh.py` 递归比对 code object 的 **`co_lnotab`（行号映射）**——插入注释
  改变行号，语义比对直接不一致。

所以边界固化在 `tests/` 侧的映射表里，`weaknet.py` 一个字节都不动。

## 4. 门禁

| 门禁 | 作用 |
|---|---|
| `python tests/_t_split_ready.py` | 块映射完整性、打桩符号归属、引擎模块清单一致性、块行数上限 |
| `python tests/_t_split_ready.py --map` | 打印各块行区间与规模（本文档第 1 节的数据来源） |

门禁在 `perf.yml` 的 `lint-and-java` 里跑，纯静态、不需要产物、毫秒级。

## 5. GUI 分层（与引擎拆分解耦）

`weaknet_gui.py` 的 `App` 类按功能拆成 11 个 mixin，主文件只留枢纽方法与 `__init__`。
除入口 `weaknet_gui.py` 外，视图层模块都在 `gui/` 包里（`gui_*.py` 的旧名已不再使用）：

| 模块 | 职责 |
|---|---|
| `gui/leftcol.py` | 左栏卡片 / 滚动 / 折叠 |
| `gui/header.py` | 顶部通栏 / 版本更新显示（核心标签经 `i18n_runtime` 查表） |
| `gui/presets.py` | 预设 / 自定义参数 / 我的场景 |
| `gui/comboeditor.py` | 组合规则编辑器（含闭环触发规则） |
| `gui/rules.py` | 按域名/端口规则编辑面板（opt-in，读写 `/api/rules`） |
| `gui/chart.py` | 实时指标曲线窗（定容环形缓冲，窗口关着零开销） |
| `gui/actionbar.py` | 日志 / 运行开关 / 关闭清理 |
| `gui/notes.py` / `gui/scope.py` / `gui/share.py` / `gui/usb.py` | 说明窗 / 接管范围 / 环境共享 / USB（既有） |
| `gui/theme.py` / `gui/text.py` / `gui/state.py` / `gui/keys.py` / `gui/perf.py` | 配色底座 / 纯文本 / 视图模型 / 快捷键规格 / 帧统计 |

`gui/__init__.py` **不 import 任何子模块**：`text` / `state` / `keys` / `perf` 是纯逻辑，
要能在没有 Tk 的环境里被 pytest 直接覆盖，一旦在包初始化时拉 `theme`，`import tkinter`
就会提前发生。

边界规则：

- 面板之间通过 `self.X()` 互调，靠 MRO 解析，**不依赖模块级状态**；新增面板方法名不能与既有 mixin 撞名（`App` 的 MRO 顺序决定谁生效）。
- 探针在 `weaknet_gui` 模块对象上打桩的符号（`filedialog` / `webbrowser` / `UC`），其使用方法**必须留在主文件**，否则打桩失效。export 与版本点击因此留在 `App` 本体。
- 面板从 `gui.theme` / `gui.text` / `gui.state` 取主题、文案与视图模型，不反向 import 主模块（会循环）。包内一律用绝对 import（`from gui.theme import ...`），不用相对 import，与仓库其余模块风格一致。
- 改任一 GUI 文件都要重打 EXE（C5 按 mtime 判），但与 APK / Java 无关（C6 不受影响）。

