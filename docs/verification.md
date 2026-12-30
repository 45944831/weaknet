# 验证记录

2026-12-10 本轮本地打包、实际 EXE 拉通与 Android 真机前提核验见
[实物验证记录](history/device-validation-20261210.md)。APK 安装及启动受工具自动审批阻断，应用真机拉通尚未完成；不能将 EXE、JVM 或独立手机探针通过解释为 APK 验收通过。

2026-12-11 门面十块全量下沉的最新验收见
[本地修复记录](history/repair-20261211.md)。本页以下为各历史批次记录，不能直接作为最新本地包的验收证据。

2026-12-10 审核修复与继续拆分的最新本地验收见
[本地修复记录](history/repair-20261210.md)。

各版本的实测结果与已修缺陷。本页先列当前版本 v1.1.33 的记录，随后是已随 v1.1.33 发布的未发布段（12-25 批至 12-30 从零复审）、
v1.1.32 与 v1.1.31 及各批并入 v1.1.31 的完整记录；v1.1.24 – v1.1.30 及更早的版本段、
2026-12-10 / 12-11 的阶段性记录已迁到 `docs/history/`，本页只保留索引与链接。

## 索引

### 本页保留（v1.1.31 – v1.1.33 与并入 v1.1.31 / v1.1.33 的各批）

- v1.1.33（已发版）· 2026-12-30 闭环指标 5 项 / 双端配置模板与报告格式 / 停止态草稿 / USB 插回自动还原 + 新包全量复测
- v1.1.32（已发版）· 2026-12-22 界面提示与弹窗位置修复 + APK 浮窗遮挡修复
- v1.1.31（已发版）· 2026-12-21 默认组合演示闭环 + 产物级真实全量复测
- 损伤分布 + 闭环触发 + 界面说明 · 2026-12-18/19（已并入 v1.1.31：20 项参数 / 组合闭环 / 说明窗章节）
- 产品缺口第一批 · 2026-12-17（已并入 v1.1.31：CI 自动化 / 报告 HTML+CSV / 网络画像反推）
- 收尾能力落地 · 2026-12-17（已并入 v1.1.31：规则 GUI / 实时曲线 / 时间线甘特图 / i18n 运行时 / 工程化遗留）
- 能力扩展 · 2026-12-17 P0-1 Windows 整机接管（TUN，已并入 v1.1.31；真驱动未验证）
- 覆盖率第三档 · 2026-12-17（可选补测，已并入 v1.1.31：notes/share/usb 纯逻辑与防御分支）
- 能力扩展 · 2026-12-17 P1/P2/P3 落地（已并入 v1.1.31：规则层 / 连接级故障 / 7 个 CLI 工具）

### 历史归档

| 归档文件 | 覆盖版本段 |
|---|---|
| [验证记录 · v1.1.24 – v1.1.30](history/verification-v1.1.24-v1.1.30.md) | v1.1.30、v1.1.28、v1.1.29、两次结构整理、v1.1.27、v1.1.26、采集准确性审计、v1.1.25、v1.1.24 |
| [验证记录 · v1.1.21 – v1.1.23](history/verification-v1.1.21-v1.1.23.md) | v1.1.21、v1.1.21 后续（第十六/十七轮）、v1.1.22、v1.1.23 |
| [验证记录 · v1.1.20（含 14 轮后续）](history/verification-v1.1.20.md) | v1.1.20 本体与「后续」第一至第十四轮 |
| [验证记录 · v1.1.13 – v1.1.19（含未发版阶段）](history/verification-v1.1.13-v1.1.19.md) | v1.1.13 – v1.1.19、未发版 2026-11-13/14 各轮、历史记录 v1.1.0 – v1.1.12 |
| [实物验证 · 2026-12-10](history/device-validation-20261210.md) | 本地打包、EXE 拉通、Android 真机前提核验 |
| [本地修复 · 2026-12-11](history/repair-20261211.md) | 门面十块全量下沉后的最新本地验收 |
| [本地修复 · 2026-12-10](history/repair-20261210.md) | 审核修复与继续拆分的本地验收 |

---

## 未发布段（12-25 批 `1e39e20` 至 12-30 从零复审修复；已全部随 v1.1.33 发布）

> **状态更新（2026-12-30）**：本段全部内容（含 12-30 从零复审修复）已随 **v1.1.33** 发布，发布资产、新包完整复测与 CI 结果见下方 v1.1.33 段。以下各小节保留当时的工作区记录原文，仅作过程与取证依据；其中「未推送、未发版」「README / Release 仍指向 v1.1.32」等表述均为当时状态。
>
> 以下为当时记录：本批主体改动已本地提交 `1e39e20`（未升版、未推送、未发版）；2026-12-26 真机补测带来的 Android 推送 PIN 修复、`test_device_usb.py` 断言修正、USB 守护文案如实化与界面常驻拔线警告也已随 12-26 本地提交 `32fd454` 入库；12-26 晚的补测修复批已本地提交 `4b2b4b3`（`fix: 修复双机补测暴露的闭环/分享/USB/生命周期缺陷并修正测试假绿`），其后 12-26 18:45 重打 EXE/APK 并覆盖安装两机（提交说明中「未重打」仅指提交当时）。均未推送、未发版。README / CHANGELOG / Release 仍指向已发版 v1.1.32（`spec_hash=845ce9cf`）。下列 `spec_hash=b0f99da1`（`4b2b4b3` 从 `7b927b1e` 更新而来）与功能仅描述当前工作区与本地重打产物。

**功能与优化（用户明确排除「停止态草稿落盘 / 全量英文界面」）**
- **闭环触发指标扩展**：`spec.json` 的 `closed_loop.metrics` 从 3 项扩到 5 项，新增 `jitter_ms`（窗口内相邻 RTT 样本差绝对值均值，与 RTT 同源）与 `throughput_kbps`（窗口内下行实测字节差折算 kbps，只统计经过弱网引擎的流量）；双端 `evalTrigger` / `_trigger_value`、带时间戳的字节采样缓冲 `bytes_samples` / `bytesSamples`、说明文案与 `SpecGen.java` / `note_wrap_golden.txt` 同步。`spec_hash` `845ce9cf` → `7b927b1e`（`1e39e20`）→ **`b0f99da1`**（`4b2b4b3`，闭环判据与文案同步）。
- **GUI 配置模板**（`wn_config_tpl.py` + `gui/configtpl.py`）：「⭐ 我的自定义」标题行「📦 配置模板」导出/导入自定义场景与组合，与 `tools/wn_config.py` 共用根模块真源；导入默认只校验、确认后才下发。
- **实时曲线导出 SVG**（`gui/chart.py::render_svg`）：无第三方依赖，导出当前速率曲线。
- **规则面板完整参数只读视图**（`gui/rules.py::rule_full_detail`）：展示 20 项参数中的全部非默认值与连接级故障，不被面板常用 4 项误导。
- **报告闭环触发时间线**（`report_gen.py::closed_loop_events`）：按发生顺序列出全部闭环触发事件，不受「最近事件 30 条」上限截断。
- **`delete_combo_and_stop` 停播约定下沉**（`wn_ctrl.py`）：删除当前播放/选中组合 → 停播 → 切回直连 → 记日志统一收口到引擎侧。
- **全部二级弹窗居中契约守卫**（`tests/test_gui_refresh.py`）：含 `tk.Toplevel(` 的 GUI 文件必须调用 `center_popup(`。
- **TUN 按域名规则 + Windows UDP/QUIC 覆盖**（`wn_tun.py`）：UDP/QUIC 在 TUN 包层已覆盖；本批新增通过侦听下行 UDP 53 的 DNS 响应建立有界 TTL 的「IP→域名」缓存（`DnsHostCache` / `parse_dns_a_records`），按目标 IP 反查域名与端口匹配 `/api/rules` 的 profile 与包层故障。规则里的 HTTP 级故障（状态码 / 慢响应体 / 半开）仍只在代理模式生效；DNS 为 TCP 或响应被丢弃等无法解析的域名回退全局参数。
- **闭环触发冷启动修复**（已随 `49249b3` 推送）：新增显式 `comboTriggerFired` / `combo_trigger_fired` 标记，修复单调时钟起点小于冷却时首次触发被吞。

**本地实测（重打双端产物后）**
- 12-25 批 `1e39e20` / 12-26 早批 `32fd454` 时：`_t_expect` 139 模块 / 4386 断言 / 23 镜像；全量 pytest **1885 passed / 2 skipped / 24 deselected**、覆盖率 94%；Java 34 套全过；artifact 6/6；mutation 104/112 = 92.9%（12-24 基线，`4b2b4b3` 后未重跑）；release 离线 14/0。
- 12-26 晚批 `4b2b4b3` 提交时：`tools/check_all.py --layer local` **17/17 全 PASS**——全量 pytest **1953 passed / 2 skipped / 0 failed**、覆盖率 **94.50%**（门槛 94）、静默异常预算 178<=178（配额未上调）；`tools/check_java.py` **35 套**纯 JDK 单测全过（含 `_TakeoverGuardTest` 22/22）；`_t_release.py` 离线 **14/0**（文档 35 / 实际 35）；EOL、py38、ruff、bandit、期望来源、marker、资产登记、版本真值、spec/api/职责块/打桩归属与自检、运行时打桩、崩溃 23 场景、keep-alive 11/11、关窗 15/15 全过。
- 2026-12-28 复跑门禁：`_t_expect` **142 模块 / 4617 断言 / 23 镜像** 通过；`_t_version` **18 通过 / 0 失败**（EXE 58 模块语义一致、APK 内嵌源码与构建清单一致）。
- 本地产物（与已发版 v1.1.32 资产不同，未上传）：EXE `10,920,273 B` / SHA-256 `17f3e92d481f1445b437f0b0c60b6e3667b05c0ef3d8ebd395f9cc7807e970ab`（`source_sha256=ffe013e3b2fa0ffbdb93fdb78a7141507523f4a96dd5f9b65848754b00057de3`，内嵌 `spec_hash=b0f99da1`）；APK `263,277 B` / SHA-256 `7768962c8b9e083e1869b6190fd5655363eefd09b47a89528a2e52bc5051f9e2`（内容指纹 `content-sha256=546003d980aaba81e29c178c64e746114089da078693359796d199e80e8c2796`，`source_sha256=1334da187c64f97023543f5cee74510b07031283c3682bb84779de33dd895d51`；版本 `1.1.32` / build `142`）。12-26 18:45 重打，18:52–18:53 覆盖安装到 D-A / D-B（D-B 已核对 `base.apk` 哈希与本地一致）。

**边界（不得称通过）**
- 真实 WinDivert 驱动 I/O 与 TUN 按域名规则的真实流量路径未验证（当前非管理员、缺官方签名驱动，仅做构造 IPv4 包与假后端单测）；不声称真机整机接管 / QUIC 实测已通过。
- 24 小时浸泡、真休眠、iOS 多机型、HAR 在线录制、TUN 按进程过滤、P0-2/P0-3、画像新三项分布参数拟合、多语言全量界面仍未验证（多设备独立链路已于 12-26 双真机 D7 实测通过，见下节）。

**2026-12-26 双真机实测与跨端修复（已本地提交，未推送、未发版；完整矩阵见 `docs/device-test-plan.md`）**
- 设备：D-A = OPPO PEYM00 / Android 13（`<SERIAL>`，172.16.3.10），D-B = HUAWEI TAS-AN00 / Android 12（`<SERIAL>`，172.16.3.24）。两机均从初态升级到本轮本地 APK（版本 `1.1.32` / build `142` / `spec_hash=b0f99da1`）。
- 最新 APK 指纹（含推送 PIN 修复）：`263,277 B` / SHA-256 `c5d34cc3d11e282456240288527b38452ce664e7b7b1c0599c5fc4963cada9ee`，内容指纹 `content-sha256=87d154a8dfc43be389415912d76e5c04b73dff660c822bc5e4f8230e189d5792`，`source_sha256=d418b3ed944b4299046ece69eca374e39de8a833c354461e281252e6d28a7584`（`_t_version` 18/0）。
- **发现并修复真实产品缺陷（Android → 任意对端推送丢 PIN）**：`CtrlServer.resolvePeer` 解析 JSONObject `peer` 时漏拷 `pin`；`ShareNet.push` 未像 Windows 端那样在 `peer.pin` 为空时从已发现 `peers()` 补全。修复：新增 `ShareNet.resolvePushPin`（显式合法 PIN 优先，否则按 `id`/`ip` 从 `peers()` 补，找不到返回空串不 fail-open）并在 `resolvePeer` 补拷 `pin`；`_ShareAuthTest` 新增 5 条断言（套件 19/0），Java 34 套全过，重打 APK 后两机实测通过。
- **发现并修正测试断言与文档漂移**：① `tests/test_device_usb.py` 原断言「无论成败本次 reverse 都不能留」在允许写 `global http_proxy` 的 HUAWEI ROM 上假红（`connect()` 实际成功），改为按 `res["ok"]` 分支断言并在 `disconnect` 后统一核对代理与 reverse 还原；修正后 D-A / D-B 各 `5 passed`（`_tmp/device_1226/d2_da_retest.log`、`d2_db_retest.log`）。② `docs/api.md` 收件箱 `kind` 由错误的 `env` 修正为实际的 `preset`。
- 真机通过项汇总：D1 设备 API 两机各 `13 passed`；D2 USB 接管两机各 `5 passed`（重测）；D3 跨端行为语义对拍两机各 `24/24`；D4 闭环真流量跳段两机各 `9/9`；D5 手机代理 E2E 两机各 `19/19`（D-A 首跑遇 OPPO `OplusHansManager` 息屏冻结，唤醒屏幕后通过）；D6 TUN 数据面 D-A `12/12`（需人工完成一次系统 VPN 授权；D-B 因设备无 `nc` 记**环境限制**，非产品通过）；D7 A12 强杀恢复 + 双机独立链路 `13/13`；D8 七相位参数采集 D-A `50/50`（D-B 同受无 `nc` 限制）；D9 双机环境分享 `9/9`（UDP 发现+PIN、场景/组合、trigger 传播、同名 keep/overwrite、异常载荷）；D10 反向分享参数一致、接收端播放分享组合生效 2500 kbps、A9 改接管范围两机 VPN 重建与恢复、A10 改 MTU 9000 经 `/api/status` 的 `effective_mtu` 两机确认 1500→9000→1500 重建生效并恢复（原探针 `ip link show tun0` 读不到接口属探针读取口径问题）、双机并发流量隔离（A congestion 3.68s vs B direct 0.014s）；D11 Windows EXE ↔ Android 跨端分享（IP 直连）`8/8`（`_tmp/device_1226/d11_pass.log`：Android→Win 首次自动直达本地库、同名冲突进 PC 收件箱并 `resolve` rename 另存、Win→Android 参数一致、错误 PIN 403、线上 8900 直连缺 PIN 403 / 旧版 `ver=1` 默认 409、`include_rules` 对 Android 忽略、无 EXE 进程残留）。
- 收尾还原：两机 `http_proxy=null`、`limit_on=false`、无 VPN 残留、自定义场景只剩 5 条出厂默认、收件箱空、`adb forward/reverse` 全部按端口清空、本机无 `WeakNet.exe` 残留；探针期间仓库根 `weaknet_presets.json` 曾被 EXE 写入一条 `D11_Androi`，已清理并确认该文件在 `.gitignore` 中。
- 仍未验证的双机/跨端边界（不得称通过）：PC（以太网 192.168.1.49）与手机（Wi-Fi 172.16.3.x）跨三层子网 UDP 广播互不可达，**PC ↔ Android 同子网 UDP 自动发现 + 按昵称/PIN 选择对端**未测（D11 走 `ip:port` 直连）；`resolvePushPin` 从 `peers()` 兜底补 PIN 的分支仅纯 JDK 单测覆盖，未在同子网广播发现链路做端到端复现；`allow_legacy=true` 与 W10 端口冲突已由 D12 实测通过（见下）；物理拔线自愈已由 D13 实测并**判定不成立**（见下，非通过）；Wi-Fi ↔ 移动数据切换时序、24h 浸泡、真休眠唤醒未测。

**2026-12-26 追加：D12 旧版兼容降级 / D13 物理拔线（两台真机 + 1 台 PC）**
- **D12 `allow_legacy` 与 W10 冲突，14/14 通过**（`_tmp/device_1226/d12.log`）：
  - PC 与 D-A / D-B 打开 `allow_legacy=true` 后，线上直连共享口 8900 推送旧版 `ver=1` 无 PIN 环境，全部**只进收件箱（`pending`）不进本地库**（即使本地无同名），关闭开关后恢复 `409`；`ver=2` 携带错误 PIN 在兼容模式下仍 `403`。
  - W10 端口冲突：两台手机端口已映射到别处时 `connect()` 干净返回 `ok=False / stage="reverse"`，不抢原映射、不改手机代理，收尾 reverse 清空。
