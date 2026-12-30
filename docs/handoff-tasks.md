# 交接任务单（2026-12-26，供外部模型继续）

## 0. 基线与运行环境

- 项目根：`E:/WorkBuddy1/2026-10-13-15-51-24/weaknet`
- 基线提交：**v1.1.33**（tag `v1.1.33`，2026-12-30 发版；含 `1e39e20` 12-25 批、`32fd454`、`4b2b4b3`、`e4ff868`、`72e80a1`、`cd8bb0e`、`f5a8e17` 与 12-30 从零复审修复 + 发版提交）。
- 版本 **1.1.33 / build 143**，`spec_hash=b0f99da1`（`4b2b4b3` 从 `7b927b1e` 更新；相对 v1.1.32 的 `845ce9cf` 有规格变化：闭环指标 3→5）；发布资产已上传 Releases 并覆盖安装两机：
  - `WeakNet.exe` 10,926,838 B / `a6ff7225e3292b6e9c69664308e2f2b04933bcf5eabb5a616639116e6cd367ef`（`source_sha256=157ea4e3…`）
  - `android/WeakNet.apk` 279,661 B / `187e70875fa2d9e4eb574dd69d8628a6b757611859bb9c1b8708ee3594a32b16`（内容指纹 `content-sha256=2832e8b6…`，`source_sha256=35674b3a…`；两机 `base.apk` 已核对哈希一致）
  - 旧 v1.1.32 产物与历史本地包备份在 `_tmp/release_1133_backup/`（EXE `d9ca41a8…`、APK `ae6fb409…`）。
- 工具链：Python **3.10** 用 `D:/python/python.exe`（系统 `python` 版本不同）；JDK 17 在 `E:\Java\jdk-17`；Android SDK 在 `android/sdk`；CI 编排入口 `tools/check_all.py --layer all`。
- 沙箱说明：单条命令累计删除 ≥50 个文件会触发 safe-delete 守卫，导致全量 pytest 在 combine 与部分用例假红。跑全量测试时按 `tests/test_*.py` 拆 5 批独立命令 + `--cov-append` 到同一 `COVERAGE_FILE`，各批 rc=0 后 `coverage report --fail-under=94`。**不要为此降低覆盖率门槛或加 ignore。**
- 最新验证基线（2026-12-30 v1.1.33 发布包完整复测）：`tools/check_all.py --layer local` **18/18**（全量 pytest **2014 passed / 2 skipped / 0 failed**、覆盖率 **94.41%**、静默异常预算不增、关键新模块单文件覆盖率下限），`_t_expect` **145 模块 / 4792 断言 / 23 镜像**；`tools/check_java.py` **RC=0**（40 套 + JaCoCo 整体行 25.1% / 分支 30.6% + 对拍 18 项 0 已知差异 + 门禁自证）、artifact **6/6**（157.7s）、mutation **153/164 = 93.3%**（447.5s，无效 0）、release 离线 **14/0**、`_t_version` **18/0**、D-A `device --dual-serial` **7/7**（含双机 13/13，RC=0，129.1s）、D-B `device` **5 PASS / 0 FAIL / SKIP 2**（RC=0，83.5s）、Android API 契约 **18/0**。上一轮（12-30 从零复审）基线为 local 18/18（2014 passed / 94.41%）、`_t_expect` 145/4792/23、Java RC=0、artifact 6/6、release 14/0、D-A 7/7、D-B 5 PASS + 2 SKIP；更早基线（12-30 第二批修复后 local 18/18 / 2011 passed / 94.39%、12-29 local 18/18 / 1997 passed / 94.41% / Java 40 套 / mutation 153/164、12-26 `4b2b4b3` local 17/17 / 1953 passed / 94.50% / Java 35 套）保留在 `docs/verification.md`。

## 1. 红线（必须遵守）

1. **禁止自动执行** `git add` / `commit` / `push` / `tag` / 创建或上传 Release / 回滚改写历史。每次具体动作前单独征得用户明确授权；本次交接未包含任何提交或发布授权。
2. 不得给免鉴权控制口加 token、不得移除 PIN 广播——项目产品红线。
3. 不得把「未验证 / 需真机 / 待确认」写成「通过」；不得降级门禁口径（94% 覆盖率、mutation 85、artifact 门禁等）。
4. 第三方审计报告只当排查方向清单，每条结论须本地复现后才可派活或修复。
5. 涉及文档数字改动后须复跑 `tests/_t_expect.py`、`_t_markers.py`、`_t_inventory.py`、`_t_version.py`、`_t_spec_parity.py`、`_t_api_parity.py` 与 `git diff --check`。

