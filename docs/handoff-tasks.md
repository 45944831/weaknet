# 交接任务单（2026-12-26，供外部模型继续）

## 0. 基线与运行环境

- 项目根：`E:/WorkBuddy1/2026-10-13-15-51-24/weaknet`
- 基线提交：12-25 批 `1e39e20`（`feat: 闭环指标扩展、GUI 配置模板与曲线导出，收尾门禁与文档同步`，68 文件 / +3350 / -1051）；12-26 真机修复批（跨端推送 PIN、守护文案如实化、界面常驻拔线警告、测试方案与交接单）已随后续本地提交入库，用 `git log --oneline -2` 核对；未推送、未发版。
- 版本仍 **1.1.32 / build 142**，`spec_hash=7b927b1e`；本地重打产物未上传：
  - `WeakNet.exe` 10,911,776 B / `a0f6735a3e8ecfcb76b8e201d8dcb079361c8e1f7bfc62c289fd6356bb7145aa`
  - `android/WeakNet.apk` 263,277 B / `c5d34cc3d11e282456240288527b38452ce664e7b7b1c0599c5fc4963cada9ee`（12-26 修复推送 PIN 后重打，内容指纹 `87d154a8…d5792`，`source_sha256=d418b3ed…`；已装到两台真机）
- 工具链：Python **3.10** 用 `D:/python/python.exe`（系统 `python` 版本不同）；JDK 17 在 `E:\Java\jdk-17`；Android SDK 在 `android/sdk`；CI 编排入口 `tools/check_all.py --layer all`。
- 沙箱说明：单条命令累计删除 ≥50 个文件会触发 safe-delete 守卫，导致全量 pytest 在 combine 与部分用例假红。跑全量测试时按 `tests/test_*.py` 拆 5 批独立命令 + `--cov-append` 到同一 `COVERAGE_FILE`，各批 rc=0 后 `coverage report --fail-under=94`。**不要为此降低覆盖率门槛或加 ignore。**
- 最新验证基线：`1885 passed / 2 skipped / 24 deselected`、覆盖率 94%、Java 34 套、artifact 6/6、local 静态门禁全绿、release 离线 R+L 14/0。

## 1. 红线（必须遵守）

1. **禁止自动执行** `git add` / `commit` / `push` / `tag` / 创建或上传 Release / 回滚改写历史。每次具体动作前单独征得用户明确授权；本次交接未包含任何提交或发布授权。
2. 不得给免鉴权控制口加 token、不得移除 PIN 广播——项目产品红线。
3. 不得把「未验证 / 需真机 / 待确认」写成「通过」；不得降级门禁口径（94% 覆盖率、mutation 85、artifact 门禁等）。
4. 第三方审计报告只当排查方向清单，每条结论须本地复现后才可派活或修复。
5. 涉及文档数字改动后须复跑 `tests/_t_expect.py`、`_t_markers.py`、`_t_inventory.py`、`_t_version.py`、`_t_spec_parity.py`、`_t_api_parity.py` 与 `git diff --check`。

## 2. 任务清单（按优先级）

### T1 · 重跑变异测试并回填分数（P0，可立即做）
- **目标**：本批修改了 `wn_tun.py`、`wn_ctrl.py`、`wn_share.py`、`wn_ctrl_api.py`、`report_gen.py`、`gui/*` 等引擎代码，当前 `docs/verification.md` 仍引用 12-24 基线 `104/112 = 92.9%`，新代码未经变异检验。
- **执行**：`"D:/python/python.exe" tools/check_all.py --layer mutation`，或 `"D:/python/python.exe" tests/_t_mutation.py --min-score 85`（约 6~7 分钟）。
- **验收**：得分 ≥ 85，记录实际 `killed/total` 与幸存者清单；若低于门槛，先补否定用例/断言而非改分母或排除变异体；把实测数字回填 `docs/verification.md` 未发布段。

### T2 · 修正验证文档过时措辞（已完成，勿重做）
- 2026-12-26 已将 `docs/verification.md` 未发布段标题与说明改为「已本地提交（未升版、未推送、未发版）」，并同步 `_t_expect` 4386、最新 APK 指纹与双真机实测段；复跑 `_t_expect` / `_t_markers` / `git diff --check` 通过。

### T3 · release 联网与 strict 复测（P1，可立即做）
- **目标**：本轮只跑离线 R+L 14/0，联网 A 25/0、strict 26/0 未复测。
- **执行**：`"D:/python/python.exe" tests/_t_release.py --online --no-proxy` 与 `--strict --no-proxy`（`--no-proxy` 必需，避免代理改写证书；**不要关闭证书校验**）。
- **验收**：记录实际通过数；联网失败时区分「公网/限额」与「产品问题」，不要直接判产品红。