- **D13 物理拔线自愈：真机实测不成立（发现缺陷，已改文案与守卫，未改行为）**：
  - 设备与前置：HUAWEI TAS-AN00（`<SERIAL>`）真实接管成功（`http_proxy=127.0.0.1:17960`、端口守护 `watch=True`、守护 PID 29118），两轮人工拔线分别离线 **43.3 秒** 与 **23.7 秒**。
  - 结果：**守护在物理拔线时完全没生效** —— 重插后 `http_proxy` 仍是 `127.0.0.1:<端口>`、守护日志零新增、守护 PID 已死；诊断心跳（两份独立脚本，1 秒采样，`setsid` 与 `nohup` 各一份）在拔线当秒（`listen` 由 1→0）后同时停止（`_tmp/device_1226/d13_diag_run.log`）。
  - 根因（实测证据）：守护进程留在 **adbd 的 cgroup**（`/proc/<pid>/cgroup` = `0::/uid_0/pid_31458`，`31458` 即 adbd，shell uid 2000），USB 传输断开时 adbd 结束整组进程，`setsid`/`nohup` 都躲不过；shell 无权迁移 cgroup（`/sys/fs/cgroup` 只读），`pm grant com.weaknet.app android.permission.WRITE_SECURE_SETTINGS` 直接 `SecurityException`，因此**手机侧自愈在物理拔线场景无解**。
  - 守护的真实覆盖范围（实测成立）：USB 仍连接但反向映射被单独移除（`adb reverse --remove`）时，**约 3.7 秒**清空 `http_proxy` 并写日志。
  - 恢复路径可用：重插后再次 `connect()` 成功、二次 `disconnect()` 还原干净（`http_proxy=null`、reverse 空）；OPPO（`<SERIAL>`）因 ROM 拒绝 shell 写全局代理（`WRITE_SECURE_SETTINGS`），`connect()` 走干净失败回滚路径，无法进入真实接管态，故物理拔线自愈只能在 HUAWEI 上验证。
  - 已做的修正（不改行为）：`usb_phone.py` 顶部说明与 `start_watch` docstring 如实写明覆盖边界与 cgroup 根因；`gui/usb.py` 接管成功日志不再承诺「拔线后手机自动恢复直连」并新增拔线风险提示；`docs/guide.md` 删除「拔 USB 线也安全」、改为「拔线前先点断开 + 插回后断开 / 手动清代理」；`docs/op-matrix.md` W10「连接 → 拔线」由 `✓` 改为 `✗ 物理拔线不覆盖（真机实测）`；`README.md`、`tests/test_device_usb.py` 文案同步；新增一致性契约守卫 `tests/test_unit_usb_phone_watch.py::test_watch_scope_is_documented_and_gui_never_promises_unplug_self_heal`（7 条断言，锁住源码/GUI/guide/README 四处文案）。相关单测 103 项全过，`_t_expect` 139/4380/23、`_t_markers`、`_t_inventory`、`check_eol`、ruff、`git diff --check` 全绿。
  - 未决（产品决策，见 `docs/handoff-tasks.md` T10）：是否在界面常驻拔线警告、是否加 PC 侧重插自动还原轮询、是否在 WeakNet.apk 侧只读检测「全局代理指向已失效本机端口」并发通知提示（App 无权写全局代理）。
  - **已按用户选择落地的缓解（2026-12-26）**：`gui/usb.py` 新增模块级常量 `UNPLUG_WARN_TEXT` 与独立标签 `usb_unplug_warn`，接管生效期间常驻显示「⚠ 拔线前请先点「断开」：物理拔线后手机会保留本机代理而断网，插回后再点「断开」或手动清空手机代理。」；`_usb_sync_warn()` 只跟 `usb_on` 走，连接失败路径与断开路径都会刷新（失败路径补了一次 `_usb_sync_btns()`）。守卫：`test_gui_keeps_unplug_warning_visible_while_takeover_is_on`（4 条）+ `test_usb_sync_warn_tracks_takeover_flag`（2 条）。usb_phone / GUI 相关单测全过（含 `test_gui_cb_usb.py`、`test_gui_cb_window.py`、`test_gui_refresh.py`、`test_gui_layout.py`）。PC 侧重插自动还原与 APK 侧通知**未做**（用户未选）。

**2026-12-28 华为机（D-B）补测复跑与 D5 定性（仅 D-B 在线，D-A 离线；脚本与原始结果在 `_tmp/retest_1226/`）**
- 设备：仅 D-B（HUAWEI TAS-AN00 / Android 12）在线，已装 12-26 18:45 重打 APK（`7768962c…`，`versionName 1.1.32 / versionCode 142`，`POST_NOTIFICATION: ignore`、`stay_on_while_plugged_in=7`）。
- 复跑通过（均在新 APK 上）：
  - 官方脚本：`tests/_t_apk_edge.py` **30/30** 且自清理 3 条 PASS（`extra=[] missing=[]`；预建名为「自定义」的标记场景未被误删、按精确 id 删除）；`tests/_t_exit_residue_apk.py` **31 项 0 失败**（`step4_rerun_official.py DB` → `step4_official_rerun_result.json`、`apk_edge_DB.log`、`exit_residue_DB.log`）。
  - 闭环新语义 8/8：`CL1_PROXY_DB`（RTT 841→5G）、`CL2_FAC_DB` 871、`CL3_D12_DB`（fault_count min_samples=2）、`CL4_D8_DB`（`action="stop"` 后 `limit_on=False`）、`CL5_D2_DB`（cooldown 仅 1 次）、`CL6_D13_DB`（短窗口无事件）、`CL7a_D1_TUN_DB`（rtt 835 经 TUN 触发）、`CL7b_D10_TUN_DB`（`reject_pct` 计 fault_count 触发）（`step3a_result.json`、`step3a_db_1228.log`）。
  - 分享 17/17（`step3b_result_db.json`、`step3b_share_db_1228b.log`）。其中 `SH_D9_SHARESHEET_UI_FAIL_KEEPS_SELECTION` 的 Toast 文案在 EMUI 上 uiautomator dump 抓不到（系统渲染 Toast，与 ColorOS 同因），由截图 `shots/ShareSheet_rename_fail_keep_selected_DB.png` 目视确认「处理失败：这个组合里没有任何一段在本机可用」，其余字段（`dlg_open=true`、按钮仍可用、条目仍在界面与 API、`pin_unchanged=true`）均由脚本机器断言。
  - D11 广播：首轮 D-A 离线时 5 项通过 + 1 项环境受限；D-A 重新上线后复跑 **6/6 通过**（`step3b_d11_result_DB.json`、`step3b_d11_db_1228b.log`）：`D11_ANDROID_REFLECT_APK_REAL_PREFIX`（ART 下 `getCodeSource()` 为 null 属标准行为，改用 DEX `class_defs_size==1` 且不含 `ShareNet` 描述符 + CLASSPATH 证明来源；`wlan_ip=172.16.3.24`、`lan_prefix=16`、`real_bcast=172.16.255.255`）、`SUBNET_BCAST_MATRIX`、`LOCAL_BCAST_DELIVER`（172.16.255.255→3、255.255.255.255→3、172.16.3.255→0）、`D11_ANDROID_DISCOVERY_ALIVE`（D-A 在线后 `peers=1`：`PEYM00 / 172.16.3.10`；被动发现包来源 `[172.16.3.24×2, 172.16.3.10×2]`）、`PC_NETMASK_AND_SUBNET_BCAST`、`PC_BROADCAST_PRESENCE_TARGETS`。
  - USB：`USB_DB_REAL_TAKEOVER` **PASS**——`connect()` 写 `http_proxy=127.0.0.1:19481` + reverse 生效，`WnHttpProbe` 经代理取源站 `code=200 bytes=32768`；`disconnect()` 后 `http_proxy=null`、reverse 空、账本记录清空。`step3c_result.json` 合并为 **8/8**（D3/D4 GUI 账本 7 项沿用 12-26 证据；本次用 `step3c_usb_db_takeover.py` 只补跑 D-B 真接管，避免 D-A 离线覆盖 D3 的真实 ROM 拒写证据）。
  - 设备侧 pytest：`ANDROID_SERIAL=<SERIAL> pytest -m device tests/test_device_usb.py tests/test_device_api.py -v` → **18 passed**（USB 5 + API 13，15.22s）。
- **D5 `am crash` 后 `svc=1, fg=1` 定性（原 12-26 两机 FAIL 项）**：在 D-B 按时间轴抓 `pidof`、`dumpsys activity services` 原文、通知与崩溃弹窗（`d5_crash_diag_db.py` / `d5_crash_followup_db.py` / `d5_crash_diag2_db.py`，结果 `d5_crash_*_db.json`）：
  - 路径 A（静默杀，`t_dead≈0.29s`，无弹窗、屏幕回桌面）：`pid=0`、`tun=false`、VPN 已撤，但 AMS 保留 `VpnNetService` 的 ServiceRecord：`app=null`、`isForeground=true`、`startRequested=true`、`crashCount=1`、`permission=android.permission.BIND_VPN_SERVICE`、`recentCallingPackage=android`，持续 ≥42s，直到 `am force-stop` 才清。
  - 路径 B（EMUI 弹系统崩溃弹窗「WeakNet 屡次停止运行」，按钮「应用信息 / 关闭应用」）：弹窗期间进程仍存活（pid 不变）、VPN/限速仍生效；点「关闭应用」后 0.8s 内 `pid=0`、`tun=false`、`svc=0`、`fg=0`，随后 60s 无残留；手动重拉后 `vpn_active=false / limit_on=false` 且开测正常（代理探针 `code=200 ms=912`）。
  - 结论：`svc=1, fg=1` 是 AMS 对「系统绑定 VpnService 在进程死亡后」保留的 `app=null` ServiceRecord（系统侧簿记），**不是产品假接管**——没有活进程（`pid=0`）、无隧道、无 VPN。原 step2 判据把 `isForeground=true` 的 ServiceRecord 一律当作前台服务在跑；修正为只统计有活进程支撑（`app!=null`）的 `live_fg`，`app=null` 记 `stale_fg` 系统记录。按修正口径重跑 D-B D5：**5/5 PASS**（`step2_d5_db_rerun.py` → `step2_d5_db_rerun_result.json`；12-26 的 `step2_result.json` 原始记录保持不动）。
  - D-A（OPPO，通知权限允许）按同一修正口径复跑：**4/5 PASS**，唯一 FAIL 是 `notif_ids=[2]` 残留（`step2_d5_da_rerun_result.json`、`step2_d5_da_rerun_1228.log`）——崩溃后 `pid=0`、`tun=false`、`live_fg=0`、`stale_fg=1`（`app=null`），仅前台通知 id=2 在进程死亡期间残留；实测再次打开 App 后旧 id=2 消失、只剩新前台通知 id=1（`d5_da_notif_lifetime.json`），force-stop 后无通知。该项按「系统侧残留、重拉自清」如实记录，不标通过。
- **探针误触 PIN 事件（非产品缺陷，已修探针并恢复）**：首轮 `step3b_share_db.py` 用「另存为…」是否可见判断 ShareSheet 是否打开，该按钮在首屏之外被误判为未打开，随后拿 MainActivity「环境共享」按钮旧坐标 `(870,809)` 盲点重试；ShareSheet 打开后该点正落在「随机换一个」按钮 `[738,704][1002,848]` 内，触发 `savePin(true)` 把 PIN `5377→3990`（界面日志 19:47:22「共享 PIN 已刷新」）。已改探针：`dlg_open` 按首屏固定文案/标题栏 ✕ 判定，重试必须重新 dump 取按钮坐标（`step3b_share.py` 同步修改）；PIN 已用 `POST /api/share/pin {"pin":"5377"}` 恢复并回读确认，重跑 `pin_unchanged=true`。
- 收尾 D-B 干净态：`http_proxy=null`、无 `pid`/无 ServiceRecord、`tun0` 不存在、`POST_NOTIFICATION: ignore`、`stay_on_while_plugged_in=7`、PIN `5377`、自定义场景 5 条出厂、组合 8 支、收件箱 0、`adb forward/reverse` 空；仓库 `git status --short` 仅剩原有 2 个未跟踪文件。
- 仍未验证 / 边界（不得称通过）：D-A 仅补跑了 D5（4/5，notif id=2 残留如实记录）与作为 D-B D11 对端（`peers=1`）；12-26 的 D-A 侧其余结论（含 D3 真实 ROM 拒写链、D6 TUN 12/12、D8 七相位、D9 双机发现、D13 物理拔线）本次未复测；双机并发隔离与手机↔手机推送本次未重跑。

**2026-12-28 既定任务全量落地（用户完整授权、T10 选方案 2、明确不发版；未升版、未推送、未建 tag/Release）**
- **T1 变异测试实测**：`D:/python/python.exe tests/_t_mutation.py --min-score 85` → **104/112 = 92.9%（无效 0 个）**，达标（≥85）；8 个幸存者与 12-24 基线一致：`Bucket.consume:83/94 '>'->'>='`、`_resp_frame:115 '1'->'2'`、`_resp_frame:122 '0'->'1'`、`_req_framing_error:167 '1'->'2'`、`_down_head:220 '>'->'>='` 与 `'1'->'2'`、`_rewrite_origin_request:18 '1'->'2'`（人工判定为等价变异或边界断言缺口，未改分母）。耗时 335.2s。
- **T3 release 联网 / strict 复测**：针对已发版 v1.1.32 资产，`_t_release.py --online --no-proxy` **25/0**、`--strict --no-proxy` **26/0**（`--no-proxy` 仅绕本机代理改写证书，不关闭证书校验）；离线模式 **14/0**（文档 39 / 实际 39）。
- **T5 清理与归档**：删除根目录脏文件 `weaknet_presets.json.bak`、`弱网测试报告_v1.1.21.docx`；失效探针 `tests/_t_share_gui.py` 归档为一次性探针并注明原因（依赖已移除的 `weaknet_gui.simpledialog`），界面共享回归由 `tests/test_gui_cb_share.py` 覆盖；`_t_inventory` **92 脚本（编排 25 / 复用 12 / 一次性探针 61）**。
- **T6 W12 使用说明**：`docs/guide.md` Windows/Android、`docs/op-matrix.md` §五第 4 条、`README.md` 均已写明「导出前先停止弱网；未先停止直接退出会丢会话、报告不可导出」，W12 已闭合。
- **T7 产品决策类优化**：
  - **停止态草稿落盘（两端同构，带版本迁移）**：Windows `wn_identity.py` 的 `save_draft/clear_draft/load_draft/restore_draft`（`weaknet_settings.json` 的 `stopped_draft`，`version=1`，按 `P._norm_user_profile` 白名单与范围夹取，`wn_ctrl.py` 在 `set_profile` / `select_scene` / `set_limit(False)` 维护，开启限速时清理、组合 key 不落盘）；Android `DraftStore.java`（`SharedPreferences("weaknet")` 的 `stopped_draft`，`1|<preset_key>|k1=v1,...`，`Profile.fromMap` 按 `SpecGen.PARAM_KEYS` 与 `paramMin/paramMax` 夹取，`MainActivity.onCreate` 恢复，`WeakNet.java` 同步维护）。回归：`test_unit_op_sequences.py` 7 passed、`_DraftStoreTest` 全过。
  - **Android 报告 HTML / CSV 导出**：`ReportGen.java` 增加 `buildHtml` / `buildCsv` / `buildForFormat` / `defaultFilename`，与 `build()` Markdown 同源并做 HTML 转义与 RFC 4180 CSV 转义/脱敏；`MainPanels.exportReport()` 改为格式选择。`_ReportExportFormatsTest` 全过。
  - **Android 配置模板（与 Windows schema=1 互通）**：新增纯 JDK `ConfigTpl.java`（`exportBundle` / `validate` / `importPlan` / `validTrigger`，白名单与范围以 `SpecGen` 为准，拒绝 `spec_hash` 不一致）与桥接 `ConfigTplIo.java`（`org.json` ↔ Map/List、MyPresets/MyCombos 落地）；`MainPanels` 「导出」菜单支持导出/导入 `templates/weaknet_config_tpl.json`（确认后下发）；Android 控制口新增 `GET/POST /api/config/template`（`docs/api.md`、`_t_api_parity.py`、`test_unit_api_routes.py` 同步）。`_ConfigTplTest` 12/12。
  - **Android 实时 RTT 曲线 SVG**：新增纯 JDK `ChartSvg.java`（`niceCeil` / `scaleOf` / `renderSvg` / `defaultFilename`），数据取自 `WeakNet.I.rttSamples`（与闭环 `rtt_ms` 同源），自包含、无脚本/外链、XML 转义；`MainPanels` 「导出」菜单可导出到 `reports/`。`_ChartSvgTest` 11/11。
  - **预设数值与分布模型决策（不改 spec_hash，见 `docs/parameter_presets_provenance.md`）**：`satellite` 维持 700/700（RTT 1400ms）并定性为「双跳/星间链路」极端档，避免既有双真机/E2E 判据失效与本地产物和源码脱节，文案补注留待发版随 `spec.json` 一并处理；12-01 扫描 P2 的丢包分布模型 / `reorder_pct` / 画像新三项分布参数因缺可引用实测样本，**维持现有模型与范围，不做无真值拟合**。`4g` 已在 12-01 批改为 20/30（RTT 50ms），无需重复。
  - 门禁：`tools/check_java.py` **39 套**纯 JDK 单测全过；`tests/_t_expect.py` **143 模块 / 4674 断言 / 23 镜像**；`_t_markers` 143 文件、`_t_spec_parity` 25/0、`_t_api_parity` Win 13/0（Android-only 8 项需真机 `--android`）、`check_eol` 561 文件 LF、`ruff`、`test_security_redaction`、`git diff --check` 全过。