## 2. 任务清单（按优先级）

### T1 · 重跑变异测试并回填分数（P0，已完成 2026-12-28）
- **目标**：本批修改了 `wn_tun.py`、`wn_ctrl.py`、`wn_share.py`、`wn_ctrl_api.py`、`report_gen.py`、`gui/*` 等引擎代码，当前 `docs/verification.md` 仍引用 12-24 基线 `104/112 = 92.9%`，新代码未经变异检验。
- **执行**：`"D:/python/python.exe" tools/check_all.py --layer mutation`，或 `"D:/python/python.exe" tests/_t_mutation.py --min-score 85`（约 6~7 分钟）。
- **验收（已达成）**：`_t_mutation.py --min-score 85` 实测 **104/112 = 92.9%**（无效 0 个），8 个幸存者与 12-24 基线一致，数字与清单已回填 `docs/verification.md` 未发布段。

### T2 · 修正验证文档过时措辞（已完成，勿重做）
- 2026-12-26 已将 `docs/verification.md` 未发布段标题与说明改为「已本地提交（未升版、未推送、未发版）」，并同步 `_t_expect` 4386、最新 APK 指纹与双真机实测段；复跑 `_t_expect` / `_t_markers` / `git diff --check` 通过。
- 2026-12-28 已再次同步：未发布段标题/说明补 `4b2b4b3` 与 12-26 18:45 重打指纹（EXE `17f3e92d…` / APK `7768962c…`）、local 层 1953/94.50%/Java 35 套、`_t_expect` 142/4617/23、`_t_version` 18/0，并新增「2026-12-28 华为机（D-B）补测复跑与 D5 定性」段；`docs/device-test-plan.md` 补 §8 复跑记录；`docs/handoff-tasks.md` 同步基线。复跑 `_t_expect` / `_t_markers` / `_t_inventory` / `_t_version` / `_t_spec_parity` / `_t_api_parity` / `git diff --check` 全过。

### T3 · release 联网与 strict 复测（P1，已完成 2026-12-28）
- **目标**：本轮只跑离线 R+L 14/0，联网 A 25/0、strict 26/0 未复测。
- **执行**：`"D:/python/python.exe" tests/_t_release.py --online --no-proxy` 与 `--strict --no-proxy`（`--no-proxy` 必需，避免代理改写证书；**不要关闭证书校验**）。
- **验收（已达成）**：已发版 v1.1.32 资产 `--online --no-proxy` **25/0**、`--strict --no-proxy` **26/0**；离线模式 **14/0**（文档 39 / 实际 39），数字已回填 `docs/verification.md`。

### T4 · 远端 CI 实跑（P1，已完成 2026-12-30：v1.1.33）
- **目标**：验证 `perf.yml` / `release-truth.yml` 对 `f75743f` 真实运行，本地绿 ≠ 远端绿（尤其 `py312-compat`、`mutation`、`py38-syntax`）。
- **验收（已达成）**：`release-truth` push master `52688771066` / push tag `52688790132` / release published `52688926587` 均 success；`perf` push `52688770972` 与 release `52688926660` 均 success（各 job 明细见 `docs/verification.md` v1.1.33 段）。12-29 旧 master `49249b3` 定时 `perf` `52634696330` 的 `unit-tests` 偶发失败系 `test_fault_injection.py` 打桩目标错（打门面 `W.can_bind` 而非 `wn_ports.can_bind`），非 v1.1.33 产物缺陷；已于 2026-12-30 修复（改打 `WP.can_bind` + AST 守卫 + 端口占用负向复现），经单独授权后随其后测试修复提交入库并推送 master（提交号见 `git log`）；tag `v1.1.33` 不含该测试修复。

### T5 · 清理杂物与归档失效探针（P2，已完成 2026-12-28）
- **目标**：
  - 根目录未跟踪 `weaknet_presets.json.bak`、`弱网测试报告_v1.1.21.docx`；
  - `tests/_t_share_gui.py` 实跑报 `AttributeError: module 'weaknet_gui' has no attribute 'simpledialog'`（`weaknet_gui.simpledialog` 已移除），属历史一次性探针。
- **执行**：先问用户是否删除两个脏文件；探针按 `docs/testing.md` §6 约定归档为一次性探针并加 `# @probe: <原因>`，或随探针目录成组归档，不修产品代码去适配死探针。
- **验收**：`git status --short` 只剩约定内容，`tests/_t_inventory.py` 仍全绿。

