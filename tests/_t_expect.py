# -*- coding: utf-8 -*-
"""测试期望来源检查：防「改实现 → 改期望 → 绿」。

背景（第五件）：一套测试全绿，只能说明「实现与期望一致」，不能说明「实现是对的」。
后者取决于期望从哪来。当期望本身是从被测实现里抄来的（读常量、调同一个函数、
照着输出改文案），改实现时把期望一起改掉，测试永远绿，缺陷照样出厂。

这个脚本把「期望从哪来」变成可检查的东西：

  X1 覆盖   每个 tests/test_*.py 都必须在 SOURCES 里登记真值来源
  X2 可解析 来源必须是真实存在的文件、RFC 编号，或下列已定义标签之一
  X3 恒真   assert 两侧语法完全相同（写了等于没写）
  X4 镜像   断言一侧是被测符号（W.常量 / W.函数()），另一侧又拿不出独立期望
            → 必须登记在 MIRRORS 并写明为什么可以这样比
  X5 过期   MIRRORS 里登记的组合如果代码里已经不存在，必须删掉（白名单不能腐烂）
  X6 公式   断言里同时出现实现常量与乘除运算 —— 往往是把实现公式抄了一遍

之所以「登记」而不是一律禁止：管线回显（API 原样返回常量）和幂等不变量
（clean(x) == x）是合法写法，但它们只能证明「值传到了」，不能证明「值是对的」。
登记的作用是让这个区别写在代码里，评审时问得出「那这个值本身谁保证」。

用法：
    python tests/_t_expect.py            # 检查，有问题返回 1
    python tests/_t_expect.py --list     # 打印清单
"""
import argparse
import ast
import io
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"

# 引擎模块清单的唯一真源是 tests/_engine_modules.py：拆分后在那里加一行，
# 这里自动变成多模块感知，不再写死 weaknet.py。
#
# 为什么必须改：load_symbols 决定 X4 镜像 / X5 过期判定用哪些符号。符号搬进
# 兄弟模块后如果这里还只扫 weaknet.py，镜像断言会**静默漏检**——白名单不再
# 保护任何东西，却仍然显示通过。
sys.path.insert(0, str(TESTS))
import _engine_modules as _EM  # noqa: E402

ENGINE_MODULES = list(_EM.ENGINE_MODULES)
SRC = ROOT / ENGINE_MODULES[0]   # 兼容旧引用；真正的扫描走 engine_paths()

# ---------------------------------------------------------------- 来源标签

TAGS = {
    "规格真值": "spec/spec.json 或由它生成的常量",
    "协议真值": "RFC / HTTP 规范原文",
    "平台真值": "Android SDK、Java API、WinINET 等官方文档",
    "实测真值": "A/B 对照或真机实测数据",
    "数学真值": "由概率模型本身推导出的不变量，不依赖实现（如马尔可夫链平稳分布）",
    "跨端对拍": "两端独立实现互为证据",
    "产品决策": "写死的产品约束，不随实现变化",
    "文案快照": "界面 / 报告措辞的显式快照，改文案要一起改",
    "管线回显": "只验证值有没有传到，不验证值本身",
    "现状契约": "当前行为，改动前需人工确认",
}