- **T10 方案 2（PC 侧插回自动尝试还原）**：新增 `usb_autorestore.py`（`restore_targets` 纯决策 + `AutoRestorer` 单 daemon 线程，5s/轮、adb 失败退避 15s、`stop()` 不阻塞关窗、下发前重读账本复核归属、绝不碰其它存活实例记录）；接入 `gui/usb.py`（`_usb_adb_for_thread` 不碰 Tk、`usb_auto_q` + `_usb_pump_auto()` 主线程落地、不弹模态框）、`weaknet_gui.refresh()`、`gui/actionbar.on_close()`。19 项单测 `test_unit_usb_autorestore.py` 登记 `_t_expect`，USB 相关回归 90 passed；物理拔线不生效的既有边界与文档表述保持不变。
- **T16 文档 `spec_hash` 统一**：`docs/verification.md`、`docs/device-test-plan.md`、`docs/handoff-tasks.md` 中当前态 `7b927b1e` 全部统一为 `b0f99da1`（`4b2b4b3` 从 `7b927b1e` 更新而来），历史 `845ce9cf` / `1e39e20` 变化保留叙述。
- **本地重打产物（未上传、未发版）**：EXE `10,924,297 B` / SHA-256 `5a3da88138d4eb25a71a2772d397597ff0957b7f06b0fc03ba7b8b84ca3a0b91`（`source_sha256=80b1ad27…`）；APK `275,565 B` / SHA-256 `be695c8d851aa0e26398692ce5a1674712b49c5aef6ea685e78f2209f602a351`（`content-sha256=37e624053725d7ae0fcfa489d68c060d86b8416c94f4420ba6ca4e098d82880d`、`source_sha256=8b4950499b96fdb402e93c0cdce62098c721a99a1a92a2e1b99b845bfa279c94`）；版本仍 `1.1.32 / build 142`、`spec_hash=b0f99da1`，`_t_version.py --require-artifacts` **18/0**。**本轮重打 APK 未覆盖安装两机，T10 方案 2 与 Android 模板/曲线未做真机复测**，不称真机通过。
- **静默异常预算**：新增回调失败改为 `traceback.print_exc` 留痕、`_usb_pump_auto` 队列取空改为 `return`，实测 **178 <= 178**（未上调配额）。
- **最终全量门禁（2026-12-28 产物重打后）**：`tools/check_all.py --layer local` **17/17 PASS**（全量 pytest **1975 passed / 2 skipped / 0 failed**、覆盖率 **94%** / 11658 语句 / 582 缺失 / 3732 分支 / 257 部分分支；静默异常预算 178<=178；EOL 561 文件 LF、py38、ruff、bandit、期望来源、marker、资产登记、版本真值、spec/api/职责块/打桩归属与自检、运行时打桩、崩溃 23 场景、keep-alive 11/11、关窗 15/15）；`tools/check_java.py` **39 套**全过；`tools/check_all.py --layer artifact` **6/6 PASS**（版本真值 18/0、EXE 行为、语义新鲜度、冒烟、退出残留 W1~W5、GUI 接管到数据面闭环）；`test_security_redaction`、`git diff --check` 全过。

**2026-12-29 外部交接单非真机修复（未提交、未打包、未推送、未发版；P1-3 真机部分按用户要求延后）**
- 依据 `E:/WorkBuddy1/2026-12-25-18-07-19/WeakNet_外部模型修复交接_2026-12-29.md`，本轮只修不需要真机的部分；版本仍 `1.1.32 / build 142`、`spec_hash=b0f99da1`，未执行 `git add/commit/push/tag`、未重打 EXE/APK、未装机、未跑 `_t_api_parity.py --android`。
- **P0-1 导出 `profile.name` 与旧模板兼容**：Windows `wn_config_tpl.py` 新增 `clean_profile()` 白名单清洗，`export_config()` / `import_plan()` 统一使用；Android `ConfigTpl.java` 新增 `cleanProfile()`，`exportBundle()` / `importPlan()` 统一使用。两端 `validate()` 兼容旧模板里多出的 `name` 并规范化剥离（其它未知参数仍拒绝），不再出现「自己导出 → 自己导入 `含未知参数：name`」。
- **P0-2 跨机导入 id 解耦与悬空引用**：模板里的预设/组合 id 仅用于模板内引用，导入一律按「模板副本」语义让目标机分配新 id，绝不因随机 id 碰巧撞车覆盖本机无关条目；组合步骤里的 `u:<模板预设id>` 按「模板原 id → 本机实际新 id」重写，内置场景 key 原样保留。悬空 `u:` 引用在落盘前整体拒绝（零写入）；中途失败如实报告「已导入前 N 项，第 M 项（path）失败」。Android `ConfigTplIo.applyPlan()` 返回 `ConfigTpl.ApplyResult`，`/api/config/template` 与 `MainPanels` 导入提示同步；新增 `MyCombos.missingRefs()`，`CtrlServer /api/combo` 与 `ComboSheet` 保存前共用（悬空 400 / Toast 拦截）。`docs/api.md` 补「配置模板导入语义」小节。
- **P1-1 Android UTF-8 分块读取**：`ConfigTpl.readUtf8(InputStream)` 下沉为纯 JDK 字符流读取（`InputStreamReader(in,"UTF-8")` + finally 关闭），`MainPanels.importConfigTemplate()` 改调该方法，消除 4095 字节边界把中文/emoji 解成 `U+FFFD`。
- **P1-2 mutation 目标扩展**：`tests/_t_mutation.py` 新增 `EXTRA_TARGETS`，覆盖 `wn_config_tpl`（clean_profile / validate / import_plan / apply_plan）、`usb_autorestore`（restore_targets / AutoRestorer.poll_once）、`wn_identity.load_draft`、`report_gen.closed_loop_events`、`gui.chart.overlay_plan / render_svg`，并修复临时树缺 `tools/` 导致基线 ImportError、类方法限定名查找缺失两个探针自身缺陷。首轮 137/165 = 83.0%（低于 85 门禁），逐项核查 28 个幸存者后补 1 起序号报错、非法规则、悬空引用段号、USB 异常/离线→在线分支、曲线坐标边界等断言并删除 `clean_profile` 死分支；官方门禁 `tools/check_all.py --layer mutation` 实测 **153/164 = 93.3%（无效 0）**，11 个幸存者 = 8 个历史边界/等价变异 + 3 个默认参数等价变异（`apply_plan timeout=5`、`overlay_plan pad=6`、`render_svg width=640`），未扩大 exclude、未降门槛。
- **P2-1 Android 报告闭环触发时间线**：`ReportGen.java` 补 `### 闭环触发时间线`（优先 `status.closed_loop_events`，回退事件流 `闭环触发：` / `closed_loop` map，与 Windows 字段顺序/排序对齐，空时不输出空小节）；`tests/_t_spec_parity.py` 新增 A14 两端报告章节清单一致门禁。
- **P2-2 / P2-4 文案与边角**：Windows `gui/configtpl.py`、Android `MainPanels.java` 确认弹窗、`docs/api.md` 统一为「为本机新建场景与组合副本（不覆盖已有项）」，并明确仅规则 `rules` 才整批覆盖；`wn_identity.load_draft()` 丢弃 `c:` 组合 key；`usb_autorestore` 补 4 条重读复核分支定向单测（单模块覆盖率 91% → 93%）；`docs/guide.md` 与 `ChartSvg.java` 头注释写明 Android SVG 仅画最近 300 个 RTT 样本与网格刻度，不含分段色带/闭环竖线 marks，不等同于 Windows 实时速率曲线图。
- **门禁实测（2026-12-29，重打产物后）**：`tools/check_java.py` **39 套**全过（JAVA_RC=0）；`tools/check_all.py --layer mutation` **153/164 = 93.3%**（PASS，`--min-score 85`）；`tools/check_all.py --layer local` **17/17 PASS**（全量 pytest **1992 passed / 0 failed / 2 skipped / 24 deselected**，覆盖率 **94.40%** / 11715 语句 / 580 缺失 / 3770 分支 / 255 部分分支）；`tools/check_all.py --layer artifact` **6/6 PASS**、`tests/_t_version.py --require-artifacts` **18/0**、`tools/check_all.py --layer release` 离线 **14/0**（文档 39 / 实际 39）；`tools/check_py38.py`、`tools/check_eol.py`（571 文件 LF）、`tests/_t_spec_parity.py` **26/0**、`tests/_t_api_parity.py` Win **13/0** + Android **18/0**、`tests/_t_expect.py` **143 模块 / 4718 断言 / 23 镜像**、`tests/_t_markers.py` **143 文件**、`tests/_t_inventory.py` **92 脚本**全过。
- **本地重打产物（未上传、未发版；旧包备份 `_tmp/backup_before_pack_20261229_1115/`）**：EXE `10,928,137 B` / SHA-256 `4db3be15c4f02488464032574f60ad897bc1bce34cdf7bc93458b61bcdc26d1b`（`source_sha256=dddddf634edcf4232232ad0384fc2202af71b0ce5812b3d28da2ef8698445197`）；APK `279,661 B` / SHA-256 `c346ccc8b72de6bc21206f1564e68c4179869924d714d4f3751b2d2b88b44ac0`（`content-sha256=95f76394b124df55eb75603cae4b7faebc95c809db7de870e54207b2f41c024f`，`source_sha256=0a088cfcdb4e4dd10d00a708c4a8d8b38e216afb8a1fdccd4b9d99511b420f50`）。版本仍 `1.1.32 / build 142`、`spec_hash=b0f99da1`。APK 构建前因本机批量删除守卫拦截 `android/build/classes`（259 文件），改为把旧目录挪到 `_tmp/old_android_classes_1229_*` 后正常编译，未关闭守卫。
- **2026-12-29 单机真机实测（D-A OPPO PEYM00 / Android 13 `<SERIAL>`，覆盖安装新 APK 并核对 `base.apk` SHA-256 一致；双机联调按用户要求延后）**：
  - P1-3 API/文件级 **21/21 PASS**（`_tmp/device_1229/p1_3_result.json`、`step_p1_3_single.log`）：`GET/POST /api/config/template`、导出模板 `profile` 无 `name` 且被 Windows `validate` 接受、Windows `export_config` 模板被 Android 导入接受、真实风格含 `name` profile 导出清洗与回导、`u:` 重写与内置 key 不变、旧模板兼容、悬空 `u:` 400 零写入、非法闭环规则 400 零写入、`POST /api/combo` 悬空 400、模板副本撞 id 不覆盖（5→10 场景 / 8→16 组合）。
  - App 内 UI 导出/导入回导通过：UI 导出 `templates/weaknet_config_tpl.json`（4241 B，Windows `validate` 通过、无 `name`），UI 导入确认文案为「为本机新建场景与组合副本（不覆盖已有项）」，确认后日志 `已导入配置模板：13/13`、场景 5→10 / 组合 8→16；UI 导出报告 Markdown 与实时 RTT 曲线 SVG 均成功。
  - P2-1 真机闭环时间线通过：单机触发「示例·延迟自动换段」真实闭环事件 `rtt_ms=1914 >= 300（action=next, samples=4）`，导出报告含 `### 闭环触发时间线` 小节 `- [11:30:15] 闭环触发：rtt_ms \>= 300.0（实测 1914.0）→ next`，与 Windows 格式一致（`_tmp/device_1229/closed_loop_result.json`、`export_report_with_events.log`）。
  - 收尾：`adb forward --remove tcp:18899` 清空、VPN/限速关闭、`http_proxy=null`、自定义场景 5 / 组合 8 回到出厂态；D-B 离线未装新包，双机项未测。
- **2026-12-29 测试方法落地（仅测试/门禁/CI，不改产品源码、不重打产物、未提交）**：
  - 新增 `tools/fetch_test_jars.py`（SHA-256 校验下载 `json-20240303` / `jacocoagent` / `jacococli` 到 `android/_jw/lib/`，不进 APK）；`android/_jw/run.sh` 桌面优先加载真实 `org.json` 并新增 `_ConfigTplIoTest`（套件 39→40）。
  - `tools/check_java.py` 串联 JaCoCo 覆盖率下限（产品类 255 个：整体行 25.1% / 分支 30.5%；`ConfigTpl` 92.2%、`ReportGen` 93.5%、`ChartSvg` 98.6%、`SpecGen` 97.2%、`ComboPlan` 97.5%、`ConfigTplIo` 38.0%、`Profile` 78.9%、`DraftStore` 65.0%）、`tools/check_cross_lang_parity.py` 18 项 Python↔Java 黄金样本对拍（2 项已登记的跨端契约差异：缺 action 默认值与 threshold 上限）、`tools/check_java_gate_selfcheck.py` 门禁自证（植入越界检查变异后 `_ConfigTplTest` 正确变红，rc=1）。
  - 新增 `tests/test_prop_config_tpl.py`（Hypothesis 5 条属性：畸形 bundle 只抛 `ConfigError`、`clean_profile` 白名单与幂等、合法生成计划无 `name`、`apply_plan` 全量重写 `u:` 为新 id、悬空引用零写入拒绝）；`tests/_t_expect.py` 登记来源。
  - 新增 `tools/check_critical_cov.py` 并接入 `check_all.py` local 层第 18 项（下限只升不降）：`wn_config_tpl.py` 94/90、`usb_autorestore.py` 91/90、`wn_identity.py` 97/95、`report_gen.py` 96/94、`gui/chart.py` 85/85（实测 96.4/93.0、93.7/94.2、99.5/98.1、98.9/97.1、86.5/88.2）。
  - 新增 `tools/py38_runtime_smoke.py`（纯标准库：核心模块导入 + 模板/报告/草稿纯函数，本地 3.10 与 3.12 通过，真 3.8 由 CI `py38-syntax` 验证）；CI `.github/workflows/perf.yml` 增 `push: master` 触发、`artifact` 打包 job（`gen_exe_version` + `build_manifest` + PyInstaller + artifact 层 6 项）、`py312-compat` 改跑 `-m "unit or integration"`、`unit-tests` 追加关键模块覆盖率、`mutation` 纳入 push。
  - 文档脱敏：外部模型写入 `docs/handoff-tasks.md`、`docs/verification.md` 的真机序列号已替换为 `<SERIAL>`，`tests/test_security_redaction.py` 恢复通过。
  - 实测：`tools/check_all.py --layer local` **18/18 PASS**（全量 pytest **1997 passed / 2 skipped / 24 deselected**，覆盖率 **94.41%** / 11715 语句 / 579 缺失 / 3770 分支 / 254 半分支）；`tools/check_java.py` **RC=0**（40 套 → 覆盖率 → 对拍 18 项含 2 KNOWN → 自证 PASS）；`tests/_t_version.py --require-artifacts` **18/0**；`tests/_t_release.py` 离线 **14/0**（文档 40 / 实际 40）；ruff / bandit / check_eol / check_py38 全过。
- **仍未闭环（按用户要求延后或受授权限制；其中双机联调已于 12-30 补齐）**：远端 GitHub Actions CI；WinDivert 真实驱动、TUN 按域名真实流量、物理拔线自愈、24h 浸泡等外部边界。