### T6 · 补写 W12 使用说明（P2，已完成 2026-12-28）
- **目标**：`docs/op-matrix.md` §五第 4 条指出「退出前先停止才能导出报告」尚未写进用户文档。
- **执行**：在 `docs/guide.md` 第 39 行（Windows「导出报告」说明）与第 120 行（Android 报告说明）附近补一句「先停止弱网再导出报告；未先停止直接退出会丢会话、报告不可导出」；README 报告能力行可按需补提示。
- **验收**：`docs/op-matrix.md` 第 4 条可标注已闭合并指向 `docs/guide.md`；相关文档一致性门禁全过。

### T7 · 产品决策类优化（P3，已完成 2026-12-28，未发版）
- **Android 与 Windows 能力对齐**：已对齐三件套——`ReportGen.java` Markdown/HTML/CSV、`ConfigTpl.java` + `ConfigTplIo.java` schema=1 配置模板（含 `GET/POST /api/config/template`）、`ChartSvg.java` 实时 RTT 曲线 SVG；对应 4 个纯 JDK 测试类 `_ReportExportFormatsTest` / `_DraftStoreTest` / `_ConfigTplTest` / `_ChartSvgTest` 全过，Java 门禁 39 套。
- **预设数值（已定，不改 spec_hash）**：`4g` 20/30（RTT 50ms）已在 12-01 批落地；`satellite` 维持 700/700（RTT 1400ms）并定性为「双跳/星间链路」极端档，文案注明留待发版随 `spec.json` 一并处理，详见 `docs/parameter_presets_provenance.md`。
- **分布模型（已定，不改 spec_hash）**：12-01 扫描 P2 的丢包分布模型 / `reorder_pct` / 画像新三项分布参数因缺可引用实测样本，维持现有模型与范围，不做无真值拟合；详见 `docs/parameter_presets_provenance.md`。
- **停止态草稿落盘（已落地）**：Windows `wn_identity.py` + `wn_ctrl.py` 与 Android `DraftStore.java` + `Profile.fromMap` + `MainActivity.onCreate` 两端同构，均带 `version=1` 与坏版本丢弃；回归 `test_unit_op_sequences.py` 7 passed、`_DraftStoreTest` 全过。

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
  2. ✅ **已按用户选择落地（2026-12-28）**：PC 侧后台轮询自动还原 —— 新增 `usb_autorestore.py`（`restore_targets` 纯决策 + `AutoRestorer` 单 daemon 线程，5s/轮、adb 失败退避 15s、`stop()` 不阻塞关窗）；接入 `gui/usb.py`（`_usb_adb_for_thread` 不碰 Tk 控件、`usb_auto_q` + `_usb_pump_auto()` 在主线程落地、`_usb_on_connect` 日志与常驻警告同步、`_usb_stale_hint` 文案同步），`weaknet_gui.refresh()` 取结果、`gui/actionbar.on_close()` 先停轮询。归属铁律：绝不碰其它存活实例的记录，动手前重读账本复核，与 `usb_phone.connect/disconnect` 共享跨进程文件锁；`adb devices` 失败时绝不更新离线集合。单测 `tests/test_unit_usb_autorestore.py`（19 项，登记 `_t_expect`），USB 相关回归 90 passed。
  3. ⬜ 未做（用户未选）：WeakNet.apk 侧只读检测：读 `Settings.Global.HTTP_PROXY`，若指向 `127.0.0.1:<端口>` 且该端口无人监听则发通知提示用户手动清代理（需改 APK、重打并装两机；App 无权写全局代理）。
  4. ⬜ 现状：文档与日志如实化（已完成，见上）。
- **红线不变**：不得给控制口加 token、不得移除 PIN 广播；不得把「物理拔线自愈」再写成已支持。