### T4 · 远端 CI 实跑（P1，需用户授权 push 后才能做）
- **目标**：`perf.yml` / `release-truth.yml` 尚未对本批代码运行，本地绿 ≠ 远端绿（尤其 `py312-compat`、`mutation`、`py38-syntax`）。
- **前置**：先请用户明确授权 push `1e39e20` 到 origin master；未授权前只保留此任务，不推送。
- **验收**：记录 workflow run ID 与各 job 状态；若失败，本地复现后再修。

### T5 · 清理杂物与归档失效探针（P2，需用户确认删除）
- **目标**：
  - 根目录未跟踪 `weaknet_presets.json.bak`、`弱网测试报告_v1.1.21.docx`；
  - `tests/_t_share_gui.py` 实跑报 `AttributeError: module 'weaknet_gui' has no attribute 'simpledialog'`（`weaknet_gui.simpledialog` 已移除），属历史一次性探针。
- **执行**：先问用户是否删除两个脏文件；探针按 `docs/testing.md` §6 约定归档为一次性探针并加 `# @probe: <原因>`，或随探针目录成组归档，不修产品代码去适配死探针。
- **验收**：`git status --short` 只剩约定内容，`tests/_t_inventory.py` 仍全绿。

### T6 · 补写 W12 使用说明（P2，可立即做）
- **目标**：`docs/op-matrix.md` §五第 4 条指出「退出前先停止才能导出报告」尚未写进用户文档。
- **执行**：在 `docs/guide.md` 第 39 行（Windows「导出报告」说明）与第 120 行（Android 报告说明）附近补一句「先停止弱网再导出报告；未先停止直接退出会丢会话、报告不可导出」；README 报告能力行可按需补提示。
- **验收**：`docs/op-matrix.md` 第 4 条可标注已闭合并指向 `docs/guide.md`；相关文档一致性门禁全过。

### T7 · 产品决策类优化（P3，先问再做）
- **Android 与 Windows 能力对齐**：`android/src/com/weaknet/app/ReportGen.java` 仅生成 Markdown（无 HTML/CSV）；Android 无配置模板、无实时曲线 SVG 导出。需先确认是否要对齐、以哪端为准。
- **预设数值**：`4g` / `satellite` 数值来自 12-01 月度扫描，待产品决策；`direct` 预设 `stall_ms` 现为 0（已修，无需重复）。
- **分布模型**：12-01 扫描 P2 的丢包分布模型、`reorder_pct` 分布参数、画像新三项分布参数拟合。
- **停止态草稿落盘**：`docs/op-matrix.md` §五第 2 条，产品级取舍，需先定存储格式与迁移策略。

### T8 · 外部真值与不可本地闭环边界（仅记录，不得称通过）
- 真实 WinDivert 驱动 I/O 与 TUN 按域名规则真实流量（当前非管理员、缺官方签名驱动，仅构造 IPv4 包 + 假后端单测）；
- 代理模式 UDP/QUIC 仍不受控（`docs/precision.md`、`docs/guide.md` 已声明，仅 TUN 包层覆盖）；
- 24h 浸泡、真休眠唤醒、多显示器负坐标/真实 DPI、iOS 多机型、HAR 在线录制、TUN 按进程过滤、P0-2 IPv6、P0-3 macOS/Linux、多语言全量界面（多设备独立链路已于 12-26 D7 双真机验证通过）。
- 跨端分享剩余边界：PC（192.168.1.x）与手机（172.16.3.x）跨子网时 UDP 广播发现不可达（PC↔手机同子网广播发现、`resolvePushPin` 从 `peers()` 补 PIN 的真链路触发仍未做；详见 `docs/device-test-plan.md` §7）。
- `allow_legacy=true` 降级与 W10 端口冲突已由 D12 实测通过（14/14）；**物理拔线自愈已由 D13 实测判定不成立**（守护随 adbd 的 cgroup 被结束，见 T10）。Wi-Fi ↔ 移动数据切换时序仍未测。