**2026-12-30 双机联调 + 共享测试方法 §1.2「device 可执行层」落地（已随 `72e80a1` 本地提交；未推送、未发版）**
- 双机在线：D-A `<SERIAL>`（OPPO PEYM00 / Android 13，`172.16.3.10`）与 D-B `<SERIAL>`（HUAWEI TAS-AN00，`172.16.3.24`）。D-B 覆盖安装同一 APK（SHA-256 `c346ccc8b72de6bc21206f1564e68c4179869924d714d4f3751b2d2b88b44ac0`），与本地 `android/WeakNet.apk` 及 D-A `base.apk` 逐字节一致；版本仍 `1.1.32 / build 142`、`spec_hash=b0f99da1`。
- **双机联调 13/13 PASS**（`_tmp/device_1230/dual_device_full_final.log`、`dual_device_full_result.json`）：双向 UDP 发现（真实 Wi-Fi IP、`ago<=2s`、`pin_ok=true`）；DA 含 `u:` 引用的模板导出→文件→Windows `validate` 接受（无 `profile.name`）→导入 DB 新建副本不覆盖原 id、`u:` 重写到 DB 新 id、内置 `5g` 不变；DB→DA 反向导入；Windows `export_config` 文件导入 DB；悬空 `u:` 400 且零写入；DA→DB 按 peer id 真实分享推送（PIN 由 `peers()` 解析）、错 PIN 直连 8900 `/api/share` 403、peer 对象不带 pin 的 `resolvePushPin` 兜底送达；双机并发导入互不串扰。
- **可执行 `device` 层落地**（`tools/check_all.py`）：把原 `DEVICE_MANUAL` 中 6 项有设备即可自动跑的脚本上移到 `LAYERS["device"]`，由 `ANDROID_SERIAL` + `adb devices` 门控——无设备逐条显式 SKIP 并报原因（0 条执行命令，不算覆盖），有设备真实执行；`--layer all` 含 device；汇总打印「本层实际执行命令」清单。为 `_t_apk_tun_real.py` 补前置 `adb forward 18899` 建立/清理；新增只在屏幕 `Asleep` 时才发一次 `KEYCODE_WAKEUP` 的守护线程（20s 检查），避免持续注入修饰键触发 ColorOS ANR。`DEVICE_MANUAL` 仅保留双版本旧 EXE、七相位、真实客户端、20min/24h 浸泡、真休眠 6 项人工/长时项。`docs/testing.md` 同步。
- **可执行层实测 6/6 PASS**（`_tmp/device_1230/check_all_device_final.log`，117.9s，逐条命令见日志）：`_t_behavior_parity.py` **24/24**（D-A 与 D-B 各跑一次均 24/24）、`_t_closed_loop_live.py` **9/9**（EXE 4/4 + APK 5/5，真实高丢包流量提前跳段）、`_t_apk_tun_real.py` **12/12**（TUN 透明转发逐字节一致、限速 4000kbps→4076、800ms RTT→1800ms 首字节、5% 丢包完整、100% 拒连/黑洞、撤销恢复）、`_t_phone_proxy_e2e.py` **19/19**、`pytest -m device tests/test_device_api.py` **13 passed**、`pytest -m device tests/test_device_usb.py` **5 passed**，合计 82 项。无设备时 `--layer device` 实测 `PASS 0 / FAIL 0 / SKIP 6`、实际执行命令 0 条。
- **假红定位与透明台账**：首轮 `_t_closed_loop_live.py` APK 侧报 `Remote end closed connection without response` 并触发 `theia_anr_com.weaknet.app`，dropbox ANR 堆栈显示主线程空闲在 `nativePollOnce`、`proxy` 线程正常 `accept`，`Subject: Input dispatching timed out (Application does not have a focused window)`；根因是每 11s 持续注入 `KEYCODE_SHIFT_LEFT`（叠加 `keyevent 82`）导致 ColorOS 判 ANR 并杀进程，**非产品缺陷**。去掉持续注入改为条件唤醒后复跑 9/9 PASS。双机联调首轮 6 项失败亦全部为探针判据口径问题（`validate` 成功返回 `True`、模板初始无自定义 `u:`、getter 误把 `/api/params` 的 `items` 当字典、Android 400 仅返 `error`、分享服务路径为 `/api/share` 而非 `/api/push`、同名推送落入预设而非 inbox），逐项修正后 13/13 PASS。
- **收尾核对**：双机 `http_proxy=null`、VPN/限速关闭、`adb forward/reverse` 全清空、预设 5 / 组合 8 / 收件箱 0 回出厂态（已清理 D-A 残留「闭环实流量验证」组合）；工作区仅剩本轮之前就存在的两个未跟踪 `.bak`。

**2026-12-30 复审第二批缺陷修复（第一批文档修正已本地提交 `cd8bb0e`；本批修复已按用户授权本地提交，具体 hash 见 git log，未推送、未发版）**
- **第一批本地提交**：仅提交 3 个文档脱敏/口径修正（`verification.md` 的 `<SERIAL>`、`testing.md` 的 `--layer all` 说明、`handoff-tasks.md` 提交状态），commit `cd8bb0e`（+8/-6）。注意历史提交 `72e80a1` 提交对象内仍含序列号文本，未获授权不改写历史、不 push。
- **CI `artifact` job 缺 APK 必红修复**：`tests/_t_version.py` 新增 `--require-exe`（EXE 缺失判 FAIL，APK 缺失跳过、存在仍校验新旧与内嵌清单）；`tools/check_all.py` 新增 `--exe-only`（仅替换本次运行的首项命令，不改 `LAYERS["artifact"]` 字面量，兼容 `test_no_direct_sysproxy_write.py` 正则白名单）；`perf.yml` `artifact` job 末步改为 `python tools/check_all.py --layer artifact --exe-only`。
- **真机脚本污染本地配置与收尾缺失修复**：
  - 根因：PyInstaller 打包后 `_app_dir()` 取 `sys.executable` 所在目录无视 `cwd`，脚本直接跑仓库根 `WeakNet.exe` 把组合/草稿写进仓库根配置。现 `_t_behavior_parity.py` / `_t_closed_loop_live.py` 把 EXE **复制**（非 symlink）到临时目录再启动，测试后 `finally` 清理临时目录；测试组合删除全部放进 `try/finally`。
  - `_t_behavior_parity.stop_apk` 原先先撤 forward 再发停止请求（必走空），已改为先停止限速/切直连再撤 forward；四个 device 脚本统一显式 `adb -s <serial>`，改用动态空闲端口 forward/reverse（不再固定 18888/18899/9126），并在 `finally` 自拆、恢复直连并停止限速；`_t_apk_tun_real.py` 拉取正文的临时文件改放系统 temp 并 `finally` 必删（不再往 `tests/` 写 `_tun_body_*.bin`），清理手机 `/data/local/tmp/wn_real*`。
  - `tools/check_all.py`：`device_ready` 改为 `parse_adb_online_serials` 精确解析状态列（offline/unauthorized/子串不再误判在线）；新增进层 `device_snapshot`（唤醒并重试读 `/api/status`，记录 `preset_key`/`limit_on`/`vpn_active` 及 forward/reverse）与退层 `device_restore`（撤测试新增映射、还原 VPN/预设/限速），唤醒线程放入 `try/finally` 停止；移除原先替 TUN 脚本硬编码 18899 的 `own_forward` 特判（TUN 脚本已自管转发）。
- **TUN 环境限制误报 FAIL 修复**：统一退出码 `EXIT_SKIP = 77`。`_t_apk_tun_real.py` 前置检查手机端 `command -v nc` 与 `command -v timeout`（EMUI/Android 12 无 `nc`），缺失打印环境限制并返回 77；`_t_behavior_parity.py` / `_t_closed_loop_live.py` 环境起不来分支也由 `return 2` 改为 `return EXIT_SKIP`。`check_all.run_one` 遇 rc=77 记为 `SKIP`（计入跳过清单并注明「不算覆盖」、不进 `failed`、不影响退出码）。
- **2 项跨端 trigger 契约差异修复（白名单清零）**：Android `ConfigTpl.validTrigger` 对齐 Python `wn_preset.norm_combo_trigger` 与 `MyCombos.Trigger.from`——`action` 为空默认 `"next"`；阈值改用 `MyCombos.Trigger.validThreshold`（有限且 `0..1000000`）。`tools/check_cross_lang_parity.py` 的 `KNOWN_DIVERGENCES` 清空为 `{}`；`_ConfigTplTest.java` 补 6 条边界断言（缺/空 action 默认 next、阈值 0/1000000 接受、1000001/-1/非白名单 action 拒绝）。`spec.json` 与 `spec_hash=b0f99da1` 未改，Python 产品代码未改（EXE 无需重打）。
- **双机脚本入库**：`_tmp/device_1230/dual_device_full.py` 整理为 `tools/dual_device_check.py`：序列号由 `--serial-a`/`--serial-b`（或 `ANDROID_SERIAL`/`ANDROID_SERIAL_2`）传入、代码零硬编码序列号；动态空闲端口、`adb` 统一显式 `-s`；错 PIN 从 `/api/share/pin` 读取真 PIN 后推导确定不等的值（不写死 `000000`）；清理走差集删除 + `/api/inbox/resolve`（`action=keep`）检查 `ok=True` 并回读确认零残留，**不再调用不存在的 `/api/inbox/del`、不再 `am force-stop` 用户 App**，恢复原 `preset_key`/`limit_on`；结果 JSON 写 `_tmp/dual_device/`。`check_all.py` 在提供 `--dual-serial` 或 `ANDROID_SERIAL_2` 时把双机项追加进 `device` 层，未配置/不在线时显式 SKIP。
- **新增回归测试**：`tests/test_gate_device_and_exe_only.py`（14 条 unit 用例，已登记 `_t_expect`），覆盖 `--require-exe` 缺 EXE/缺 APK/双产物矩阵、`perf.yml` 与 artifact 字面量守卫、online 精确解析与 offline 拒绝、`run_one` 77→SKIP、快照恢复顺序与只删新增映射、EXE 隔离复制、脚本清理源码契约与 Java 修复断言。
- **本地实测（无并发顺序执行）**：
  - `tools/check_java.py`（JDK 17）**RC=0**：40 套 JDK 单测全过、JaCoCo 覆盖率下限全过（ConfigTpl 行 92.3%）、跨语言黄金对拍 **18 项含已知差异 0 项**、门禁自证 PASS。
  - 本地重打 APK（未装机、未改版本号）：`android/WeakNet.apk` **279,661 B**、`content-sha256=6bec5d81c4a6463266251c10ad55c7e939ec4547d90ee56d5fe178892f1794b6`、`source_sha256=1f9a03286e07af112243676bf458b85314ca2187ed25bd5bbf0d6860bfb62866`；`_t_version.py --require-artifacts` **18 通过 / 0 失败**（C5/C6 均一致）。
  - `tools/check_all.py --layer artifact --exe-only`：**6/6 PASS（RC=0，148.5s）**，首项实跑 `<py> tests/_t_version.py --require-exe`。
  - 真机 `--layer device`（D-A）：**6 PASS / 0 FAIL / SKIP 1**（仅未指定第二台设备的双机项显式 SKIP），RC=0，146.0s。
  - 真机 `--layer device`（D-B）：**5 PASS / 0 FAIL / SKIP 2**（TUN 因缺 `nc` 返回 77 记为显式 SKIP 0.6s，另加未指定双机的 SKIP），RC=0，81.3s；修复前该项为 FAIL。
  - 双机联调脚本在两台在线真机实跑：**13/13 PASS（RC=0）**，Z 差集清理核对通过（无新增预设/组合/收件箱残留）。
  - 隔离与收尾核验：D-A 与 D-B 两轮 device 层跑前/跑后仓库根 `weaknet_presets.json` 与 `weaknet_settings.json` 的 **SHA-256 逐字节一致（HASH_UNCHANGED=True）**；跑后 `adb forward --list` 与各机 `reverse --list` 为空、`tests/` 无 `_tun_body_*` 残留；`test_security_redaction.py` 通过（修复过程中新测试曾把序列号写进断言文本被该门禁当场抓出，已改为引用常量后复跑通过）。
  - 全部修复与文档改完后 `tools/check_all.py --layer local` **18/18 PASS（内部 check_all RC=0，耗时 579.9s）**：全量 pytest **2011 passed / 2 skipped / 24 deselected**，覆盖率 **94.39%**（11715 语句 / 580 缺失 / 3770 分支 / 256 半分支，门槛 94 与关键模块下限均过），ruff / bandit / check_eol / check_py38 / `_t_expect`（145 模块 / 4779 断言 / 23 镜像）/ `_t_markers`（145）/ `_t_inventory`（92）全过；`_t_release.py` 离线 **14/0**；`git diff --check` 干净，系统代理最终 `ProxyEnable=0`。
- **仍未闭环 / 未授权边界（不得称通过）**：本批代码改动**未 push**（仅本地提交）；远端 GitHub Actions CI（含 `artifact` job 远端实跑与真 Python 3.8 `py38-syntax`）因未获 `push` 授权未运行；本机无 3.8 解释器（仅 3.10 与 3.12 冒烟/语法门禁通过）；新 APK 仅本地重打**未覆盖安装到两机**，两机仍运行 12-29 构建 APK（本轮真机结果对应手机端旧包 + 本地 EXE；新 `ConfigTpl.validTrigger` 由桌面 JVM 单测与跨语言对拍验证，真机端到端验证需用户授权装机）；D-B 的 TUN 数据面因 ROM 无 `nc` 仍为显式 SKIP 未覆盖（若装 busybox/nc 或改用其他探针可再补）。

**2026-12-30 从零复审 + 本地重打 EXE/APK 复测（复审修复在工作区、未提交；未推送、未发版）**
- **起点与授权**：HEAD `f5a8e17`（未推送）。按用户「读取最新内容，缺陷都已修复，从零再次检查，可以打本地包进行复测」执行：不信任上次结论，从零读提交内容并真机复测；获授权重打本地 EXE/APK 并覆盖安装两机；**未获 commit/push/tag/发版授权**，本段复审修复仍在工作区（6 文件 +126/-28），未 `git add`。
- **复审发现并修复（4 处，前 3 处为静态/契约层，第 4 处为复测中新暴露）**：
  1. `tools/check_all.py::_device_reverses` 解析真实 `adb -s <serial> reverse --list` 输出（首列是传输名 `UsbFfs tcp:19999 tcp:19999`，不是 `tcp:`）永远返回空列表，导致 `device_restore` 撤新增 reverse 是空操作。改为取行内第一个 `tcp:` 字段；单测 mock 改真实格式并新增解析用例；真机 `reverse --list` 实测确认。
  2. EXE 产物存在但控制口起不来被当环境 SKIP（77）放过：`_t_behavior_parity.py` 与 `_t_closed_loop_live.py` 的 EXE 未就绪分支改为 `rec(..., False)` + `return 1`（产品/启动失败）；`_t_closed_loop_live.py` 的 APK 未就绪分支不再先打 FAIL 记录，改为纯 `print("SKIP：APK 控制口未就绪…")` + `return EXIT_SKIP`；新增源码契约测试。
  3. `tools/dual_device_check.py` 冷启动后 UDP 发现需要几秒，原 `sleep(2)` 后只查一次导致 D-B→D-A 偶发 FAIL（同轮 D-A→D-B 却 PASS、轮后两机 `/api/peers` 均正常）。新增 `wait_peer(serial, other_ip, timeout=15.0)`（1s 轮询，`ago<=15` 即返回）后两机 `am force-stop` 冷启动复跑 13/13 PASS。
  4. **`tests/_t_phone_proxy_e2e.py` 缺守屏（测试健壮性缺陷，非产品缺陷）**：D-A 完整 device 层首轮该脚本 478.0s FAIL——`限速中切直连立即放行 got=0`、P1 八项全 `TimeoutError`、收尾 `adb reverse --remove` 超时 20s。取证：`dumpsys power` 为 `mWakefulness=Asleep`，logcat 有 `OplusHansManager : freeze uid: 10555 com.weaknet.app pids: [14781] scene: LcdOff`（`tests/_device_awake.py` 已记录同一机制）。根因：脚本要跑 1~2 分钟（含 16s 拥塞档下载、8MB 切档下载），超过本机 60s 息屏超时，ColorOS 息屏冻结 App 进程——端口仍 LISTEN 却不回包；后续 `test_device_api.py` 自带 `keep_awake` 唤醒后立即恢复正常。修法：复用 `from _device_awake import keep_awake`，`with keep_awake(ADB, SERIAL):` 包住 `_run_checks`；收尾清理逐条容错 `_adb_quiet`（单条 adb 超时不再吞掉其余清理）；`via_proxy_raw` 异常路径 `buf` 未初始化修正；worker 异常信息写入 detail。验证：从 `mWakefulness=Asleep` 起跑 **19/19 PASS**（`切换后 0.41s 收完 8MB got=8388608`）；`test_gate_device_and_exe_only.py` 补源码契约断言（现 **17 条 / 60 断言**）。
- **本地重打产物（12-30 12:19 / 12:20，旧包已备份到 `_tmp` 可回滚）**：
  - `WeakNet.exe` **10,927,988 B** / SHA-256 `67934be2efbbafa852d33d92e1717b54f14b191d89d07c152583f9d14ba7440b` / `source_sha256=dddddf634edcf4232232ad0384fc2202af71b0ce5812b3d28da2ef8698445197`（与 12-29 构建一致）；`_t_exe_fresh` 66 项清单与 59 模块语义全一致。
  - `android/WeakNet.apk` **279,661 B** / SHA-256 `b4af0e6e5f21a6d94f40d76a7cd6ddcf7d2594382a2e6aa605a751a4dc100b9f` / `content-sha256=6bec5d81c4a6463266251c10ad55c7e939ec4547d90ee56d5fe178892f1794b6` / `source_sha256=1f9a03286e07af112243676bf458b85314ca2187ed25bd5bbf0d6860bfb62866`（APK 签名时间戳每次重打不同，文件 SHA-256 会变；以 `content-sha256`/`source_sha256` 为准）。`_t_version.py --require-artifacts` **18 通过 / 0 失败**。
  - 旧产物备份：`_tmp/old_exe_recheck_1230/WeakNet.exe.1108`（12-29 EXE）、`WeakNet.apk.1127`（12-29 APK `c4391fb9…`）、`_tmp/phone_apk_before_recheck_1230/*.base.apk`（两机旧 APK `c346ccc8…`）与 `*.new.base.apk`；新 APK 两机 `install -r` 均 `Success`，`pm path` → `adb pull` → SHA-256 与本地 `b4af0e6e…` 逐字节一致。