# 文件 → 该文件期望值的依据。新增测试文件必须在这里登记。
SOURCES = {
    # perf 档的 5 个用例：真值来自统计口径（中位数/p95、接收端计数）与
    # 实测事故复盘，不是从被测实现抄来的常量。
    "perf/test_baseline.py": ["数学真值", "产品决策"],
    "perf/test_collect_quality.py": ["实测真值", "数学真值"],
    "perf/test_iperf_extract.py": ["实测真值", "产品决策"],
    "perf/test_slow_callbacks.py": ["产品决策", "实测真值"],
    "perf/test_soak_baseline.py": ["实测真值", "产品决策"],
    "test_live_measurement.py": ["数学真值", "实测真值"],
    "test_repair_accounting.py": ["产品决策", "RFC 9112 §3.2.2"],
    "test_repair_store.py": ["产品决策", "平台真值"],
    "test_repair_sampler.py": ["产品决策", "docs/verification.md"],
    "test_compat_archive.py": ["现状契约", "spec/spec.json"],
    # 老格式 fixture 是真实历史存档；「升级后条目不能凭空消失」是产品决策，
    # 新字段的完备性由 spec.json 的参数表锚定
    "test_compat_upgrade.py": ["tests/fixtures/profiles/v1_1_20_combos.json",
                               "产品决策", "spec/spec.json"],
    "test_device_api.py": ["平台真值", "docs/verification.md"],
    "test_device_premise.py": ["平台真值", "产品决策"],
    # adb / Android settings 的行为属平台真值；「接管失败也不许留残骸」是产品约束
    "test_device_usb.py": ["平台真值", "产品决策"],
    "test_e2e_journey.py": ["RFC 9112 §3.2.2", "实测真值", "产品决策"],
    # 真进程启动分支：退出码/端口回读/局域网可连都是外部可观察的实测真值；
    # 「非法参数不许留监听口」「信号要优雅退出」是产品决策。
    "test_e2e_startup_branches.py": ["实测真值", "产品决策"],
    # 入口/底座的异常兜底：端口探测与文件锁的语义属平台真值，
    # 「顺延要避开另一个端口」「启动失败不能泄漏资源」是产品决策。
    "test_engine_entry_coverage.py": ["平台真值", "产品决策"],
    "test_fault_injection.py": ["产品决策", "实测真值"],
    "test_golden_scripts.py": ["docs/build.md", "产品决策"],
    "test_gui_perf.py": ["跨端对拍", "android/src/com/weaknet/app/FrameStats.java"],
    "test_gui_keys.py": ["gui/keys.py", "文案快照"],
    "test_gui_layout.py": ["产品决策", "文案快照"],
    # 回调的行为约束（未开启限速不许改参数、删除必须先问、到上限要禁用）是产品
    # 决策；提示文案与窗口标题是显式快照，改文案就要一起改断言。
    # 用例按区域拆成 9 个兄弟文件：本文件只剩探针契约（步骤清单 / 没有步骤吞
    # 异常 / 5 段上限），其余行为约束在 test_gui_cb_*.py 里，真值来源完全相同。
    "test_gui_callbacks.py": ["产品决策", "文案快照"],
    "test_gui_cb_scenes.py": ["产品决策", "文案快照"],
    "test_gui_cb_combo.py": ["产品决策", "文案快照"],
    "test_gui_cb_notes_share.py": ["产品决策", "文案快照"],
    "test_gui_cb_usb.py": ["产品决策", "文案快照"],
    "test_gui_cb_scope.py": ["产品决策", "文案快照"],
    "test_gui_cb_params.py": ["产品决策", "文案快照"],
    "test_gui_cb_startup.py": ["产品决策", "文案快照"],
    "test_gui_cb_window.py": ["产品决策", "文案快照"],
    "test_gui_cb_defensive.py": ["产品决策", "文案快照"],
    "test_gui_refresh.py": ["产品决策", "文案快照"],
    "test_gui_state.py": ["产品决策", "文案快照"],
    # 深色配色与采集端 style.css 同一套（设计决定）；主题判定优先级写在
    # weaknet_gui.py 的注释里，改顺序要有人拍板
    "test_gui_theme.py": ["产品决策"],
    "test_gui_text.py": ["spec/spec.json", "文案快照"],
    "test_integration_concurrency.py": ["实测真值", "产品决策"],
    # 组合播放的顺序 / 循环 / 停止语义是产品决策；每段的场景 key 来自规格
    "test_integration_combo.py": ["产品决策", "规格真值"],
    # 采集准确性：期望全部来自实测真值 —— 客户端实际发出的字节、源站实际
    # 回显的字节、fault_cum 的实际增量。记账口径（直通只进 bypass、明文
    # 请求头按改写后长度记）属产品决策，见 weaknet._count_bytes 的 docstring。
    "test_integration_collection_accuracy.py": ["实测真值", "产品决策"],
    # 交叉损坏态：残留还原的产品约束 + 半截存档 fixture；组合×唤醒的段时长
    # 口径由单调钟语义决定（见 test_unit_clock_robustness 的平台真值）
    "test_integration_cross_state.py": ["产品决策", "平台真值"],
    "test_integration_ctrl.py": ["spec/spec.json", "产品决策"],
    # 畸形请求/C1C2、C4C5S3/GET守卫按节拆出；4 组 MIRRORS 锚点仍在主文件头部
    "test_integration_ctrl_malformed.py": ["spec/spec.json", "产品决策"],
    "test_integration_ctrl_regress.py": ["spec/spec.json", "产品决策"],
    # 控制接口的入参校验、状态码、拒绝理由由产品决定；预设与参数名来自规格
    "test_integration_ctrl_config.py": ["spec/spec.json", "产品决策"],
    "test_integration_http_framing.py": ["RFC 9112 §6.3", "RFC 9110 §10.1.1"],
    # 复用 / 重连 / 每请求故障注入 / 403 目标限制都由实现语义决定；
    # 100-continue 与 1xx 转发按 RFC 9110 §10.1.1、§15.2
    "test_integration_keepalive.py": ["RFC 9110 §10.1.1", "产品决策", "实测真值"],
    # 下行注入/关闭语义按节拆出，真值来源与原文件相同
    "test_integration_keepalive_inject.py": ["RFC 9110 §10.1.1", "产品决策", "实测真值"],
    "test_integration_loss_features.py": ["spec/spec.json", "docs/precision.md"],
    "test_integration_protocol_edges.py": ["RFC 9110 §7.8", "RFC 9112 §6.3", "实测真值"],
    "test_integration_proxy.py": ["RFC 9112 §9.3", "实测真值"],
    # 431 / 403 / 502 的选择是产品契约（谁该被拒、谁该报上游失败）；
    # 控制口与代理自身端口不可转发是安全约束
    "test_integration_proxy_guards.py": ["RFC 9110 §15.6", "产品决策"],
    # 收件箱裁决规则、同名冲突处理、收件箱上限都是产品决策；
    # 旧版（ver<2）必须拒收、PIN 校验与退避按共享协议的版本约定
    # 45 条按「收件箱与接收 / 推送与共享端口 / 发现与启动」拆成 3 个兄弟文件；
    # 共享构造器在 _share_engine_support.py，tmp_store 夹具仍由 conftest 提供。
    "test_integration_share_engine.py": ["产品决策", "协议真值"],
    "test_integration_share_engine_push.py": ["产品决策", "协议真值"],
    "test_integration_share_engine_discovery.py": ["产品决策", "协议真值"],
    # 双开的三条处理方式（让路 / 顺延 / 别把对方搞坏）是产品决策；
    # 「控制口顺延不能落到代理口上」这条是实测踩出来的（EADDRINUSE 直接崩）
    "test_integration_multi_instance.py": ["产品决策", "实测真值"],
    # fuzz 只钉三条底线（不崩 / 不挂 / 事后还能用），都是产品约束；
    # 「畸形请求回 4xx 而不是 5xx」是 HTTP 语义
    "test_fuzz_inputs.py": ["产品决策", "协议真值"],
    # 「段时长 / TTL 要用单调钟」来自 time 模块的语义（monotonic 不受校时影响）；
    # 「界面上显示的还是墙上时间」是产品决策
    "test_unit_clock_robustness.py": ["平台真值", "产品决策"],
    "test_integration_share.py": ["spec/spec.json", "RFC 9112 §6.3",
                                  "wn_share.py", "wn_preset.py"],
    "test_perf.py": ["实测真值", "tests/perf/_perf_baseline.json"],
    "test_prop_invariants.py": ["spec/spec.json", "RFC 3986 §3.2.2", "数学真值"],
    # report_gen 的 63 条用例按「结构解读 / 脱敏 / 审查回归」拆成 3 个兄弟文件，
    # 真值来源完全相同；共享的 payload 构造器在 _report_gen_support.py（非 test_*）
    "test_report_gen.py": ["产品决策", "文案快照"],
    "test_report_gen_redact.py": ["产品决策", "文案快照", "docs/precision.md"],
    "test_report_gen_regress.py": ["产品决策", "文案快照"],
    # 端到端对拍：期望来自 origin 实发字节数与客户端实收字节数（实测真值）；
    # 报告与快照的逐项一致属管线回显（同一份真实快照的两处呈现）。
    "test_report_e2e_numbers.py": ["实测真值", "管线回显"],
    "test_report_render_log.py": ["实测真值", "文案快照", "产品决策"],
    "test_security_manifest.py": ["android/AndroidManifest.xml", "RFC 3986 §3.2.2", "产品决策"],
    # 隐私红线（产品决策）：真机序列号与设备地址不得进仓库，只认环境变量。
    "test_security_redaction.py": ["产品决策"],
    "test_unit_combo_guard.py": ["产品决策",
                                 "android/src/com/weaknet/app/ShareNet.java",
                                 "android/src/com/weaknet/app/MyCombos.java",
                                 "android/src/com/weaknet/app/ComboNotesSheet.java",
                                 "android/src/com/weaknet/app/ComboSheet.java",
                                 "android/src/com/weaknet/app/CtrlServer.java",
                                 "gui/notes.py", "gui/comboeditor.py"],
    "test_unit_defaults.py": ["spec/spec.json", "跨端对拍"],
    "test_unit_delayline.py": ["实测真值", "现状契约"],
    # 33 条按「令牌桶/突发/nap/场景切换」与「协议过滤/头上限/脱敏/Host/换绑」
    # 拆成 2 个兄弟文件。Bucket.* 的变异仍跑本文件（见 _t_mutation.tests_for）。
    "test_unit_engine.py": ["实测真值", "产品决策"],
    "test_unit_engine_protocol.py": ["实测真值", "产品决策", "协议真值"],
    "test_unit_loss_model.py": ["数学真值", "跨端对拍"],
    "test_unit_expect_truth.py": ["tests/_t_expect.py", "产品决策"],
    "test_unit_http_framing_rules.py": ["RFC 9112 §6.3", "RFC 9110 §10.1.1"],
    "test_unit_name_limit.py": ["spec/spec.json", "产品决策"],
    "test_unit_no_proxy_auth.py": ["产品决策"],
    "test_unit_op_sequences.py": ["产品决策"],
    "test_unit_profile.py": ["spec/spec.json"],
    # 构建输入清单的真值就是文件系统本身；「缺一项就打不出包」是产品决策。
    "test_unit_product_manifest.py": ["平台真值", "docs/build.md",
                                      "android/src/com/weaknet/app/MainActivity.java",
                                      "android/src/com/weaknet/app/MainPanels.java"],
    "test_unit_release_truth.py": ["tests/_t_release.py", "产品决策"],
    "test_unit_session.py": ["产品决策", "docs/verification.md"],
    "test_unit_share.py": ["spec/spec.json", "产品决策",
                           "wn_share.py", "wn_preset.py"],
    # 补测缺陷回归：子网掩码定向广播（RFC 919 §7 / 现场 /16 实测 0/3 vs 3/3）、
    # 部分丢段与规则仅 Windows 支持的产品口径、写库失败保留可重试
    "test_unit_share_fixes.py": ["协议真值", "实测真值", "产品决策"],
    # USB 换机 prev-cleanup 失败与多设备账本残留（补测报告 §#8 D3/D4）
    "test_unit_usb_ledger_cleanup.py": ["产品决策", "实测真值"],
    "test_unit_closed_loop_fixes.py": ["spec/spec.json", "数学真值", "产品决策"],
    # PIN 退避/畸形输入、局域网发现按节拆出，真值来源与原文件相同
    "test_unit_share_rules.py": ["spec/spec.json", "产品决策"],
    "test_unit_share_discovery.py": ["spec/spec.json", "产品决策"],
    "test_unit_spec.py": ["spec/spec.json", "tools/gen_spec.py"],
    # 系统代理 70 条按「接管与还原 / PAC 企业环境 / 异常边界与 PID」拆成 3 个
    # 兄弟文件；假注册表与 env 夹具在 _sysproxy_fakes.py，真值来源不变。
    "test_unit_sysproxy.py": ["平台真值", "产品决策"],
    "test_unit_sysproxy_pac.py": ["平台真值", "产品决策"],
    "test_unit_sysproxy_edges.py": ["平台真值", "产品决策"],
    "test_unit_tab_sync.py": ["产品决策"],
    "test_unit_text_layout.py": ["产品决策", "文案快照"],
    "test_unit_tuning.py": ["平台真值"],
    # 状态码是产品契约（413 与 400 的区别决定调用方改参数还是改报文）；
    # 16KB / 100 行 / 不许 chunked 是防走私的实现约束
    "test_unit_http_read.py": ["产品决策", "RFC 9112 §6.3"],
    # 计数口径（直通单列、上下行分开）是产品决策；半关闭与空闲回收的
    # 语义来自 TCP 与 asyncio 的平台行为
    "test_unit_pipe.py": ["产品决策", "平台真值"],
    # 说明文案的「作用段 + 提醒条目」结构、组合段归一化规则都是产品决策；
    # 坏存档不能让整个列表消失是容错约束（现状契约）
    "test_unit_parsing_edges.py": ["产品决策", "现状契约"],
    # 真实 ctypes 反查以当前进程自己的 PID / 监听端口为已知真值（平台真值：
    # Win32 GetExtendedTcpTable / Process32FirstW 的语义）；「查名失败要安静
    # 降级」是产品决策（不能让一次反查失败打断接管）
    "test_unit_proc_lookup_ctypes.py": ["平台真值", "产品决策"],
    # 共享段落的映射规则（嵌套组合拒收、内置 key 直通、按名字复用本地 id）
    # 都是共享协议约定，跨端要一致
    "test_unit_shared_steps.py": ["协议真值", "产品决策"],
    # 慢回调探针的开关与阈值来自 asyncio 的 debug 语义；端口探测的两段式
    # （先走系统代理、失败后直连）是产品决策
    # 非 UTF-8 locale 下不崩的根因是「所有文本文件都显式 encoding」（产品决策），
    # 含中文的存档按 UTF-8 落盘是现状契约
    "test_unit_locale_robustness.py": ["产品决策", "现状契约"],
    "test_unit_runtime_probe.py": ["平台真值", "产品决策"],
    "test_unit_tunnel_hard_stop.py": ["产品决策"],
    # 坏上游的收尾口径来自 RFC 9112 §6.3（没有长度边界就只能靠关闭定界）；
    # 「带体的请求不重放、幂等请求才重试」是产品决策（重放等于重复提交）
    "test_unit_keepalive_relay.py": ["RFC 9112 §6.3", "产品决策"],
    # 写失败/第二条/端口黑名单按节拆出，真值来源与原文件相同（X1 要求逐文件登记）
    "test_unit_keepalive_relay_recovery.py": ["RFC 9112 §6.3", "产品决策"],
    # 431 / 403 / 502 的状态码分工来自 HTTP 语义（超限 / 策略拒绝 / 上游不可达）；
    # 「任何早退路径都要把连接收干净」是本项目的资源约束
    "test_unit_proxy_entry.py": ["协议真值", "产品决策"],
    # 403 / 404 的 JSON 与纯文本分工是控制口的对外契约；「拒绝原因必须写进
    # 事件环且不含原值」是产品约束（事件会进 GUI 与导出报告）
    "test_unit_ctrl_entry.py": ["协议真值", "产品决策"],
    "test_unit_update.py": ["平台真值", "产品决策"],
    # adb 的返回码 / 回读值语义是平台真值；「失败也要把已做的步骤退回去、
    # 不许留半配置状态」是产品约束
    # 47 条按「解码与 adb 调用 / 接管与回滚 / 守护与状态」拆成 3 个兄弟文件；
    # 假 adb 与夹具在 _usb_fakes.py，真机行为另由 test_device_usb.py 锚定。
    "test_unit_usb_phone.py": ["平台真值", "产品决策"],
    "test_unit_usb_phone_takeover.py": ["平台真值", "产品决策"],
    "test_unit_usb_phone_watch.py": ["平台真值", "产品决策"],
    # T10 方案 2（PC 侧后台轮询自动还原）：归属铁律来自 usb_phone 的账本契约，
    # 线程与非阻塞收尾来自 docs/handoff-tasks.md T10 的产品决策
    "test_unit_usb_autorestore.py": ["usb_phone.py", "产品决策"],
    # 错误注入：adb 失败 / 记录写失败 / 回滚失败时「映射该撤的撤、记录该退的退、
    # 无法确认恢复时保留记录」来自模块文档承诺的清理契约
    "test_unit_usb_phone_errors.py": ["平台真值", "产品决策"],
    "test_unit_usb_takeover.py": ["平台真值", "产品决策"],
    # 接管后半程按节拆出，真值来源与原文件相同
    "test_unit_usb_takeover_recovery.py": ["平台真值", "产品决策"],
    "test_unit_usb_takeover_residue.py": ["平台真值", "产品决策"],
    # 小模块异常/边界路径：期望来自各函数文档承诺的兜底语义（异常转返回值、
    # 状态回滚、按 0 处理），以及 update_check 的域名白名单契约
    "test_unit_coverage_edges.py": ["现状契约", "产品决策"],
    # 核心小模块异常/边界路径：规格读取失败要报可读错误、锁忙抛 TimeoutError、
    # 坏 burst_len 按 1 处理、组合切换停旧任务、报告解读坏数值按 0 兜底
    "test_unit_core_edges.py": ["现状契约", "产品决策"],
    # 断言式验收：规则格式/退出码/指标来源按工具契约定义
    "test_unit_acceptance_check.py": ["产品决策", "实测真值"],
    # CI/自动化：JUnit 是 CI 通用格式契约，SDK 断言「发的请求对不对」（路径/body/无鉴权），
    # API 导出真值是 wn_ctrl_api 的路由表——三者都不复制引擎判定逻辑。
    "test_unit_client_sdk.py": ["产品决策", "wn_ctrl_api.py"],
    "test_unit_api_contract_export.py": ["wn_ctrl_api.py", "现状契约"],
    # 路由一致性门禁：平台差异（WIN_ONLY / ANDROID_ONLY）是产品决策并写入 docs/api.md，
    # 两端路由集合由 Windows 路由表与 Android CtrlServer.java 两个独立实现互相对拍。
    "test_unit_api_routes.py": ["跨端对拍", "产品决策", "docs/api.md"],
    # 报告 HTML/CSV：与 Markdown 同源（build 真源），转义/结构/数字一致是契约
    "test_report_export_formats.py": ["实测真值", "report_gen.py"],
    # 画像反推：预设/参数范围/类型真值来自 spec（wn_conf），只断言拟合方向与可下发性
    "test_unit_profile_inference.py": ["spec/spec.json", "产品决策"],
    "test_unit_wn_trace.py": ["产品决策", "实测真值"],
    "test_unit_wn_har.py": ["产品决策", "协议真值"],
    "test_unit_wn_plot.py": ["产品决策", "实测真值"],
    "test_unit_wn_compare.py": ["产品决策", "实测真值"],
    "test_prop_config_tpl.py": ["规格真值", "跨端对拍", "数学真值"],
    "test_unit_wn_config.py": ["产品决策", "spec/spec.json",
                               "tools/wn_config.py", "wn_config_tpl.py",
                               "gui/configtpl.py"],
    "test_unit_wn_timeline.py": ["产品决策", "实测真值"],
    "test_unit_wn_i18n.py": ["产品决策", "spec/spec.json"],
    # 多语言运行时：语言解析/查表/回退是构造数据的实测，核心译文真值在 glossary.json
    "test_unit_i18n_runtime.py": ["产品决策", "i18n/glossary.json"],
    "test_unit_rules.py": ["产品决策", "现状契约"],
    "test_integration_rules.py": ["产品决策", "实测真值"],
    # 规则 GUI 纯逻辑：表单↔规则转换以 wn_rules.normalize_rule 契约为真值，
    # 故障默认值与状态码 int 化是「用户填的表单必须能被 normalize 接受」的产品决策。
    "test_unit_rules_gui.py": ["产品决策", "wn_rules.py"],
    # 实时曲线：容量/缩放/坐标是构造数据的纯函数实测，速率真值来自 GUI 已有的 _rate
    "test_unit_chart.py": ["实测真值", "现状契约"],
    # GUI 视图构建路径（规则/曲线面板）：数据来自 wn_rules 归一化规则，
    # 控件内容是「按数据摆进去」的构造真值，用假 widget 直接驱动。
    "test_unit_gui_views_tier4.py": ["实测真值", "产品决策"],
    # P0-1 整机接管：IPv4 报文结构与 RST 按 RFC 构造（协议真值），
    # 非管理员/缺驱动的降级与不开新门槛按产品决策，包级损伤时序是构造包实测。
    "test_unit_tun.py": ["平台真值", "产品决策", "RFC 1071"],
    "test_integration_tun.py": ["产品决策", "实测真值"],
    "test_unit_coverage_tier3.py": ["现状契约", "产品决策"],
    "test_unit_mutation_timeout.py": ["产品决策", "现状契约"],
    # 静默异常预算棘轮：真值是 2026-12-23 对产品源码的 AST 实测存量，
    # 「只许减不许增」是产品决策（新增静默 except 必须显式过 review）。
    "test_silent_except_budget.py": ["实测真值", "产品决策"],
    # 系统代理静态守卫：真值是 check_all.py 的 artifact 层清单与 Windows
    # 注册表路径；「local 层不得污染用户系统代理」是产品决策。
    "test_no_direct_sysproxy_write.py": ["tools/check_all.py", "产品决策"],
    "test_gate_device_and_exe_only.py": [
        "tools/check_all.py", "tests/_t_version.py", ".github/workflows/perf.yml", "产品决策"],
}