### T10 · 物理拔线自愈缺口的缓解方案（需产品决策，先问再做）
- **事实（真机实测，2026-12-26）**：`usb_phone` 的手机侧端口守护在物理拔线时**不生效** —— 守护是 adb shell 起的进程，留在 adbd 的 cgroup（`0::/uid_0/pid_<adbd>`），传输断开即被整组结束（`setsid`/`nohup` 均无效）；shell 无权迁 cgroup，App 也拿不到 `WRITE_SECURE_SETTINGS`（`pm grant` SecurityException）。守护只覆盖「USB 仍连接但映射单独消失」（实测 3.7s 清代理）。重插后点「断开」可正常还原。
- **已做（不改行为）**：源码注释 / `start_watch` docstring、`gui/usb.py` 接管日志、`docs/guide.md`、`docs/op-matrix.md`（W10「连接 → 拔线」改为 `✗`）、`README.md`、`tests/test_device_usb.py` 文案全部如实化；新增一致性契约守卫 `tests/test_unit_usb_phone_watch.py::test_watch_scope_is_documented_and_gui_never_promises_unplug_self_heal`（7 条断言）。**不要把这些文案改回去。**
- **可选缓解（按风险从低到高，需用户选一个或组合）**：
  1. ✅ **已按用户选择落地（2026-12-26）**：界面在 USB 接管生效期间常驻显示「拔线前请先点『断开』」警告 —— `gui/usb.py` 模块级 `UNPLUG_WARN_TEXT` + 独立标签 `usb_unplug_warn` + `_usb_sync_warn()`（只跟 `usb_on` 走，连接失败路径与断开路径都会刷新），守卫 `test_gui_keeps_unplug_warning_visible_while_takeover_is_on`（4 条）与 `test_usb_sync_warn_tracks_takeover_flag`（2 条）。**不要再把警告塞回状态行**（状态行会被「刷新设备」等消息覆盖）。
  2. ⬜ 未做（用户未选）：PC 侧后台轮询设备状态，检测到「接管记录存在 + 设备重新上线」时自动执行还原（需新增线程与并发/多实例保护，当前 GUI 只在点「刷新设备」时读设备）。
  3. ⬜ 未做（用户未选）：WeakNet.apk 侧只读检测：读 `Settings.Global.HTTP_PROXY`，若指向 `127.0.0.1:<端口>` 且该端口无人监听则发通知提示用户手动清代理（需改 APK、重打并装两机；App 无权写全局代理）。
  4. ⬜ 现状：文档与日志如实化（已完成，见上）。
- **红线不变**：不得给控制口加 token、不得移除 PIN 广播；不得把「物理拔线自愈」再写成已支持。

### T9 · 升版与发版（需用户逐次明确授权）
- 版本号仍 `1.1.32 / build 142`；若发版需先确认新版本号（如 v1.1.33），然后更新 `version.py`、`android/AndroidManifest.xml`、`CHANGELOG.md`、`README.md` 版本段、`docs/verification.md` 发版段，重打 EXE/APK 并刷新指纹，再按用户当次授权逐项执行 commit / push / tag / Release。**本任务单不含任何授权。**

## 3. 已完成、不要重复劳动

- 闭环触发指标 3→5（`jitter_ms`、`throughput_kbps`）、GUI 配置模板、曲线 SVG 导出、规则完整参数只读视图、报告闭环时间线、`delete_combo_and_stop` 下沉、弹窗居中契约守卫、TUN 按域名规则 + UDP/QUIC 包层覆盖、过时工具 `tools/logserver.py` / `tools/perf_mem.py` 删除。
- 12-25 收尾：`_t_expect` 补登记 `test_unit_api_routes.py`、4 处测试替身适配、双端产物重打、`_t_version` 18/0、6 个文档数字同步（verification / README / architecture / testing / precision / op-matrix）。
- 此前扫描已确认闭合：日志轮转（`wn_base._LogSink` 保留 `.old`）、UDP/QUIC 界面文案（`docs/precision.md`、`docs/guide.md`）、`direct` 预设 `stall_ms=0`。
- 12-26 双真机测试（已本地提交，未推送、未发版；详见 `docs/device-test-plan.md`）：D0–D11 已跑完，两机均装至含 PIN 修复的 1.1.32/142 APK；发现并修复 Android `CtrlServer.resolvePeer` 漏拷 `pin` 与 `ShareNet.push` 缺 `peers()` PIN 补全的真实产品缺陷（`_ShareAuthTest` 19/0，Java 34 套全过）；修正 `test_device_usb.py` 对可写代理 ROM 的假红断言（两机各 5 passed）与 `docs/api.md` 收件箱 `kind` 文档错误；D9/D10/D11 探针残留已从两机和本地 `weaknet_presets.json` 清理，两机 `http_proxy=null`、VPN/forward/reverse 均无残留。
- 12-26 追加 D12 / D13：D12 `allow_legacy` 降级与 W10 端口冲突 **14/14** 通过；D13 物理拔线两轮（43.3s / 23.7s）实测证明**端口守护在物理拔线时不生效**（根因 adbd cgroup），已把源码注释、GUI 日志、`docs/guide.md`、`docs/op-matrix.md`、`README.md`、真机用例 docstring 全部如实化，并按用户选择落地「界面常驻拔线警告」（`gui/usb.py` + 2 条守卫）。守卫合计 13 条断言，`_t_expect` 139/4386/23。本轮只跑了 usb_phone / GUI 相关单测（全过）与静态门禁，**未重跑全量 pytest 与覆盖率**，不称全量通过。其余缓解方案（PC 侧重插自动还原、APK 侧只读通知）用户未选，见 T10。

## 4. 完成后的自查口径

每完成一项任务，在 `docs/verification.md` 记实测数字、命令、产物指纹与边界；交付前按六维自查（功能 / 安全 / 性能 / 可读性 / 可维护性 / 测试与可观测）逐项确认，并保留可复现的日志路径。