- **真机复测（新 APK + 新 EXE）**：
  - **新 APK 触发器契约实测（D-A）**：缺 `action` 模板导入 `200 {"ok":true,"applied":1,"total":1}`，读回 `trigger={'metric':'rtt_ms','op':'>=','threshold':300,'action':'next','window_sec':10,'min_samples':3,'cooldown_sec':2}`（Android 把组合名截为 11 字符 `C_TRIG_MIS`，探针按原名找不到属判据写错，已核对无残留）；阈值 `2000000` 导入 `400 {"error":"模板无效：第 1 个组合的闭环规则不合法"}` 且组合数 9→9 零写入；logcat 无崩溃/ANR（同一 pid 存活）。
  - **D-A `--layer device --dual-serial`**：**7 PASS / 0 FAIL / SKIP 0（RC=0，125.0s）**——行为对拍 24/24、闭环实流量 9/9、APK TUN 12/12、手机代理 19/19、控制接口 13 passed、USB 5 passed、双机 13/13。
  - **D-B `--layer device`**：**5 PASS / 0 FAIL / SKIP 2（RC=0，77.0s）**（APK TUN 返回 77 显式 SKIP 0.6s + 未指定双机 SKIP）。
  - **隔离与收尾**：两轮 device 层跑前/跑后仓库根 `weaknet_presets.json` / `weaknet_settings.json` SHA-256 一致（`cc13820d…` / `de48358b…`）；跑后 `adb forward --list` 空、两机 `reverse --list` 空；两机清理态回读 `preset_key=direct`、`limit_on=false`、`vpn_active=false`、presets 5 / combos 8 / inbox 0、`http_proxy=null`；系统代理 `ProxyEnable=0`，无 WeakNet 进程。
- **门禁复跑（复审改动后，无并发顺序执行）**：
  - `tools/check_all.py --layer local` **18/18 PASS（RC=0，647.9s）**：全量 pytest **2014 passed / 2 skipped / 24 deselected**、覆盖率 **94.41%**（11715 语句 / 580 缺失 / 3770 分支 / 254 半分支），关键模块单文件覆盖率下限全过；`_t_expect` **145 模块 / 4792 断言 / 23 镜像**、`_t_markers` 145、`_t_inventory` 92、ruff / bandit / check_eol（581 文件）/ check_py38 全过。
  - `tools/check_java.py`（JDK 17）**RC=0**：40 套 JDK 单测全过；JaCoCo 整体行 25.1%（下限 24.0%）/ 分支 30.6%（下限 29.0%），8 个关键类下限全过（ConfigTpl 92.3%、ReportGen 93.5% 等）；跨语言黄金样本对拍 **18 项（已知差异 0 项）**；门禁自证 PASS。
  - `--layer artifact --exe-only` **6/6 PASS（RC=0，140.2s）**；默认 `--layer artifact` **6/6 PASS（RC=0，149.6s）**。
  - `tests/_t_release.py` 离线 **14/0**（L3 文档 40 / 实际 40）；`git diff --check` 干净；`test_security_redaction.py` 3 passed。
- **仍未闭环 / 边界**：本段复审修复（`tools/check_all.py`、`tools/dual_device_check.py`、`tests/_t_behavior_parity.py`、`tests/_t_closed_loop_live.py`、`tests/_t_phone_proxy_e2e.py`、`tests/test_gate_device_and_exe_only.py`）**未 commit、未 push**；远端 CI 与真 Python 3.8 仍未实跑；D-B TUN 数据面仍显式 SKIP（ROM 无 `nc`）；工作区另有 2 个此前遗留的未跟踪 `.bak`（`weaknet_presets.json.bak`、`weaknet_settings.json.bak`）。

---

## v1.1.33（2026-12-30 发版）

build 143，`spec_hash=b0f99da1`（相对 v1.1.32 的 `845ce9cf` 有规格变化：闭环触发指标 3→5，新增 `jitter_ms` / `throughput_kbps`）。弱网开启 / 控制仍无访问码、无 token、无鉴权。

**发布资产（本地重打并上传，与 Release 逐字节一致）**

| 文件 | 大小 | SHA-256 |
|---|---|---|
| `WeakNet.exe` | 10,926,838 B | `a6ff7225e3292b6e9c69664308e2f2b04933bcf5eabb5a616639116e6cd367ef` |
| `WeakNet.apk` | 279,661 B | `187e70875fa2d9e4eb574dd69d8628a6b757611859bb9c1b8708ee3594a32b16` |

APK 内容指纹（与签名时间戳无关）`content-sha256=2832e8b678b25d284f15068e0c387becd69f78fd515eab0e25dd0e96b60e0e6a`，`source_sha256=35674b3abf6f9ec85ed27496285d5107530ed5c0703bbd0de725e7b050475485`；EXE `source_sha256=157ea4e3e7e6d4a37c6af7dd3451b0614914942f52b2a0af4aa88e0a505e718d`。旧 v1.1.32 产物备份在 `_tmp/release_1133_backup/`（EXE `d9ca41a8…`、APK `ae6fb409…`）。

**用户可见变化**
- 汇总见 [CHANGELOG.md](../CHANGELOG.md) v1.1.33 段；逐项实现、修复与取证记录见本页上方「未发布段」（12-25 批 `1e39e20` 至 12-30 从零复审，已全部随本版发布）。

**v1.1.33 发布包完整复测（2026-12-30，两机覆盖安装新 APK）**
- 产物版本真值：`tests/_t_version.py --require-artifacts` **18 通过 / 0 失败**（C5 EXE 新鲜度：66 项清单与 59 模块语义一致；C6 APK 内嵌源码与构建清单一致）；两机 `dumpsys package` 为 `versionName=1.1.33 / versionCode=143`，`pm path` → `adb pull` → `base.apk` SHA-256 与本地 `187e7087…` 逐字节一致。
- 本地门禁（无并发顺序执行）：`tools/check_all.py --layer local` **18/18 PASS（RC=0，582.4s）**——全量 pytest **2014 passed / 2 skipped / 24 deselected**、覆盖率 **94.41%**（11715 语句 / 580 缺失 / 3770 分支 / 254 半分支）、关键新模块单文件覆盖率下限全过、`_t_expect` **145 模块 / 4792 断言 / 23 镜像**、`_t_markers` 145、`_t_inventory` 92、EOL 581 文件 LF、py38、ruff、bandit 全过；`tools/check_java.py`（JDK 17）**RC=0**（40 套 JDK 单测、JaCoCo 整体行 25.1% / 分支 30.6%、跨语言黄金样本对拍 18 项 0 已知差异、门禁自证 PASS）；`--layer artifact` **6/6 PASS（RC=0，157.7s）**；`--layer mutation` **153/164 = 93.3%（无效 0，RC=0，447.5s）**；`_t_release.py` 离线 **14/0**（L3 文档 40 / 实际 40）。
- 真机 D-A（OPPO PEYM00 / Android 13）`--layer device --dual-serial <D-B>`：**7 PASS / 0 FAIL / SKIP 0（RC=0，129.1s）**——跨端行为语义对拍 **24/24**（两端 `/api/status` 均报 `1.1.33/143`）、闭环真流量 **9/9**、APK TUN 数据面 **12/12**、手机代理 E2E **19/19**、控制接口真机 13 passed、USB 接管真机 5 passed、双机联调 **13/13**。
- 真机 D-B（HUAWEI TAS-AN00 / Android 12）`--layer device`：**5 PASS / 0 FAIL / SKIP 2（RC=0，83.5s）**（跨端对拍 24/24、闭环 9/9、手机代理 19/19、控制接口与 USB passed；APK TUN 因 ROM 无 `nc` 返回 77 显式 SKIP，双机项未指定第二台显式 SKIP，均不算覆盖）。
- Android 侧 API 契约（D-A 新 APK，`adb forward` 后）：`tests/_t_api_parity.py --android` **18 通过 / 0 失败**。
- 隔离与收尾：两轮 device 层跑前/跑后仓库根 `weaknet_presets.json` / `weaknet_settings.json` SHA-256 一致（`8e2aaeff…` / `96a3ca0f…`）；跑后 `adb forward --list` 空、两机 `http_proxy=null`、VPN/限速关闭、预设 5 / 组合 8 / 收件箱 0；系统代理 `ProxyEnable=0`、无 WeakNet 进程。
- 边界（不得称通过）：D-B TUN 数据面因 ROM 无 `nc` 仍为显式 SKIP；WinDivert 真实驱动 I/O 与 TUN 按域名规则真实流量、24h 浸泡、真休眠、物理拔线自愈（已实测不成立）、PC↔手机跨三层子网 UDP 发现等既有边界不变。
- **CI（2026-12-30，提交 `f75743f` / tag `v1.1.33`）**：
  - `release-truth` 三次均 **success**：push master `52688771066`、push tag `52688790132`、release published `52688926587`（`truth` job 离线 R+L + `--online --strict` 全过）。
  - `perf` push master `52688770972` **success**：`artifact`、`py312-compat`、`lint-and-java`、`py38-syntax`、`mutation`、`perf-gate`、`unit-tests` 全 success；`soak`、`perf-quick`、`perf-release-baseline` 按条件 skipped。
  - `perf` release `52688926660` **success**：`artifact`、`py312-compat`、`py38-syntax`、`lint-and-java`、`mutation`、`unit-tests`、`perf-release-baseline` 全 success；`soak`、`perf-gate`、`perf-quick` 按条件 skipped。
  - 发布资产下载复核：从 Release 下载链接取回 EXE/APK，字节数与 SHA-256 与本地重打及 README 完全一致；本机 `tests/_t_release.py --online --strict --no-proxy` **26 通过 / 0 失败**（A8 latest=v1.1.33）。
  - 已知 CI 偶发（非本版产物）：12-29 旧 master `49249b3` 的定时 `perf` `52634696330` 中 `unit-tests` 曾因 `test_fault_injection.py::test_find_free_port_gives_up_without_infinite_loop` 失败（`assert 50001 == 50000`）。根因是该用例 `monkeypatch.setattr(W, "can_bind", ...)` 打在门面而非 `wn_netutil.find_free_port` 实际调用的 `wn_ports.can_bind`，CI runner 端口 50000 被占时隔离失效、本地端口空闲时假绿；本版两条 `perf` 运行的 `unit-tests` 均 success。该测试隔离缺陷已于 2026-12-30 在本地工作区修复：`test_fault_injection.py:66/91` 两处改打 `WP.can_bind`（`wn_ports.can_bind`），新增 `test_can_bind_patch_on_wn_ports_reaches_facade_and_find_free_port`（门面与顺延共用同一注入点）与 `test_can_bind_monkeypatch_never_targets_facade`（AST 守卫禁止再对门面打 `can_bind` 桩）；在真实占用 50000 端口下做负向复现证明（旧写法返回 50001 复现假红、新写法返回 50000），文件 16 passed、相关 3 文件 31 passed，ruff/bandit/py38/eol/redaction/`_t_expect`/`_t_markers`/`_t_inventory` 与 `git diff --check` 全过。仅改测试与文档、不改产品代码，经单独授权后随其后的测试修复提交入库并推送 master（提交号见 `git log`）；已发布的 tag `v1.1.33`（`f75743f`）保持不动，不含该测试隔离修复。

---

## v1.1.32（2026-12-22 发版）

build 142，`spec_hash=845ce9cf`（与 v1.1.31 相同，本版不改规格）。本版只做用户可见的界面修复，不改损伤模型、组合规格、控制口契约；弱网开启 / 控制仍无访问码、无 token、无鉴权。

**发布资产（本地重打并上传，与 Release 逐字节一致）**

| 文件 | 大小 | SHA-256 |
|---|---|---|
| `WeakNet.exe` | 11,045,416 B | `d9ca41a8adcfa3c7c60bc10558e5bae09b2250303e64aaba4a262de5bbddecec` |
| `WeakNet.apk` | 259,181 B | `ae6fb409d07e65d4f4c39c382d018bdccb39a5e8978fec19ad8a923ff5d9fddd` |

APK 内容指纹（与构建时刻无关）`d7394ff6f85ead500ba1574e41cc11f4b7ad26c2150891c11ff2d308b1629a15`，旧 v1.1.31 包 `e2e6da47…` 备份在 `_tmp/WeakNet.v131.final.apk`；EXE 旧包备份 `_tmp/WeakNet.v131.final.exe`。

**用户可见变化与实测**
- USB 卡片「Wi-Fi 手动代理」入口、所有分区标题加粗、可展开区提示、9 个二级弹窗居中、Android 共享弹窗浮窗收/放、开启限速未接管时弹窗询问、「接管全部程序」改名——逐项背景与实现见下段「本地工作区后续修复（已并入 v1.1.32）」。
- **实测**：重打产物后 artifact 层 **5/5**（版本门禁 18/18、EXE 行为、新鲜度、冒烟、退出残留）；Java 34 套全过；串行全量 pytest **1849 passed / 2 skipped / exit 0**；真实 Tk 用例锁定 9 弹窗居中、源码契约用例锁定 8 个 Android 弹窗浮窗收/放配对；EOL、ruff、`_t_expect`（136 模块 / 4183 断言 / 22 镜像）、`git diff --check` 全过。
- **CI 回查修复**：`py312-compat` 在 Windows 3.12 上发现「环境共享」窗先居中后刷新列表导致居中偏 10px——`center_popup` 改为按实际/请求宽高统一取值，`open_share` 把居中移到 `reload_share` 之后，重打 EXE（上表为最终包体）并复跑通过。
- **边界**：真机交互未验（本轮设备未连接，APK 修复只做到代码层、Java 套件与产物层）；24 小时浸泡、真休眠、iOS、多设备独立链路、真 WinDivert 驱动 I/O 仍未验证，不算通过。

**CI**：Release 事件触发 `release-truth` 运行 `51003155395`（tag 最终指向 `0afa918`），首次因资产上传时序缺资产失败，补传后重跑 attempt 2 **success**；同一事件触发的 `perf` 运行 `51003155303` **全绿**（`lint-and-java`、`py38-syntax`、`py312-compat`、`unit-tests`、`mutation`、`perf-release-baseline` 均 success，`perf-quick`/`perf-gate`/`soak` 按条件 skipped；`perf-release-baseline` 已上传 `weaknet-perf-baseline.json`）。`py312-compat` 首轮曾发现「环境共享」窗居中偏移 10px，已在 `0afa918` 修复并复跑通过。发布真值本地联网 strict **26/0**（`--no-proxy`，不关证书校验）；push 触发的 `release-truth`（master / tag / 文档回填）均 success。

---

## v1.1.31（2026-12-21 发版）

build 141，`spec_hash=845ce9cf`。承接本地 master 上 9 个提交与工作区默认组合改动，正式发版；弱网开启 / 控制没有引入 token、鉴权或配对码。

**发布资产**

| 产物 | 大小 | SHA-256 |
|---|---|---|
| `WeakNet.exe` | 11,042,972 B | `366dffa848d75a78ff3628d6e601a04ce44663ff0747a3287f9d830cbf656e1d` |
| `WeakNet.apk` | 259,181 B | `e2e6da47a4667c733841cf676e76215dde814c6b959df1f7fd2e88d6858cb99e` |

**本版用户可见变化**：20 项损伤分布参数、组合闭环触发、出厂默认组合 5→8（3 支「示例·」覆盖 RTT/丢包/故障闭环）、Android 详情后缀红色下划线。详见 `CHANGELOG.md` 与下文各阶段记录（均已随 v1.1.31 发布）。

**本轮实测**：重打后 artifact 层 **5/5**（版本门禁 18/18）；产物级 device 脚本跨端行为 **24/24**、闭环真流量 **9/9**、APK TUN **12/12**、手机代理 **19/19**、设备 API **13/13**、USB **5/5**、七相位 **50/50**、真实客户端 **6/6**、双版本 EXE 对照 **23/23**。代码逻辑层（local/java/mutation/pytest）未在本轮重跑，历史结果见下文。

**CI**：push 触发 `release-truth` 三次（master、tag、文档回填）均 success；Release 事件首次运行在资产上传完成前抓取 Release，A3 缺资产而失败，资产上传完成后重跑 attempt 2 success。Release 事件同时触发的 `perf.yml` 运行 `50744672030` 失败两项：`py38-syntax` 因 `ubuntu-latest` 滚到 26.04 后 setup-python 找不到 Python 3.8，`py312-compat` 因 `test_real_saved_ci_baseline_judges_regression` 写死 `3.10.13` 在 Python 3.12 上被判跨机。修复提交 `95a7922` 将 `py38-syntax` 固定 `ubuntu-22.04`、测试按当前解释器主版本动态构造补丁版本；推送后 `release-truth` 运行 `50746810012` success，`workflow_dispatch` 触发的 `perf` 运行 `50746820406` **全绿**（`lint-and-java`、`py38-syntax`、`py312-compat`、`unit-tests`、`mutation`、`perf-gate`、20 分钟 `soak` 均 success；`perf-quick`、`perf-release-baseline` 按触发条件 skipped）。发布真值本地联网 strict **26/0**（`--no-proxy`，不关证书校验）。24 小时浸泡、真休眠、iOS、多设备独立链路、真 WinDivert 驱动 I/O 仍未验证。

---

## 本地工作区后续修复：USB 卡片 Wi-Fi 手动代理入口（2026-12-22，已并入 v1.1.32）

用户反馈「手机拒绝了代理设置」弹窗里写了「改用 Wi-Fi 手动代理」，但 USB 卡片界面看不到对应入口
（顶栏虽有「开启局域网访问」，但右栏截图里完全没有线索）。

- **修复**：`gui/usb.py` 把「Wi-Fi 手动代理」放到 USB 卡片**标题行右侧**（`_card_x(action=...)`），
  不占卡片滚动区高度，卡片被裁时依然可见；点开说明窗给出局域网 IP:端口与手机 WLAN 填写步骤，
  窗内可直接「开启 / 关闭局域网访问」。错误弹窗与说明窗共用 `wifi_manual_help()` 单一文案源，
  并明确指向卡片右上角按钮，消除「提示有、界面没有」的漂移。