# 镜像断言登记：(文件, 被测符号) → 为什么可以这样比
# 「为什么」必须回答：这个值本身由谁保证？如果只能答「实现就是这么写的」，那就不该登记。
MIRRORS = {
    ("test_repair_accounting.py", "test_session_payload"):
        "产品决策：停止后再写出必须保持封账快照不变；前后状态不同，不是实现值自比",
    ("test_device_api.py", "SPEC_HASH"):
        "管线回显：接口有没有把 SPEC_HASH 传出来；值本身由 test_unit_spec 对 spec 文件哈希锚定",
    ("test_gui_text.py", "PRESET_SHORT"):
        "规格真值：GUI 没有自己抄一份短名（两边都从 spec 派生），这是同源检查而非取值检查",
    ("test_integration_ctrl.py", "PARAM_SPECS"):
        "管线回显：/api/spec 是否原样返回参数表；值本身由 test_unit_spec 对 spec 锚定",
    ("test_integration_ctrl.py", "SPEC_HASH"):
        "管线回显：接口是否带出规格指纹；值本身由 test_unit_spec 对 spec 文件哈希锚定",
    ("test_integration_ctrl.py", "build_preset_profile"):
        "管线回显：选中预设后 /api/status 是否回同一份参数；取值由 test_unit_profile 对 spec 锚定",
    ("test_integration_ctrl.py", "default_profile"):
        "管线回显：停止后是否回到直连档；取值由 test_unit_profile 对 spec 默认值锚定",
    # C1/C2 那条断言随分节搬到 malformed 文件，键按 (文件, 符号) 走，必须跟着迁
    ("test_integration_ctrl_malformed.py", "build_preset_profile"):
        "管线回显：配置事件的 last_profile 是否回同一份预设参数；取值由 test_unit_profile 对 spec 锚定",
    ("test_unit_defaults.py", "DEFAULT_COMBOS"):
        "跨端对拍：与 gen_spec 生成的 SpecGen.DEFAULT_COMBOS_JSON 逐字比对，spec 由 --check 保证同源",
    ("test_unit_defaults.py", "DEFAULT_SCENES"):
        "跨端对拍：与 gen_spec 生成的 SpecGen.DEFAULT_SCENES_JSON 逐字比对，spec 由 --check 保证同源",
    ("test_unit_defaults.py", "DEFAULT_SEED"):
        "跨端对拍 + 落盘回读：种子与 Android 生成值一致，且写进存档后能读回",
    ("test_unit_name_limit.py", "NAME_MAX"):
        "产品决策：截断结果长度不超过上限；具体 10 字由同文件字面量锚定",
    ("test_unit_name_limit.py", "_share_clean"):
        "幂等不变量：内置预设名不该被清洗函数改动，期望就是输入原值；这条证明的是「没多做事」",
    ("test_unit_http_framing_rules.py", "_down_head"):
        "幂等不变量：两个开关都关时必须原样返回，期望就是输入拼接；证明「没多做事」，不改写本身另有逐项断言",
    ("test_unit_profile.py", "DEFAULT_PROFILE_NAME"):
        "规格真值：直连档名派生自 spec 的 presets.direct.name，由 test_unit_spec 锚定",
    ("test_unit_profile.py", "MAX_COMBO_STEPS"):
        "规格真值：夹取后段数等于 spec 的 combo.max_steps，由 test_unit_spec 锚定",
    ("test_unit_spec.py", "COMBO_DOC"):
        "规格真值：本文件即以 spec.json 为真值来源，逐字重建后比对",
    ("test_unit_spec.py", "PARAM_NOTES"):
        "规格真值：本文件即以 spec.json 为真值来源",
    ("test_unit_spec.py", "SPEC_HASH"):
        "规格真值：对 spec.json 原始字节做 sha256 取前 8 位，与实现无关",
    ("test_unit_sysproxy.py", "SYSPROXY_OVERRIDE"):
        "产品决策：断言的是「我们写进去的就是这个值」，字符串内容本身是本地回环放行规则",
    ("test_e2e_journey.py", "_reg_snapshot"):
        "幂等不变量：接管前快照 vs 解除后重读，证明的是「注册表回到原样」而不是取值口径；"
        "该函数确实读到了真值另有中间断言（ProxyEnable==1、ProxyServer 等于本实例端口）兜着，"
        "不会因为快照恒返回空而假绿",
    ("test_unit_engine_protocol.py", "_redact_url"):
        "产品决策：用例表是手写的输入/期望对（不读实现），锁定「查询串的值一律不出现在输出里」这条不变量",
    ("test_unit_combo_guard.py", "cl_label_to_code"):
        "幂等不变量：传原始代码应原样返回，证明兼容分支不多做事；正向映射由同文件上一条断言与 wn_conf.CL_METRICS 锚定",
}