### T11 · 2026-12-29 外部交接单非真机修复（P0/P1/P2 非真机部分已落地；P1-3 真机部分按用户要求延后）
- **依据**：`E:/WorkBuddy1/2026-12-25-18-07-19/WeakNet_外部模型修复交接_2026-12-29.md`；用户明确「修复不需要真机的部分，真机部分延后」。
- **已修复并验证**：P0-1 双端导出剥 `profile.name` + 旧模板兼容；P0-2 跨机导入模板副本语义（目标机新 id、`u:` 重写、悬空引用前置零写入拒绝、部分失败报告、Android `/api/combo` 与 `ComboSheet` 悬空 400/Toast）；P1-1 `ConfigTpl.readUtf8` 字符流；P1-2 mutation 扩展至 165 变异体；P2-1 Android 报告闭环时间线 + A14 章节清单门禁；P2-2 导入覆盖文案对齐；P2-4 `wn_identity.load_draft` 拒绝 `c:`、`usb_autorestore` 重读复核分支单测（覆盖率 91%→93%）、Android 曲线 SVG 范围说明。
- **门禁实测（重打产物后）**：`tools/check_all.py --layer local` **17/17 PASS**（pytest 1992 passed / 2 skipped，覆盖率 94.40%）、`--layer artifact` **6/6**、`--layer mutation` **153/164 = 93.3%**、`--layer release` 离线 **14/0**、`tools/check_java.py` **39 套**、 `_t_version.py --require-artifacts` **18/0**、`_t_api_parity` Win **13/0** + Android **18/0**；`check_py38` / `check_eol` / `_t_spec_parity` 26/0 / `_t_expect` 143 模块 4718 断言 23 镜像 / `_t_markers` / `_t_inventory` 全过。（随后测试方法落地轮：local **18/18**、Java **40 套** + 覆盖率/对拍/自证、pytest 1997 passed / 94.41%，见 `docs/verification.md` 12-29「测试方法落地」段；本轮未改产品源码、未重打产物、未提交。）
- **单机真机（2026-12-29，用户授权打包+单机真机，双机延后）**：D-A `<SERIAL>` 覆盖安装新 APK `c346ccc8…`，P1-3 API/文件级 **21/21**、App 内 UI 导出→导入 **13/13**、UI 报告/RTT SVG 导出、单机闭环触发并验证报告 `### 闭环触发时间线` 小节；收尾 forward/proxy/预设组合均还原。新包指纹与细节见 `docs/verification.md` 12-29 段。
- **双机联调（2026-12-30 补齐）**：D-B 覆盖安装同一 APK，双机发现/分享/PIN 兜底/跨端文件级模板对拍/并发 **13/13**，可执行 `device` 层 **6/6**（82 项），详见 `docs/verification.md` 12-30 段。
- **延后 / 未授权**：远端 CI（push）、任何后续 commit/tag/Release；本批非真机修复已随 `72e80a1` 本地提交（版本仍 `1.1.32 / build 142`、`spec_hash=b0f99da1`）。

### T12 · 2026-12-30 共享测试方法 §1.2「device 可执行层」与双机真机收尾
- **改造**：`tools/check_all.py` 的 `device` 层由「只列不跑」改为 `ANDROID_SERIAL` 门控的可执行层（6 项），进 `--layer all`，无设备逐条显式 SKIP 并报原因，汇总打印实际执行命令；为 `_t_apk_tun_real.py` 补前置 forward；新增条件唤醒守护（仅在 Asleep 时发一次 `KEYCODE_WAKEUP`，避免 ColorOS ANR）。`docs/testing.md` 同步。
- **实测**：有设备 `--layer device` **6/6 PASS**（82 项）；无设备 **PASS 0 / FAIL 0 / SKIP 6**（实际执行 0 条）；双机联调 **13/13**；登记门禁全过（`_t_inventory` 92 脚本 / `_t_expect` 144 模块 4732 断言 / `_t_markers` 144 / `_t_release` 14/0 / `_t_spec_parity` 26/0 / `_t_api_parity` Win 13/0）。
- **未授权**：未推送、未打 tag/发 Release；产物沿用 12-29 已打包版本（未重打）；本批改动已本地提交 `72e80a1`。

### T13 · 2026-12-30 复审第二批缺陷修复（已本地提交，未推送）
- **已完成（本地提交）**：第一批 `cd8bb0e` 仅含 3 个文档修正（`verification.md` 序列号改 `<SERIAL>` 等）；第二批修复已按用户授权本地提交（hash 见 git log），均未推送。
- **本批修复内容**：CI artifact 改 `--exe-only` + `_t_version --require-exe`；device 脚本 EXE 复制隔离、动态端口、显式 `-s`、`try/finally` 删组合与恢复状态、`stop_apk` 先停再撤 forward；`EXIT_SKIP=77` 显式 SKIP 与 TUN `nc`/`timeout` 前置检查；`check_all` 精确在线设备解析与进出层设备状态快照恢复；Java `ConfigTpl.validTrigger` 对齐（缺 action 默认 next、阈值上限 1000000）并把对拍 `KNOWN_DIVERGENCES` 清零；`tools/dual_device_check.py` 入库（去序列号、动态端口、`/api/inbox/resolve` 清理、不 force-stop）并支持 `--dual-serial` 接入 `device` 层。
- **实测**：Java 门禁 RC=0（对拍 18 项 0 已知差异）、本地重打 APK 后 `_t_version --require-artifacts` 18/0、`artifact --exe-only` 6/6、D-A `device` 6/6、D-B `device` 5 PASS + TUN SKIP、双机 13/13 且零残留、本地根配置 SHA-256 前后不变；详见 `docs/verification.md` 12-30 第二批段。
- **剩余边界**：未 push（远端 CI 未跑、真 3.8 未实跑，历史 `72e80a1` 仍含序列号文本）；新 APK 未装机（手机仍跑 12-29 包）；D-B TUN 因 ROM 缺 `nc` 仍为显式 SKIP。下一步需用户单独授权后才可 commit / push / 装机。