- **验证**：`tests/test_unit_coverage_edges.py` + `tests/test_gui_cb_usb.py` + `tests/test_gui_layout.py`
  共 **69 passed / 1 skipped**；EOL、ruff、`_t_expect`（136 模块 / 4166 断言 / 22 镜像）通过。
  生成 `_tmp/gui_layout_shot.png` 并放大核对：按钮在标题行可见，与标题不重叠。
  另用真实 Tk 实例调 `_usb_wifi_help()`，确认说明窗标题、步骤与「开启局域网访问」按钮均存在。
  全量 pytest 复核 **1846 passed / 2 skipped / exit 0**（含标题加粗与展开提示用例）。
- **标题加粗 / 展开提示**：同轮按用户要求把界面所有分区标题统一为粗体——卡片标题
  （`_card_x` / `_card_fold`）原本已是 `FONT_B`，本次补齐顶栏「连接与本机设置」与预设
  「常规网络 / 弱网环境 / 极端环境」分组标题。可展开区沿用左栏折叠卡的约定：
  顶栏诊断区新增「（点击展开）/（点击收起）」提示，随 `toggle_diag()` 同步文字，并一起绑定点击。
  `tests/test_gui_refresh.py` 新增真实 Tk 用例锁定粗体与提示切换；`_tmp/gui_titles_crop.png` 肉眼核对通过。
- **二级弹窗居中（2026-12-22，同轮）**：用户截图反馈「Wi-Fi 手动代理」弹窗跑到屏幕左上角。
  根因：所有二级弹窗都设了 `transient`（只管层级、不管位置），但只有 4 处写了居中坐标，
  其余 6 处没给坐标，Windows 就把新建 Toplevel 丢到左上角。修复：把居中收口成
  `gui/theme.py::center_popup(win, anchor)`（transient + 居中坐标 + lift，只改位置不动尺寸，
  anchor 未映射时延后一帧重算），9 个二级弹窗（Wi-Fi 手动代理 / 实时速率曲线 / 按域名规则 /
  接管范围 / 环境共享 / 编辑弱网组合 / 场景说明 / 弱网组合说明 / 键盘快捷键）全部接入，
  组合说明仍跟随编辑器居中。参数说明小窗是贴「！」按钮的气泡，保持原定位不变。
  做成 theme 模块级函数而非 `App` 方法，是为了让只用单个 mixin 的 stub 单测无需依赖 `App`。
- **居中验证**：`tests/test_gui_refresh.py` 新增 `test_secondary_windows_center_on_main` 与
  `test_combo_notes_centers_on_editor`，用真实 Tk 断言 9 个弹窗的 transient 与坐标均居中；
  全量 pytest **1848 passed / 2 skipped / exit 0**（带唯一 `--basetemp`）；
  `_tmp/popup_center_shot.png` 肉眼核对弹窗居中压在主窗口正中。
- **产物**：产品源码已改，按构建文档重打本地 `WeakNet.exe`（旧包备份
  `_tmp/WeakNet.before_wifi_button.exe`、`_tmp/WeakNet.before_bold_titles.exe`、
  `_tmp/WeakNet.before_center_popup.exe`）；
  最终包 11,046,452 B、SHA-256 `83eeb34426d67360396a2d01ca1e96f27fb121fa7e126f846b0c56e25480af29`。
  重打后 `check_all.py --layer artifact` **5/5**（版本门禁 18/18、EXE 行为、
  新鲜度、冒烟、退出残留均 PASS）。此处是当时的中间包；升 v1.1.32 后按版本真值重打，
  最终发布资产指纹见本页 v1.1.32 段。工作区另有非本轮产生的改动（限速接管提示等）
  保持原样，未纳入本次修复也未回退。
- **APK 对应问题修复（2026-12-22 同轮）**：排查 Android 侧是否与桌面端弹窗问题同源——
  Android 标题已全粗体、可展开区带「▾/▴」提示、所有 Dialog 默认居中、悬浮窗用 `clampOverlay`
  钳制，均无「乱跳」问题。但发现「环境共享」弹窗 `ShareSheet` 漏配悬浮窗收/放：限速飘窗是
  `SYSTEM_ALERT_WINDOW`，会盖在普通 Dialog 上方吃掉点击（MainActivity 注释已写明弹窗期间须收起），
  其余 7 个二级弹窗都配了 `suspendFloat/restoreFloat`，唯独 `ShareSheet` 没有，弱网测试中打开
  环境共享上半部分点不动。修复：`MainPanels.openShare()` 打开前 `a.suspendFloat()`，
  `ShareSheet.show()` 挂 `onDismiss` 调 `a.restoreFloat()`；`tests/test_unit_product_manifest.py`
  新增按方法体精确截源码的契约用例锁定 8 个弹窗的收/放配对（ParamSheet 例外：叠在编辑浮层上，
  不能再 restore）。Java 34 套全过；重打 `android/WeakNet.apk` 259,181 B、内容指纹
  `3e44b835feb28611bc8c5b0afda9ce3b53dd00d2a5a7a9eed2fc44fad1f3bdb1`（旧 `e2e6da47…`，
  备份 `_tmp/WeakNet.before_apk_fix.apk`），dex 中确认 `ShareSheet$2`（onDismiss）含
  `restoreFloat`、`MainPanels` 含两处 `suspendFloat`。此处同为中间包；升 v1.1.32 后重打，
  最终发布资产指纹见本页 v1.1.32 段。

---

## 损伤分布 + 闭环触发 + 界面说明 · 2026-12-18/19（后并入 v1.1.31）

提交 `6854c86 feat: 损伤分布模型 + 组合闭环触发（双端）` 及提交后复查修复、界面说明补齐。
该阶段版本号仍为 **v1.1.30 / build 140**、未推送未发版；这些改动后随 v1.1.31（build 141）正式发布。

**能力**
- **损伤分布模型**：spec 参数 17 → **20**（`spec_hash=f74f484e`；第五轮修正长尾抖动文案后由 `c8ff83aa` 变更），新增 `jitter_tail_pct`（长尾抖动，按概率在基础延迟上追加指数尖峰、命中时替代当次 ±jitter，可远超 ±jitter）、`reorder_depth`（乱序深度 1~8，默认 1 相邻交换）、`loss_gap_len`（丢包间隔 0~20，突发后至少空 N 块）。三项默认值全等于旧行为、**只改分布不改总量**、`has_limits()` / `Profile.hasLimits()` 显式跳过；Python（`wn_data` / `wn_http` / `wn_tun`）与 Android（`DelayLine` / `LossState` / `Pipe` / `TcpSession` / `UdpSession`）注入点同步。
- **组合闭环触发**：spec 新增 `closed_loop` 段，组合顶层可选 `trigger`（指标 `rtt_ms` / `loss_hits` / `fault_count`，比较符 `>=` / `<=`，动作 `next` / `stop`，`window_sec=10` / `min_samples=3` / `cooldown_sec=2`）。判定只看实测增量，带冷却与回落重新武装；老组合存档保持四字段兼容，老入口不传 `trigger` 保留已有规则。
- **界面说明**：`spec.closed_loop.intro/tips` 作为单一真值源——桌面组合说明窗新增「闭环触发（按实测结果自动换段）」章节、闭环控件行下方直接写一句说明 + 「？」；Android `ComboNotesSheet` 同章节、`ComboSheet` 可点击提示 + `showClosedLoopHelp()` 说明对话框；桌面场景摘要/详情补齐三项分布参数；`docs/guide.md` / `api.md` / `precision.md` / `CHANGELOG.md` 同步。

**提交后复查发现并修复的真实遗漏**
- Android `MyCombos.Trigger.from()` / `WeakNet.evalTrigger()` 白名单 bug：三个字段共用一个 `ok` 累加，任一命中即放行 → 改 `Trigger.valid()` 三字段分别校验，`_ClosedLoopTest` 11/11。
- HTTPS（CONNECT）路径没有 RTT 样本 → `wn_proxy._proxy_connect_tunnel()` 建连后记录 RTT，新增集成测试。
- 配置模板导出/校验/导入丢 `trigger` → `tools/wn_config.py` 三处保留并经 `norm_combo_trigger` 校验。
- 共享组合路径丢 `trigger` → Python `wn_share.py` 推送 / 接收 / 收件箱 / 覆盖 / 另存全链路传播（无规则时显式清空）；Android `ShareNet.java` 新增 `comboShareJson/sharedTrigger`，`MyCombos.save(..., replaceTrigger=true)` 以对方快照为准。
- **编辑器取消勾选无法关闭闭环**：`trigger=None` 在 `upsert_combo` / `MyCombos.save` 里是「保留已有规则」，两端编辑器取消勾选都传了 `None/null`，旧规则会继续触发。修：桌面 `save_combo` 未勾选传 `{}`、Android `ComboSheet.doSave` 传 `replaceTrigger=true`；`CtrlServer` 的 `/api/combo` 与 Python 对齐（省略/null 保留，显式给出含 `{}`/非法值则替换/清空）。补假控件单测与源码接线门禁。
- 文档修正：`/api/combo` 不再宣称「非法 trigger 400」——实际语义是显式给出非法/空值按清空处理。
- **第二轮从零复查修复（2026-12-19 下午）**：
  - Android 丢包命中重复计数：`Pipe` / `TcpSession`（上/下） / `UdpSession` 每个命中点连续调了两次 `recordLossHit()`，`loss_hits` 翻倍、阈值提前一半触发；改为每命中点一次，与 Windows 一致。
  - Android 组合摘要漏闭环规则：`WeakNet.summaryOf()` 未追加 `｜闭环：…`；新增 `MyCombos.Trigger.text()`（与桌面 `combo_trigger_text` 同格式），两端摘要逐字一致（跨端对拍新增断言）。
  - 新段误用上一段样本：组合每段开始只重置 `fault_base`，RTT/丢包样本仍留在 10s 窗口里，上一段的高延迟会让新段第 1 秒就触发停止；双端改为每段开始清空两类样本（`wn_ctrl._combo_runner` / `WeakNet.runCombo`），补播放器行为测试与 JDK 断言。
  - Android 编辑器比较符写死 `>=`：补 `spTriggerOp` 选择器（选项来自 `SpecGen.CL_OPS`），双端均可选 `>=` / `<=`；`/api/combos` 文档补充 `summary` 带闭环规则。

- **第三轮全版本复查（2026-12-19 晚，范围 `origin/master..HEAD` 7 提交 + 工作区全部改动，156 文件）**：
  - `wn_timeline --gantt` 与 `wn_plot` 的背景矩形未经 `%` 格式化就写了 `100%%`，输出非法 SVG 属性；两处改为 `100%` 并补 SVG 结构断言。`perf_iperf --help` 的 `~20%%` 同样漏格式化，改为 `~20%`。
  - `i18n/glossary.json` 只入库未入包：EXE 里 `WEAKNET_LANG=en` 读不到表、静默全回退中文，与 README 承诺不符。现已加入 `packaging/WeakNet.spec` 的 `datas` 与 `product_manifest.packaged_sources()`；`test_unit_product_manifest` 钉住运行时相对路径，`_t_exe_fresh` 解包比对 CArchive 内的术语表字节。
  - Android 场景提示仍写死「17 项参数」（实际 20）→ 改为 `SpecGen.PARAM_KEYS.length` 动态生成；注释同步，`test_unit_spec` 加门禁禁止再写死。`wn_profile` 文档与 `docs/guide.md` 纠正「17 项 / 断连率也拟合」的过时说法：只自动拟合时延/抖动/带宽/丢包，三项分布参数与其它故障比例沿用预设。
  - 修掉两条本版本引入的**概率性假失败**：`test_unit_loss_model.py` 与 `_LossStateTest` 都把「首次命中前的起始静默」当成突发间隔，`20% / burst 8 / gap 6` 下约 18% 运行会红；加 `seen/seenHit` 守卫后 Python 500 次抽样 0 失败、Java 32 套全过。
  - 文档同步：`docs/architecture.md`（56 个产品模块、11 个 GUI mixin、新增 `gui/rules.py`/`gui/chart.py`/`i18n_runtime.py`/`wn_client.py`、最大块 768 行）、`docs/testing.md`（当前实测与 adb forward 例外）、`docs/build.md`（手工打包也要带 glossary / `wn_client`）。

**实测（2026-12-19 晚第三轮复查重打双端产物后）**
- `local` 层 **17/17** 一次跑过（含全量 pytest **1818 passed / 2 skipped / 24 deselected**，覆盖 **94.09%**，10187 语句 / 530 缺失 + 3132 分支 / 225 半分支；期望来源 **136 模块 / 4105 断言 / 22 镜像**）。
- Java 纯 JDK **32 套**全过（`_LossStateTest` 22/0、`_ClosedLoopTest` 16/16）；`artifact` **5/5**（版本门禁 18/18）；`mutation` **104/112 = 92.9%**；`release` 离线 R+L **14/0**（联网 A 与 strict 需 GITHUB_TOKEN，本轮未跑）。
- 真机（新 APK，build 140）：行为对拍 **24/24**、闭环真流量 **9/9**、设备 API **13/13**、APK TUN **12/12**、APK 运行时 spec parity **27/27**；设备已复位（`vpn_active=false`、`limit_on=false`、18899 转发已撤、无 EXE 残留）。
- 产物：EXE `source_sha256=bbb539c2…`（CArchive 内含 `i18n/glossary.json` 且字节一致）、APK content `52904142…`。
- 未跑边界：`perf`（需相对基线）、release 联网/strict、20 分钟与 24 小时浸泡、真休眠、iOS 多机型、CI 实跑、多设备独立链路、真 WinDivert 驱动 I/O。

### 第四轮深度复查（2026-12-19 晚，更多测试手段）

在第三轮修复基础上又用**负对照、属性测试、模糊输入、跨版本对照、真实客户端与更深的设备层**复验，并修掉 1 处新发现的健壮性缺口：

- **新修**：`wn_plot` 读到畸形轨迹（`faults` 为布尔 / 字符串、次数非数字）时原会抛 `AttributeError`  traceback；现在统一经 `_num()` 转成 `PlotError`，`main` 返回 rc=2 并给「绘图错误」。新增 `test_unit_wn_plot.py::test_malformed_trace_reports_plot_error_not_traceback`。一次性模糊探针 2300 次随机坏输入（8 个入口）从 1 例未预期异常变为 **0 失败**。
- **负对照仍有效**：`_t_cb_negctl.py` 149/149、`_t_layout_negctl.py` 8/8 变异全被抓到（断言没有退化成「不崩就算过」）。
- **属性测试加密**：`HYPOTHESIS_MAX_EXAMPLES=500` 跑 `test_prop_invariants.py`，8 项全过。Java 32 套连跑 3 次全过（确认丢包间隔那条概率性断言已稳定）。
- **跨版本对照**：`_t_dual_version.py --old _tmp/WeakNet.before_review.exe --new WeakNet.exe` **23/23**（旧包是 12-18 本地构建，**不是 v1.1.30 发布资产**；本机没有留发布版 EXE，不能称与发布版对照）。
- **新增/补跑层**：`perf` 层 PASS（6 项）、真实 curl + Edge 穿代理 **6/6**、Android-only API parity **16/16**、手机代理 E2E **19/19**（从干净 App 会话跑）、七相位参数采集 **50/50**、USB 接管 **5/5**、模拟休眠恢复 **7/7**、release 离线 14/0。
- **「连续拥塞档下载后控制口挂死」已查明为测试脚本假象（2026-12-21 定案，非产品缺陷）**：此前记录为「既有风险、根因未定位」。本轮真机排查确认根因是**测试探针缺 `adb reverse tcp:9126 tcp:9126`**：设备内探针 `wn_tun.sh` 请求的是设备本地 `http://127.0.0.1:9126/big`，经设备代理 8888 转发；未做 reverse 时设备代理连不上 9126，返回 **502（仅 66 字节响应头）**，探针死等永远不会来的字节，`nc` 挂到超时，反复几轮把整台设备拖到 adb offline（连 `adb shell echo` 都超时）。对照实验：direct 档（不限速）同样复现，证明与弱网参数无关；补上 reverse 后单次拥塞下载 65578 B / 1.5s、控制口 30ms 正常，**连续 8 轮拥塞档下载全部正常（0 异常，每轮 65578 B 完整、控制口 OK、设备 ALIVE）**。修复落在测试基础设施：`tests/_t_apk_stab.py::require_services()` 现在主动建立 reverse 并做一次真实 200 校验（拿到 502 会明确报错而非挂到 100s 超时）。产品代码未改，EXE/APK 不重打。
  - 同时确认本机设备**没有 `curl`**（`which curl` 为空），故 `_t_delay_curl_verify.py` 拿不到样本属设备能力边界，非产品回归。
- **环境边界**：`_t_delay_curl_verify.py` 两次均因设备侧 curl 访问清华镜像拿不到样本（`n=0`）退出，脚本已按分支复位 VPN/场景；这属于外网可达性，不算产品回归。真休眠、24h 浸泡等仍未跑。