# 公式镜像登记：(文件, 行号) → 依据。行号变动会失效，用来提醒重新看一遍。
FORMULAS = {
    # 拆分后原第 172 行变成第 171 行（文件头从「令牌桶与 nap」改成通用说明）
    ("test_unit_engine.py", 171):
        "实测真值：cap = rate × BURST_SEC 的换算，BIT/字节与 BURST_SEC 由同文件字面量与 _t_spec_parity 跨端对拍锚定",
}


# ---------------------------------------------------------------- 源码符号

def load_symbols():
    """扫全部引擎模块，返回 (函数名集合, 常量名集合)。

    单模块时结果与「只扫 weaknet.py」完全一致；拆分后是各模块的并集，
    X4/X5 判定自动跟上，不会因为符号搬走而静默变弱。
    """
    funcs = set()
    consts = set()
    for path in _EM.engine_paths():
        src = io.open(str(path), encoding="utf-8").read()
        tree = ast.parse(src)
        funcs |= set(re.findall(r"^(?:async )?def ([a-zA-Z_]\w*)\(", src, re.M))
        for n in tree.body:
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                nm = n.targets[0].id
                if re.fullmatch(r"[A-Z][A-Z0-9_]{2,}", nm):
                    consts.add(nm)
        for n in tree.body:
            if isinstance(n, ast.ClassDef) and n.name == "G":
                for b in n.body:
                    if isinstance(b, ast.Assign) and len(b.targets) == 1 and isinstance(b.targets[0], ast.Name):
                        nm = b.targets[0].id
                        if re.fullmatch(r"[a-z_]{3,}", nm):
                            consts.add("G." + nm)
    return funcs, consts