### T14 · 2026-12-30 从零复审 + 本地重打复测（已随 v1.1.33 发布）
- **起点**：HEAD `f5a8e17`；用户要求「读取最新内容，缺陷都已修复，从零再次检查，可以打本地包进行复测」。重打 EXE/APK 并覆盖安装两机（旧包备份在 `_tmp/old_exe_recheck_1230/` 与 `_tmp/phone_apk_before_recheck_1230/`，可回滚）。
- **复审修复 4 处（工作区，未 commit）**：① `check_all._device_reverses` 按真实 `adb reverse --list` 输出（`UsbFfs tcp:…`）取行内首个 `tcp:` 字段；② EXE 产物存在但控制口未就绪改判 FAIL（`_t_behavior_parity.py` / `_t_closed_loop_live.py`），APK 未就绪仍纯 SKIP；③ `dual_device_check.py` 新增 `wait_peer` 15s 轮询解决冷启动发现时差；④ `_t_phone_proxy_e2e.py` 补守屏 `keep_awake(ADB, SERIAL)`（ColorOS 息屏冻结 App 致首轮 478s 假失败，logcat `OplusHansManager freeze uid … scene: LcdOff` 实锤）、收尾清理 `_adb_quiet` 逐条容错、`via_proxy_raw` 异常路径 `buf` 初始化、worker 异常写入 detail。
- **实测**：新 APK 两机安装且 `base.apk` SHA-256 与本地 `b4af0e6e…` 一致；D-A 新 APK 触发器契约（缺 action→200 且读回 next、阈值 2000000→400 零写入）；D-A `device --dual-serial` **7/7 PASS（RC=0，125.0s）**、D-B `device` **5 PASS + 2 SKIP（RC=0，77.0s）**；两轮跑前/跑后仓库根配置 SHA-256 不变、两机 forward/reverse 空、清理态 `direct/false/false`、presets 5 / combos 8 / inbox 0、`http_proxy=null`；`local` 18/18（2014 passed / 94.41% / `_t_expect` 145/4792/23）、Java RC=0、artifact 6/6（两种口径）、release 14/0、`git diff --check` 干净、redaction 3 passed。详见 `docs/verification.md` 12-30 从零复审段。
- **边界**：D-B TUN 仍显式 SKIP（ROM 无 `nc`）；远端 CI 结果见 `docs/verification.md` v1.1.33 段；工作区遗留 2 个未跟踪 `.bak`（未入库）。

### T9 · 升版与发版（已完成 2026-12-30：v1.1.33 / build 143）
- **执行**：按用户 2026-12-30 授权升版 `1.1.33 / build 143`（`version.py`、`android/AndroidManifest.xml`、`android/build.sh` 三处真值），重打 EXE/APK，更新 `CHANGELOG.md`（新增 v1.1.33 段）、`README.md`（版本/摘要/下载表/完整 SHA-256/实测数字）、`docs/verification.md`（新增 v1.1.33 发版段 + 未发布段标注已随 v1.1.33 发布）、`docs/testing.md`、`docs/mutation.md`、`docs/handoff-tasks.md`，以新包在两机跑完整门禁与真机复测，再提交 / 推送 / 打 tag `v1.1.33` / 建 draft Release 上传两资产后 publish，并以 `tests/_t_release.py --online --strict` 复核。
- **验收**：发布资产与 README 指纹逐项一致（见 `docs/verification.md` v1.1.33 段）；本机 `--online --strict` **26/0**、远端 `release-truth` 三次与 `perf` 两次均 success（run ID 见同段）。**后续任何提交/发版仍须每次单独授权。**