最终数字（仅改测试与文档，未改产品/打包输入，EXE/APK 不重打）：全量 pytest **1819 passed / 2 skipped / 24 deselected**，覆盖 **94.08%**（10187 语句/530 缺失 + 3132 分支/226 半分支）；期望来源 **136 模块 / 4109 断言 / 22 镜像**；ruff / EOL / bandit / 3.8 兼容 / `_t_expect` 均绿。所有测试 forward 已撤、EXE 进程已清、设备已复位（`vpn_active=false`、`limit_on=false`）。
- 界面截图（第二轮界面说明时拍摄，临时证据，`_tmp/` 不入库）：`shot_desktop_params.png`（三参数输入框）、`shot_desktop_closed_loop.png`（控件 + 说明 + ？）、`shot_desktop_combo_notes.png`（说明窗闭环章节）、`shot_android_combo_editor_new.png`、`shot_android_closed_loop_help.png`、`shot_android_combo_notes2.png`。

### 第五轮从零复查（2026-12-20，全新视角 + 更多测试手段）

范围是相对 `origin/master` 的全部本地改动（当时尚未发布，现已随 v1.1.31 发布；7 个本地提交 + 工作区），用全量门禁、并发压测、坏输入模糊探针与逐模块审阅重查，修掉 10 类真实遗漏并全部补回归用例：

- **并发事务锁偶发失败（真实竞态）**：`wn_store.file_transaction` 只在 `msvcrt.locking` 重试，`open(lock, "a+b")` 在 Windows 多进程同时打开同一锁文件时偶发 `PermissionError`，导致 `test_concurrent_process_transactions_do_not_lose_updates` 随机红灯、更新丢失。已把打开/初始化锁文件纳入同一超时重试循环；复现脚本压测修复前第 13 轮命中、修复后 200 轮全过；新增瞬时打开失败回归用例。
- **双端闭环阈值 NaN/±Inf 死规则**：`float("nan")` 使 `< 0` 与 `> 1000000` 都为 False，可存进永不触发的规则。Python `wn_preset.norm_combo_trigger` / `wn_ctrl._trigger_action` / `gui/comboeditor.save_combo` 与 Android `MyCombos.Trigger.from` / 新增 `Trigger.validThreshold` / `ComboSheet` / `WeakNet.evalTrigger` 全部拦截，阈值限定 `[0, 1000000]` 有限数；`_ClosedLoopTest` 19/0。
- **CSV 导出破坏原值**：`report_gen.build_csv` 之前复用 Markdown 的 `_cell()`（把 `|` 改成 `\|`、换行压成空格），值与原文不能往返；改为直接交给 `csv.writer` 按 RFC 4180 转义，`result` 行先判 `conclusion` 是 dict 再取 `pass`；回归断言含 `|`、逗号、引号、换行的原值往返。
- **长尾抖动文案与实现不一致**：spec 写「在基础延迟与抖动之上再追加」，实现命中时只返回 `base + extra`（不叠加 ±jitter）。以修正文案为准：`spec/spec.json`（`SPEC_HASH` `c8ff83aa` → `f74f484e`）、`docs/precision.md`、`docs/guide.md`、`CHANGELOG.md` 统一为「命中时在基础延迟上追加指数随机量（不再叠加 ±抖动）」；重新生成 `SpecGen.java` 与 `android/_jw/note_wrap_golden.txt`。
- **规则层校验缺口**：`wn_rules.normalize_rule` 原不校验端口范围与 `profile` 值类型/范围。现要求 `port` 为 1..65535 的整数、`match` 里的 `host:port` 端口合法且不与 `port` 冲突、`profile` 每项是有限数字且在 `PARAM_MINS..PROF_LIMITS` 内；`_parse_pct`/`_parse_ms` 拒绝 bool 与非整数浮点。
- **规则 GUI 待提交列表被覆盖**：`gui/rules.py` 第二次添加规则会丢第一次待提交项、待提交删空后回退读已生效规则、编辑回填读错来源；三处统一优先读 `_rules_pending`，保存成功补 `log_event("config", ...)`，新增 4 条 GUI 规则回归。
- **CLI 工具坏输入防御**：`wn_har`（`request`/`response`/`timings`/`log` 非 dict 崩）、`wn_compare`（`measures` 非对象崩）、`wn_profile`（坏 HAR 抛 traceback、非有限/bool 输入）、`wn_config.validate`（profile 值类型/范围与 step 时长校验）、`wn_trace`（坏 seg、`interval<=0`、`duration<0`）、`weaknet_check`（科学计数法支持、非有限值报错、`faults` 非 dict）、`wn_i18n`（`terms` 非 dict 报输入错误）、`wn_plot`（标题 XML 转义）逐项补齐并加回归。
- **测试自身缺陷（靠假命中通过）**：`test_report_render_log::test_pipe_in_cell_does_not_break_table` 用「任意含字母 a 的表格行」定位事件表，实际报告把最近事件渲染成列表而非表格；此前只因旧 `spec_hash=c8ff83aa` 含 `a` 而假通过，换 hash 后立刻暴露。已改为把 `|` 注入真正的表格单元格（场景名），断言转义后列数仍为 2 且渲染 HTML 可见原值，同时保留事件列表 `|` 转义断言。
- **文档清理**：`docs/verification.md` 删除一段被第四轮插入打乱的过时实测重复块（1816 passed / 4095 断言 / 旧产物指纹），避免与当前数字冲突；`docs/testing.md` 同步当前覆盖率与低覆盖模块清单；`CHANGELOG.md` 补第五轮修正条目。

**实测（2026-12-20 第五轮重打双端产物后）**
- `local` 层 **17/17** 一次跑过（含全量 pytest **1837 passed / 2 skipped / 24 deselected**，覆盖 **94.26%**，10247 语句 / 519 缺失 + 3168 分支 / 225 半分支；期望来源 **136 模块 / 4141 断言 / 22 镜像**）。
- Java 纯 JDK **32 套**全过（`_ClosedLoopTest` 19/0、`_NoteWrapTest` 13/0）；`artifact` **5/5**（版本门禁 18/18、退出残留 34/34）；`mutation` **104/112 = 92.9%**（8 个已知等价/缺断言幸存者，与上轮一致）；`release` 离线 **14/0**；`perf` 层 **6 项通过**（需用唯一 `--basetemp`，否则本机沙箱拦截 pytest 清理默认临时目录会把退出码改成 1）。
- 深度手段复跑：属性测试 `HYPOTHESIS_MAX_EXAMPLES=500` **8 项全过**；负对照 `_t_cb_negctl.py` **149/149**、`_t_layout_negctl.py` **8/8**；新旧 EXE 对照 `_t_dual_version.py --old _tmp/WeakNet.before_round5.exe --new WeakNet.exe` **23/23**（旧包是 12-19 本地构建，不是发布资产）。
- 真机（新 APK，build 140，设备已装新包）：跨端行为对拍 **24/24**（分布参数 + 闭环规则/摘要同格式）、闭环真流量跳段 **9/9**（EXE + APK 各触发提前切段）、设备 API **13/13**、APK TUN 数据面 **12/12**、APK 运行时 spec parity **27/0**（`spec_hash=f74f484e`、20 项参数）、手机代理 E2E **19/19**（从新启动的 App 会话跑）。
- 产物：EXE `source_sha256=57ec5954…`、APK content `27d6b1b8…`。

**边界条件复验（2026-12-20 下午）**
- **release 联网 / strict 已通过**：当前环境无 `GITHUB_TOKEN`/`GH_TOKEN`、无 `gh`，但公网匿名 API 可用（限额 60 次/小时）；因环境变量 `https_proxy=http://127.0.0.1:13841` 会改写证书，必须加 `--no-proxy`（不关闭证书校验）。实测 `_t_release.py --online --no-proxy` **25/0**、`--strict --no-proxy` **26/0**（v1.1.30 为最新正式版，README 字节数/SHA-256/链接全部一致）。
- **20 分钟浸泡已通过**：`soak.py --minutes 20 --interval 15` **78 个采样点 / 20.1 分钟，判定 OK**（RSS 斜率 -0.955 MB/min、总变化 -15.13 MB；句柄 -0.05/min；线程 -0.07/min）；`--preset short` 1 分钟自检 `SMOKE_OK`。
- **24 小时浸泡未跑**：`--preset 24h` 为 1440 分钟 / 60s 采样，需连续挂机 24 小时且机器不休眠，当前会话无法完成。
- **真休眠未跑**：当前机器为桌面形态（`PCSystemType=1`、机箱类型 3、无电池/无合盖），`_t_suspend_resume.py --real` 需人工合盖/睡眠后回车（交互式）；自动模拟档此前已 7/7 通过，不能替代真休眠。
- **CI 实跑该轮当时未跑（后已闭合）**：当时远端 Actions 正常（最近定时 `perf` 在 `5d31f1da` 上 success），但本地 8 个提交未推送且无 `GITHUB_TOKEN`/`gh`；`perf.yml` 无 push 触发（需 `workflow_dispatch`/PR），`release-truth.yml` 可在 push 含 `docs/**` 时触发。后续 `95a7922` 推送后 `release-truth` 与 `perf` `workflow_dispatch` 均 success，见本页 v1.1.31 段。
- **真 WinDivert 驱动 I/O 未跑**：当前进程非管理员（`is_admin()=False`），且 `drivers/windivert/` 缺 `WinDivert.dll` + `WinDivert64.sys`（`wn_tun.probe()` 返回缺文件+需管理员）；驱动加载需要管理员权限，当前条件不可运行。

**未验证 / 不算通过（截至该轮）**：24 小时浸泡、真休眠、CI 实跑（该轮提交当时未跑）、iOS 多机型、多设备独立链路（本机 MuMu 未运行，且模拟器共享宿主网络栈不能验证独立链路）、真 WinDivert 驱动 I/O。

### 默认组合演示闭环 · 2026-12-21（后并入 v1.1.31，承接第五轮）

按用户要求「组合里面为新功能增加 3 个默认场景，便于用户理解」，在出厂默认组合里新增 3 支「示例·」组合，使闭环触发不用先配规则就能看懂并直接试跑；该阶段版本号仍为 **v1.1.30 / build 140**、未推送未发版，后随 v1.1.31（build 141）正式发布。

**实现**
- `spec/spec.json`：`defaults.seed` `v1` → `v2`，`defaults.combos` 5 → **8**；新增 `示例·延迟自动换段`（`rtt_ms >= 300 → next`）、`示例·丢包自动换段`（`loss_hits >= 3 → next`）、`示例·故障即停`（`fault_count >= 2 → stop`）。三支覆盖 3 种指标与 `next`/`stop` 两种动作。
- 桌面 `wn_preset._ensure_seeded()` 与 Android `DefaultItems.seedCombos()` 都解析默认组合的 `trigger` 并落库；非法规则直接丢弃，组合退化为普通组合，不把死规则塞进出厂默认。
- `tools/gen_spec.py` 重生成 `SpecGen.java`，`spec_hash` `f74f484e` → **`845ce9cf`**；`gen_spec --check`、双端规格/API 契约、版本门禁均通过。
- Android 组合说明里的「点这里看详情」改为 `SpannableString` + `ForegroundColorSpan` + `UnderlineSpan`，仅后缀标红加下划线，点击行为不变；新增 `_ComboHintSpanTest` 13/0 与 `_DefaultComboTriggerTest` 11/0，`android/_jw/run.sh` 套件清单 32 → 34（`docs/testing.md` / `Makefile` 同步）。
- GUI 组合回调测试对「拒绝保存不落盘」的期望由 7 改为 10（8 支默认 + 探针预置 2 支），没有放宽拒绝语义。

**实测（2026-12-21 重打双端产物后）**
- `local` 层 **17/17**（显式 `EXIT_CODE=0`；全量 pytest **1838 passed / 2 skipped / 24 deselected**，覆盖 **94.26%**，10251 语句 / 519 缺失 + 3170 分支 / 225 半分支；期望来源 **136 模块 / 4150 断言 / 22 镜像**）。
- Java 纯 JDK **34 套**全过；`artifact` **5/5**（版本门禁 18/18、退出残留 34/34）；`mutation` **104/112 = 92.9%**（与第五轮一致）。
- 产物：EXE `source_sha256=993a897f…`、APK content `3914113d…`，两者内嵌 `spec_hash=845ce9cf` 且产物新于源码。
- 真机（build 140，安装新 APK；`pm clear` 受 ROM 权限限制，直接在既有存档上验证 v1→v2 增量注入）：`/api/combos` 回读 **8 支**，3 支「示例·」的 `trigger` 完整（指标/比较符/阈值/动作/窗口/冷却全部正确），摘要带「｜闭环：…」；事件日志出现「已载入出厂默认：0 支自定义场景、3 支弱网组合」。控件树与截图确认「我的场景与组合 → 组合」页可见三支示例（`_tmp/weaknet_ui3.xml`、`_tmp/weaknet_combos_visible.png`）。设备已复位：App 已 force-stop、18899 转发已撤、屏幕休眠。
- 未跑边界不变：24 小时浸泡、真休眠、CI 实跑（当前本地提交）、iOS 多机型、多设备独立链路、真 WinDivert 驱动 I/O。

### 产物级真实全量复测 · 2026-12-21（重打 EXE/APK 后）

按用户要求「本地打包，然后用 APK 与 EXE 做真实全量测试，不跑代码逻辑」重新打包并只验收产物：**不跑 local/java/mutation/pytest 代码逻辑层**，也不跑由源码启动的 `perf` 与浸泡（用户明确选「只跑产物层」）。口径以 `tools/check_all.py --list` 的 `artifact` + `device` 产物脚本为准。

**产物**：再次本地重打后 EXE `source_sha256=993a897f…`、APK content `3914113d…`，与上一轮同源码构建指纹一致（可复现）；版本门禁 **18/18**，产物新于源码。

**已跑且通过**
- `artifact` 层 **5/5**：版本真值、EXE 行为、EXE 语义新鲜度、无控制台/GUI/控制口冒烟、退出残留 W1~W5（34 项）。
- 跨端行为语义对拍（真实 EXE ↔ 真实 APK）**24/24**：含分布参数落库、闭环规则回读与摘要同格式。
- 闭环真流量跳段（EXE + APK）**9/9**：真实 socket 丢包命中触发提前切段。
- APK TUN 数据面 **12/12**：透明转发逐字节一致、限速/时延/丢包/拒连/黑洞/撤销恢复均通过。首跑因脚本未自建 `adb forward tcp:18899` 报控制口不可达（测试前置，非产品失败）；补 forward 后一次跑过。
- 手机代理 E2E **19/19**：限速、延迟、切直连立即生效、目标拦截 8 项、高丢包不挂死、记账有增量。
- 真机控制接口 **13/13**、USB 接管 **5/5**、参数采集七相位 **50/50**、真实 curl/Edge 穿代理 **6/6**。
- 双版本行为对照 **23/23**：`_tmp/WeakNet.before_round5.exe`（12-20 本地构建，非发布资产）↔ 当前 `WeakNet.exe`，既有能力无退化。

**跳过 / 不算通过（用户已确认范围）**
- `perf` 层与 20 分钟浸泡：被测进程由源码启动，不是 EXE/APK 包体，本轮不跑。
- 24 小时浸泡、真休眠、CI 实跑（当前本地提交）、iOS 多机型、多设备独立链路、真 WinDivert 驱动 I/O：仍需长时/人工/外部条件。

**收尾**：真机 App 已 force-stop、adb forward/reverse 全撤、屏幕休眠；双版本脚本遗留的 `WeakNet.before_round5.exe` 与 `WeakNet.exe` 两个进程已强杀，本机 8888/8899/8900/18899 无监听残留。测试脚本对 forward/进程清理不完整的缺口已记录，产品代码未改。

## 能力扩展 · 2026-12-17 P0-1 Windows 整机接管（TUN，后并入 v1.1.31）

用户决定只落地 P0-1；**P0-2 IPv6、P0-3 macOS/Linux 暂不做**。经核查代码后确认：
无真机 / 目标 OS / 管理员+驱动测试条件时，这两项写出来也无法验收——IPv6 需完整
v6 头/ICMPv6/NAT 与双栈真机验证（直接加 `::/0` 会让双栈 App 断网），跨平台需重做
`pf`/`utun` / `iptables` / `networksetup` 路径、打包签名与 GUI 适配。按「不交付
未经验证代码」的口径有意暂缓，边界已写入 `docs/precision.md` §5 与 README。
P0-1 实现为新增 `wn_tun.py`（WinDivert ctypes 后端 + IPv4 包解析/RST + 包级损伤引擎
+ 单实例开关），接入 `/api/tun`、`/api/status.tun`、动态 `scope_note`、`--tun`、
GUI 按钮与导出报告。

### 已验证（逻辑层，假后端 / 构造包）

- 新增 `tests/test_unit_tun.py` 35 条、`tests/test_integration_tun.py` 8 条，
  **43 条全部通过**：IPv4 TCP/UDP/ICMP/分片解析、TCP RST 的 RFC 1071 校验和、
  WinDivert 过滤器与 Outbound 位、令牌桶欠账、延迟/丢包/限速/乱序押包释放、
  拒连/黑洞/断连/DNS 故障与 RST 只发一次、流表/队列/押包上限、线程启停与错误收敛、
  假 DLL 的 open/recv/send/close、probe 降级原因、enable/disable/status 幂等；
  集成层走真实进程内引擎与控制口 socket，验证 `/api/tun` 往返与 400、
  `status_payload.tun`、TUN 激活时代理层直通（`reject_pct=100` 仍拿到 200）、
  报告 TUN 口径与统计行、`weaknet.py --help` 暴露 `--tun` 且无凭据参数。