FUNCS, CONSTS = load_symbols()


def _w_attr(node):
    """node 是 W.X / weaknet.X 时返回 X。"""
    if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
            and node.value.id in ("W", "weaknet")):
        return node.attr
    return None


def w_symbol(node):
    """整棵子树恰好是「被测符号」时返回名字：W.常量 / W.函数() / 裸函数()。"""
    nm = _w_attr(node)
    if nm and nm in CONSTS:
        return nm
    if isinstance(node, ast.Call):
        f = node.func
        nm = _w_attr(f)
        if nm and nm in FUNCS:
            return nm
        if isinstance(f, ast.Name) and f.id in FUNCS:
            return f.id
    return None


def has_weaknet_ref(node):
    for x in ast.walk(node):
        if isinstance(x, ast.Attribute) and isinstance(x.value, ast.Name) \
                and x.value.id in ("W", "G", "weaknet"):
            return True
        if isinstance(x, ast.Name) and x.id in FUNCS:
            return True
    return False


def independent(node):
    """这一侧能不能独立给出期望值。

    判据：不含被测实现引用，且不是裸变量/下标（那通常是被测输出），
    并且至少含一个字面量、调用或运算 —— 即「自己算出来的」。
    """
    if has_weaknet_ref(node):
        return False
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return all(independent(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        return all(independent(v) for v in node.values if v is not None)
    if isinstance(node, ast.BinOp):
        return independent(node.left) and independent(node.right)
    if isinstance(node, ast.UnaryOp):
        return independent(node.operand)
    if isinstance(node, ast.Compare):
        return True
    if isinstance(node, (ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp)):
        return True
    if isinstance(node, ast.Call):
        return all(independent(a) for a in node.args)
    return False


def _root_name(node):
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else ""


def has_const_ref(node):
    """子树里有没有引用 weaknet 的常量（含 W.Bucket.BURST_SEC 这种多级属性）。"""
    return any(isinstance(x, ast.Attribute) and _root_name(x) in ("W", "weaknet")
               for x in ast.walk(node))


def formula_mirror(node):
    """断言里有没有「实现常量参与乘除」——典型的抄实现公式。

    只看乘除本身是否含实现常量：`"😀" * 13` 这种构造输入的运算不算。
    """
    for x in ast.walk(node):
        if isinstance(x, ast.BinOp) and isinstance(x.op, (ast.Mult, ast.Div)):
            if has_const_ref(x):
                return True
    return False


# ---------------------------------------------------------------- 扫描

def scan_text(text):
    """对一段测试源码做检查，返回 (flags, assert 数)。flags: [(kind, lineno, key, detail)]"""
    tree = ast.parse(text)
    lines = text.splitlines()
    flags = []
    n_assert = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assert):
            continue
        n_assert += 1
        t = node.test
        if not (isinstance(t, ast.Compare) and len(t.ops) == 1):
            continue
        # X3 恒真
        if isinstance(t.ops[0], ast.Eq) and ast.dump(t.left) == ast.dump(t.comparators[0]):
            flags.append(("X3", node.lineno, "", lines[node.lineno - 1].strip()[:100]))
            continue
        if not isinstance(t.ops[0], ast.Eq):
            continue
        a, b = t.left, t.comparators[0]
        is_formula = formula_mirror(t)
        # 公式镜像只报 X6：它已经要求登记，不必再按普通镜像报一次，
        # 否则同一条断言要进两张表，维护成本翻倍且容易漏。
        if not is_formula:
            for x, y in ((a, b), (b, a)):
                sym = w_symbol(y)
                if not sym:
                    continue
                if independent(x):
                    continue
                flags.append(("X4", node.lineno, sym, lines[node.lineno - 1].strip()[:100]))
                break
        # X6 公式
        if is_formula:
            flags.append(("X6", node.lineno, "", lines[node.lineno - 1].strip()[:100]))
    return flags, n_assert


def scan(path):
    return scan_text(io.open(str(path), encoding="utf-8").read())


def check(verbose=False, tests_dir=None, sources=None, mirrors=None,
          formulas=None, root=None):
    """检查。参数可注入，便于用临时目录验证「它真的会红」。"""
    problems = []
    tests_dir = Path(tests_dir) if tests_dir else TESTS
    root = Path(root) if root else ROOT
    sources = SOURCES if sources is None else sources
    mirrors = MIRRORS if mirrors is None else mirrors
    formulas = FORMULAS if formulas is None else formulas

    # 递归扫描：tests/perf/ 下的 5 个用例同样是正式回归资产，
    # 只 glob 顶层会让它们长期逃过「期望从哪来」的检查。
    tests = sorted(p.relative_to(tests_dir).as_posix()
                   for p in tests_dir.rglob("test_*.py"))
    # X1 覆盖
    for fn in tests:
        if fn not in sources:
            problems.append("X1 %s 未在 SOURCES 登记真值来源" % fn)
    for fn in sources:
        if fn not in tests:
            problems.append("X5 SOURCES 里的 %s 已不存在" % fn)
    # X2 来源可解析
    for fn, srcs in sources.items():
        if not srcs:
            problems.append("X2 %s 的来源为空" % fn)
        for s in srcs:
            if s in TAGS:
                continue
            if re.match(r"^RFC \d{4}", s):
                continue
            if (root / s).exists():
                continue
            problems.append("X2 %s 的来源无法解析：%s" % (fn, s))
    # X4 / X6 登记
    seen = set()
    total = 0
    for fn in tests:
        flags, n = scan(tests_dir / fn)
        total += n
        for kind, ln, key, detail in flags:
            if kind == "X3":
                problems.append("X3 %s:%d 断言两侧完全相同" % (fn, ln))
            elif kind == "X4":
                seen.add((fn, key))
                if (fn, key) not in mirrors:
                    problems.append("X4 %s:%d 镜像断言未登记：%s | %s" % (fn, ln, key, detail))
            elif kind == "X6":
                seen.add((fn, ln))
                if (fn, ln) not in formulas:
                    problems.append("X6 %s:%d 公式镜像未登记 | %s" % (fn, ln, detail))
    # X5 白名单过期
    for fn, key in mirrors:
        if (fn, key) not in seen:
            problems.append("X5 MIRRORS 登记已过期：%s / %s" % (fn, key))
    for fn, ln in formulas:
        if (fn, ln) not in seen:
            problems.append("X5 FORMULAS 登记已过期：%s:%d" % (fn, ln))

    if verbose:
        print("模块                                用例  断言  来源")
        for fn in tests:
            _f, n = scan(tests_dir / fn)
            cnt = len(re.findall(r"^def test_", io.open(str(tests_dir / fn), encoding="utf-8").read(), re.M))
            print("  %-34s %4d  %4d  %s" % (fn, cnt, n, "、".join(sources.get(fn, ["（未登记）"]))))
        print("\n共 %d 个模块、%d 条断言；镜像登记 %d 组、公式登记 %d 组"
              % (len(tests), total, len(mirrors), len(formulas)))

    if problems:
        print("\n发现 %d 个问题：" % len(problems))
        for p in problems:
            print("  " + p)
        return 1
    print("期望来源检查通过：%d 个模块、%d 条断言、%d 组镜像均已登记来源"
          % (len(tests), total, len(mirrors)))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="测试期望来源检查")
    ap.add_argument("--list", action="store_true", help="打印各模块来源与断言数")
    args = ap.parse_args(argv)
    return check(verbose=args.list)


if __name__ == "__main__":
    sys.exit(main())