## 3. 已完成、不要重复劳动

- 闭环触发指标 3→5（`jitter_ms`、`throughput_kbps`）、GUI 配置模板、曲线 SVG 导出、规则完整参数只读视图、报告闭环时间线、`delete_combo_and_stop` 下沉、弹窗居中契约守卫、TUN 按域名规则 + UDP/QUIC 包层覆盖、过时工具 `tools/logserver.py` / `tools/perf_mem.py` 删除。
- 12-25 收尾：`_t_expect` 补登记 `test_unit_api_routes.py`、4 处测试替身适配、双端产物重打、`_t_version` 18/0、6 个文档数字同步（verification / README / architecture / testing / precision / op-matrix）。
- 此前扫描已确认闭合：日志轮转（`wn_base._LogSink` 保留 `.old`）、UDP/QUIC 界面文案（`docs/precision.md`、`docs/guide.md`）、`direct` 预设 `stall_ms=0`。
- 12-26 双真机测试（已本地提交，未推送、未发版；详见 `docs/device-test-plan.md`）：D0–D11 已跑完，两机均装至含 PIN 修复的 1.1.32/142 APK；发现并修复 Android `CtrlServer.resolvePeer` 漏拷 `pin` 与 `ShareNet.push` 缺 `peers()` PIN 补全的真实产品缺陷（`_ShareAuthTest` 19/0，Java 34 套全过）；修正 `test_device_usb.py` 对可写代理 ROM 的假红断言（两机各 5 passed）与 `docs/api.md` 收件箱 `kind` 文档错误；D9/D10/D11 探针残留已从两机和本地 `weaknet_presets.json` 清理，两机 `http_proxy=null`、VPN/forward/reverse 均无残留。
- 12-26 追加 D12 / D13：D12 `allow_legacy` 降级与 W10 端口冲突 **14/14** 通过；D13 物理拔线两轮（43.3s / 23.7s）实测证明**端口守护在物理拔线时不生效**（根因 adbd cgroup），已把源码注释、GUI 日志、`docs/guide.md`、`docs/op-matrix.md`、`README.md`、真机用例 docstring 全部如实化，并按用户选择落地「界面常驻拔线警告」（`gui/usb.py` + 2 条守卫）。守卫合计 13 条断言，`_t_expect` 139/4386/23。本轮只跑了 usb_phone / GUI 相关单测（全过）与静态门禁，**未重跑全量 pytest 与覆盖率**，不称全量通过。其余缓解方案（PC 侧重插自动还原、APK 侧只读通知）用户未选，见 T10。
- 12-28 D-B（华为机；D-A 后段重新上线）补测复跑：`_t_apk_edge` 30/30 + 自清理 3 PASS、`_t_exit_residue_apk` 31/0、闭环 8/8、分享 17/17（1 项 Toast 截图目视 + 机器状态断言）、D11 **6/6**（D-A 离线首轮 5+1 环境受限；D-A 上线后 `D11_ANDROID_DISCOVERY_ALIVE` 通过：`peers=1 PEYM00/172.16.3.10`）、`USB_DB_REAL_TAKEOVER` PASS（`step3c_result.json` 8/8）、设备 pytest 18 passed、D5 修正判据 D-B 5/5。**D5 `am crash` 后 `svc=1,fg=1` 已定性**：是 AMS 保留的 `app=null` 系统 ServiceRecord（系统绑定 VpnService 在进程死亡后的簿记），`pid=0`/`tun=false`，不是假接管；EMUI 崩溃弹窗点「关闭应用」后 `svc=0` 且 60s 无残留。D-A 按同口径复跑 D5 **4/5**：唯一 FAIL 是前台通知 id=2 在进程死亡期间残留（重拉 App 后自动清除、只剩 id=1，force-stop 后无通知；`d5_da_notif_lifetime.json`），如实记录不标通过。**探针误触 PIN 已修**：`step3b_share*.py` 的 `dlg_open` 改按首屏文案判定、重试重新 dump 取坐标（旧坐标曾落在「随机换一个」使 PIN 5377→3990，已恢复 5377）。D-A 侧其余 12-26 结论与双机并发项未复测；详见 `docs/verification.md` 12-28 段与 `docs/device-test-plan.md` §8。

## 4. 完成后的自查口径

每完成一项任务，在 `docs/verification.md` 记实测数字、命令、产物指纹与边界；交付前按六维自查（功能 / 安全 / 性能 / 可读性 / 可维护性 / 测试与可观测）逐项确认，并保留可复现的日志路径。