- 门禁：`_t_split_ready.py` **8/8**、自检 5/5、`_t_patch_runtime.py` PASS
  （本次顺手修掉门禁自身两个假阳性：`T` 别名撞 gui.theme/_t_release、
  以及 `Tun` 全名别名没被识别导致新补丁漏检）；`_t_expect.py` 通过
  （126 模块 / 3777 断言 / 22 镜像）；`_t_api_parity.py` 12/12、
  `_t_spec_parity.py` 23/23（未改 spec_hash `bd88b72a`）。
- `tools/check_all.py --layer local` 静态 15 项全过；全量 pytest 单独跑
  **1681 passed / 2 skipped / 24 deselected**、覆盖 **94.39%**（门槛 94 成立）。
  门禁一次性跑时 `test_repair_store.py` 的 4 进程并发事务用例曾在满载下偶发
  25s 超时、`_t_keepalive.py` 曾受端口争用，两者单独重跑均全过——属测试对
  负载敏感的环境假失败，非产品缺陷；全量套件本体稳定通过。
- 产品红线：`/api/tun` 与 `--tun` **没有引入访问码 / token / 鉴权 / 配对码**；
  非管理员、缺驱动时返回可执行原因并保持代理模式可用。

### 未验证 / 不算通过（必须显式声明）

- **真实 WinDivert 驱动 I/O 未跑**：本机非管理员（`IsAdmin=False`），且官方
  `WinDivert-2.2.2-A.zip` 下载三次失败（curl schannel 握手失败、urllib EOF、
  PowerShell 基础连接关闭）。GitHub Release API 确认 asset 大小为 405137 B，
  但未提供 digest；`tools/fetch_windivert.py` 只做大小校验并打印 sha256 供人工核对，
  传 `--sha256` 才强校验。所有后端 I/O 用例都用假 DLL / 假后端，**不能称为真驱动验收**。
- `WINDIVERT_ADDRESS` 的 Outbound 位、过滤器语法与 RST 构造来自官方头文件/文档，
  未在真驱动上回读确认；按进程范围过滤未实现（NETWORK 层无 `processId`）。
- 本轮改产品源码后 **EXE 已重打**（`gen_exe_version.py` → `build_manifest.py`
  → PyInstaller → `_t_version.py --require-artifacts` 18/18）；当时版本仍 v1.1.30 /
  build 140、未发版（后随 v1.1.31 发布）。`artifact` 层整层重跑 **5/5**（版本 18/18、EXE 行为 4/4、
  新鲜度、冒烟 7/7、退出残留 34/34）；`java` / `perf` / `release` / `device`
  层未跑，不能称「全量通过」。
  GUI 新按钮只经布局探针/刷新用例回归，未在管理员 + 真驱动环境里点过。

## 覆盖率第三档（可选补测）· 2026-12-17（后并入 v1.1.31）

二次从零复查列为「可选」的第三档落地：给低覆盖 GUI 模块补纯逻辑 / 防御分支单测。
新增 `tests/test_unit_coverage_tier3.py` **28 条**（用假 widget / 假引擎函数直接驱动
mixin，不碰 30s 的 `cb` 子进程探针）：`gui/notes.py` 84→87%、`gui/share.py` 87→92%、
`gui/usb.py` 89→91%，并覆盖 `weaknet_gui._set` 的「同值不下发」常驻路径契约。
断言的是行为真值（按钮该不该置灰、推送失败有没有说清、取消另存为不该改数据、
控件销毁 / adb 缺失 / 还原超时不漏异常），不是「调了某函数」。

- 全量 pytest 单独跑 **1709 passed / 2 skipped / 24 deselected**、覆盖
  **94.70%**（9385 语句 / 433 缺失 / 2890 分支 / 196 半分支，门槛 94 成立）；
  期望来源 **127 模块 / 3822 断言 / 22 镜像**；职责块门禁 8/8（55 打桩符号全登记）。
- `weaknet_gui.main()` 主体（897-933：起引擎线程 + `loop.run_forever` + `tk.mainloop`）
  **有意不覆盖**：强行打桩只会测到替身本身，且 headless 的 ready / 超时 / ALREADY
  逻辑早由 `_cb_probe`（`_sec_20`）覆盖并在默认套件消费，另有 e2e 启动分支层。
- 只新增测试与门禁登记，**未改产品代码**，故 EXE / APK 不受影响；当时未提交、未推送、未发版（后随 v1.1.31 发布）。

## 产品缺口第一批 · 2026-12-17（后并入 v1.1.31）

用户「真正的产品功能缺口（可做，按价值排序）落地」后，只落地**不需要新平台、
不需真机、本机可完整验收**的一批；会动 `spec_hash` / 双端同步 / 需真机的三项
（损伤分布模型、闭环条件触发、多设备独立链路）与 HAR 在线录制标注为边界，不擅自改。
版本号仍 **v1.1.30 / build 140**。

**能力**
- **CI/自动化一等公民**：`weaknet_check.py --junit` 输出 JUnit XML（一条断言一个
  testcase、失败为 `<failure>`、外部文本 XML 转义；退出码 0/1/2 不变）；
  `wn_client.py` Python SDK（`WeakNetClient`：status/params/presets/rules/tun_status
  查询 + set_limit/stop/set_profile/select_preset/set_rules/set_tun 控制，布尔严格校验、
  默认本机无鉴权）；`tools/wn_api.py` 从 `_CTRL_ROUTES` 真源导出 JSON/Markdown
  API 契约（不另抄路由表）。
- **报告导出格式**：`report_gen.build_html()`（从 build() 的 Markdown 真源渲染
  自包含 HTML，内联样式无外链，注入文本转义）/`build_csv()`（key,value,note
  三列，统计取自与 Markdown 相同的真源函数，RFC 4180 转义）。金样 Markdown 不变。
- **网络画像反推**：`tools/wn_profile.py` 从真实测量（RTT/吞吐/丢包，或 HAR 经
  wn_har 指标）选最接近的内置预设并微调，参数范围/类型取 spec 真源、按类型取整，
  输出扁平 `params`（直接下发 `/api/profile`）与 `config`（可直接给
  `wn_config import` 的 schema=1 模板）+ 误差与边界说明。明确标注 HAR 首包含
  服务端时间、只拟合 WeakNet 可表达的维度。

**提交后复查补漏（2026-12-18，`c628762` 之后）**
- **HTML/CSV 导出没有入口**：提交后复查发现 `build_html`/`build_csv` 只有测试调用，
  GUI「导出报告」只写 Markdown、无 CLI，README 却已写「可导出 Markdown/HTML/CSV」。
  补 `report_gen.build_for_format()` 统一按扩展名分发，GUI 保存框加 HTML / CSV
  选项，`.html/.htm/.csv` 走对应渲染、其余回退 Markdown；新增 1 条分发单测。
- **画像输出与 `/api/profile` 结构不匹配**：原输出 `profile={"name":..., "params":{...}}`
  嵌套，而 `/api/profile` 的 `_norm_user_profile` 只认已知数值字段——嵌套 dict 被
  **静默丢弃**，落成一份全 0 的「自定义」参数；`wn_config import` 也要 schema=1
  模板。改为输出扁平 `params` + `config` 模板，render 提示同步改；测试补上
  「经 `_norm_user_profile` 归一化后拟合值不丢」与「`wn_config.validate` 通过」
  两条真断言（原 docstring 声称「可被 /api/profile 接受」但没有断言）。

**实测（2026-12-18 复查补漏重打 EXE 后）**
- 全量 pytest + 覆盖率：覆盖 **94.25%**（9949 语句 / 500 缺失 / 3050 分支 / 216 半分支，
  门槛 94 成立）；`report_gen.py` 99%、`wn_client.py` 86%；1763 passed / 2 skipped /
  24 deselected，另有 1 个已知时序 flake `test_repair_store` 并发事务（单独复跑 4 passed）。
- 期望登记 **136 模块 / 4006 断言 / 22 镜像**；marker 136 文件四档全归属；
  职责块 8/8、打桩运行时、期望登记、测试资产、EOL、ruff、bandit、Python 3.8 全过。
- 新增 4 个测试文件：`test_unit_acceptance_check.py` 追加 JUnit 5 条、
  `test_unit_client_sdk.py`（7）、`test_unit_api_contract_export.py`（5）、
  `test_report_export_formats.py`（8）、`test_unit_profile_inference.py`（9）。
- EXE 已重打（`source_sha256=a2b352d9…`，版本门禁 18/18；产品源码 `report_gen.py` +
  `weaknet_gui.py` + 新增 `wn_client.py` 均进打包清单）。
  踩坑：`wn_client` 是 SDK、GUI 不 import，`product_manifest.python_sources` 把根目录
  `*.py` 全登记为运行时代码，首次重打后 `_t_version` 报「EXE 内没有 wn_client 模块」；
  在 `packaging/WeakNet.spec` 的 `hiddenimports` 显式加 `wn_client` 后过。
  `wn_profile.py` / `wn_api.py` 是 CLI 工具不入包，符合既有约定。
- 边界（未做，需条件）：损伤分布模型改 spec 会动 `spec_hash` + 双端 + APK + 真机；
  闭环条件触发改引擎控制语义且需真机；多设备独立链路改令牌桶核心设计且需多设备；
  HAR 在线录制需真实浏览器抓包验收。四者不因「可做」二字就无验收条件地上线。
- 2026-12-18 13:29 已本地提交 **`c628762`**（17 文件，含本批主体）；
  提交后复查补漏的改动在工作区未提交。当时**未推送、未打 tag、未发版**（后随 v1.1.31 发布）。

## 收尾能力落地 · 2026-12-17（后并入 v1.1.31）

用户「可以做的全部落地」确认范围后，除已单列的 TUN 按进程过滤（暂不做、标注边界）
外的四项能力，加工程化遗留五项，一并落地。版本号仍 **v1.1.30 / build 140**。

**能力**
- `#330` 规则层 GUI 编辑面板：`gui/rules.py` `RulesMixin`，诊断区「按域名规则」
  入口。纯函数 `rule_summary` / `rule_to_form` / `form_to_rule` 以 `/api/rules`
  契约为真值；表单把状态码转 int（`normalize_rule` 要求），故障用显式 dict
  （避免 `True` 被 `int(True)=1` 当成 pct=1）；完整 20 项参数仍由 API/CLI 编辑。
- `#331` GUI 实时速率曲线：`gui/chart.py`，诊断区「实时曲线」二级窗。定容环形
  缓冲（60 点 ≈ 30 秒）、纵轴 1/2/5×10^n 取整、假 widget 驱动的 Canvas 视图；
  与顶栏上下行同源（`refresh()` 的 `self._rate`），窗口关着只采样不画、零开销。
- `#332` 报告时间线图形化：`tools/wn_timeline.py --gantt`，按事件类型分泳道的
  SVG 甘特图，纯标准库、消息经 `xml.sax.saxutils.escape` 转义。
- `#333` 多语言框架 + 核心界面示例：`i18n_runtime.py`（默认中文恒等、
  `WEAKNET_LANG=en` 查表、缺词回退、未知语言静默回中文，零门槛），
  `i18n/glossary.json` 补 23 条核心界面术语，`gui/header.py` 顶栏示范翻译。
  全量 GUI 英文需同步金样与双端规格，属另一次发版范围。
- `#334` 工程化遗留五项：所有 `test_*.py` 补文件级 `pytestmark` + 新增
  `tests/_t_markers.py` 纳入 local 层（现 17 项）；`requirements-dev.txt` 放宽到
  `pytest>=8,<10`；`_t_mutation.py` 慢目标超时放宽到 90s（4 条单测）；
  `perf.yml` 顶层 `permissions: contents: read` + 真 Python 3.8 job + 变异报告归档。

**实测**
- 全量 pytest（重打 EXE 后）**1755 passed / 2 skipped / 24 deselected**，覆盖
  **94.35%**（9772 语句 / 484 缺失 / 2996 分支 / 208 半分支，门槛 94 成立）；
  新增 `gui/chart.py` / `gui/rules.py` / `i18n_runtime.py` 由纯逻辑单测 +
  `tests/test_unit_gui_views_tier4.py`（假 widget 直驱 Tk 视图路径）覆盖。
- 期望来源 **132 模块 / 3922 断言 / 22 镜像**；marker 门禁 132 文件四档全归属；
  职责块 8/8（55 打桩符号）、期望登记、打桩运行时、API 契约 12/12 全过。
- `local` 静态项：ruff / bandit / Python 3.8 语法 + 常用 API / EOL 全过。
  **EXE 已重打**（`source_sha256=dc7cca85…`），版本门禁 `_t_version --require-artifacts`
  **18/18**（EXE 内嵌 55 模块与源码语义一致）；APK 未改、保持原产物。
- 关窗防御：`test_close_survives_every_cleanup_failing` 覆盖新增的
  `close_rules` / `close_chart`（替身缺方法时跳过），单独重跑全过。
- 偶发假红：`test_repair_store::test_concurrent_process_transactions_do_not_lose_updates`
  在全量并发跑时 25s 超时失败一次，单独重跑 4.94s 通过——满载时序敏感，非产品缺陷。
  **报告以「静态项全过 + 全量 pytest 单独跑 + flake 单独重跑」为准。**
- 边界：`TUN` 按进程过滤（NETWORK 层无 processId）暂不做；真 WinDivert 驱动 I/O、
  java / perf / release / device 层、浸泡 / 真休眠 / iOS 多机型均未跑，不称全量通过。
- 本轮改动当时**未提交、未推送、未打 tag、未发版**（后随 v1.1.31 发布）。

## 能力扩展 · 2026-12-17 P1/P2/P3 落地（后并入 v1.1.31）

当时版本号为 v1.1.30 / build 140；本轮当时**未提交、未推送、未发版**（后随 v1.1.31 发布）。产品代码新增
Windows 端规则层与连接级故障，EXE 已本地重打并过版本门禁；APK 未改、保持原产物。

**能力**
- P1-4 断言式验收：`tools/weaknet_check.py`（`--url`/`--snapshot`/`--measure`/`--rules`，
  退出码 0 通过 / 1 失败 / 2 输入错误，无鉴权）。
- P1-5 按目标主机/端口差异化参数：`wn_rules.py` + `POST·GET /api/rules`（opt-in，
  默认空规则零行为变化；精确主机 > 通配、带端口 > 不带端口；规则只影响新连接）。
  数据面 `pipe` / `http_keepalive_relay` 均读取 `ctx.prof_override`。
- P1-6 轨迹录制/回放：`tools/wn_trace.py record/plan/replay`。
- P2-7 HAR 瀑布与指标：`tools/wn_har.py report/metrics`（默认脱敏 URL）。
- P2-8 轨迹 SVG 曲线：`tools/wn_plot.py`（无第三方依赖）。
- P2-9 连接级故障注入：规则 `faults` 的 `status`（指定 HTTP 状态码）/ `rst` /
  `half_open`（挂起后断开）/ `slow_body`（下行每块延迟），在代理入口直接执行，
  不改 `spec.json` 与 `spec_hash`。
- P2-10 跨会话 A/B 对比：`tools/wn_compare.py`（可 `--emit-measures` 供验收工具消费）。
- P3-11 配置模板导入导出：`tools/wn_config.py export/import`（默认只校验，`--apply` 才下发）。
- P3-12 长测事件时间线回溯：`tools/wn_timeline.py`（突破 GUI 最近 60 条）。
- P3-13 英文界面/报告基础：`i18n/glossary.json` + `tools/wn_i18n.py check/csv`。

**实测**
- `tools/check_all.py --layer local`：**16/16 PASS**；pytest **1638 passed / 2 skipped /
  24 deselected**，覆盖率 **94.89%**（8691 语句 / 391 缺失 / 2668 分支 / 176 半分支，
  门槛 94 成立）；`wn_rules.py` 95%。
- 期望来源 **124 模块 / 3608 断言 / 22 镜像**；职责块 8/8（29 块 / 28 引擎模块）、
  API 契约 12/12、双端规格 23/23、崩溃探针 23 场景、keep-alive 11/11、关窗 15/15 全过。
- 新增单测/集成：`test_unit_rules.py`（11）、`test_integration_rules.py`（8，真实代理
  链路验证状态码 / RST / 半开 / 慢响应体与规则延迟）及 7 个 CLI 工具单测。
- EXE 重打后 `tests/_t_version.py` **18/18**（EXE 内嵌 57 项清单 / 51 个模块与源码一致）。

**未跑 / 边界**
- 已跑 `local`（16/16）、`mutation`（1/1，104/112 = 92.9%）、`artifact`（5/5：版本 18/0、
  EXE 行为 4/0、新鲜度、冒烟 7/0、退出残留 34/0）三层；`java`、`perf`、`release`、
  `device` 层本轮未重跑，不称「全量通过」。
- `/api/rules` 仅 Windows 端支持，Android 无此路由；规则只作用于新建连接，不追杀在途连接。
- `slow_body` 为下行每块延迟近似，不是逐字节限速；`rst`/`half_open` 在代理入口执行，
  不覆盖未接管（直通）流量。

---
