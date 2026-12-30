# 双真机测试方案（2026-12-26，12-28 补 D-B 复跑）

> 2026-12-30 更新：本页是 12-26 双真机测试方案的**当时基线记录**（版本 `1.1.32 / build 142`）；项目已于 2026-12-30 发布 **v1.1.33（build 143）**，新包在两机的完整复测（D-A `device --dual-serial` 7/7 含双机 13/13、D-B `device` 5 PASS + 2 SKIP、Android API 契约 18/0）见 [docs/verification.md](verification.md) v1.1.33 段。

## 1. 基线与设备清单

- 代码基线：HEAD `4b2b4b3`（`fix: 修复双机补测暴露的闭环/分享/USB/生命周期缺陷并修正测试假绿`，本地已提交，未升版、未推送、未发版），版本 `1.1.32 / build 142`，`spec_hash=b0f99da1`（`1e39e20` 的 `7b927b1e` 经 `4b2b4b3` 更新而来）。前序：`32fd454`（12-26 早批）、`1e39e20`（12-25 批）。
- 本地产物：`WeakNet.exe` 10,920,273 B / SHA-256 `17f3e92d481f1445b437f0b0c60b6e3667b05c0ef3d8ebd395f9cc7807e970ab`（`source_sha256=ffe013e3…`）；`android/WeakNet.apk` 263,277 B / SHA-256 `7768962c8b9e083e1869b6190fd5655363eefd09b47a89528a2e52bc5051f9e2`（内容指纹 `content-sha256=546003d980aaba81e29c178c64e746114089da078693359796d199e80e8c2796`，`source_sha256=1334da18…`）。12-26 18:45 重打，18:52–18:53 覆盖安装到 D-A / D-B（D-B 已核对 `base.apk` 哈希一致）。历史包：初版 `c03488f6…`、12-26 早批 PIN 修复版 `c5d34cc3…`。
- 工具链：Python 用 `D:/python/python.exe`（3.10）；`adb` 1.0.41 / 36.0.2；`ANDROID_HOME=C:\Program Files (x86)\Android\android-sdk`。

| 编号 | 序列号 | 机型 / Android | 已装 WeakNet（初态 → 测试后） | Wi-Fi / 外网 | 主要用途 |
|---|---|---|---|---|---|
| **D-A** | `<SERIAL>` | OPPO PEYM00 / 13 (SDK 33) | 1.1.30 (code 140) → **1.1.32 (code 142)** 含 PIN 修复 | 172.16.3.10，外网通，无代理/VPN | 跨端对拍、闭环真流量、七相位采集 |
| **D-B** | `<SERIAL>` | HUAWEI TAS-AN00 / 12 (SDK 31) | 未安装 → **1.1.32 (code 142)** 含 PIN 修复 | 同 Wi-Fi，外网通，无代理/VPN | 补 A12（强杀）时序、双机独立链路 |

**版本前提（已于 D0 解决）**：D-A 原 1.1.30 与 D-B 未安装状态已通过 D0 覆盖安装消除；下表 D1–D10（除注明外）均在与 HEAD 对应的 `1.1.32` 上执行，D11 与 D2 复测在含 PIN 修复的重打 APK 上执行。

## 2. 授权边界与红线

1. 本方案**不含任何已执行操作**。D0 覆盖安装、D2/D5/D6 写手机代理或启用 VPN、脚本启停本地 EXE 与 `adb forward/reverse`，均须在开始前逐项征得用户确认。
2. 每步执行前后记录 `adb -s <S> shell settings get global http_proxy` 与 `dumpsys connectivity | grep -i VPN`，确认设备未被留在半配置状态。
3. 退出码口径：`0` 通过、`1` 产品失败、`2` 环境不满足（不算产品失败）；`SKIP` 同样不算通过。
4. 不声称未验证边界已通过；不修改产品红线（免鉴权控制口、PIN 广播）；不降低门禁口径。
5. 首次拉起 VpnService 可能弹系统授权框，需人工点「允许」；自动化不得绕过系统权限。

## 3. 用例矩阵

### D0 · 产物对齐（前置，需确认）
- **目标**：两台设备安装本地 1.1.32 APK，使真机产物与 HEAD 源码一致。
- **命令**：`adb -s <serial> install -r android/WeakNet.apk`（分别用于 D-A、D-B）。
- **判定**：`dumpsys package com.weaknet.app | grep -E 'versionName|versionCode'` 返回 `1.1.32` / `142`；`sha256sum android/WeakNet.apk` 与 §1 一致。
- **副作用**：覆盖 D-A 上的 1.1.30；D-B 首次安装。**回退**：如用户需要旧版，须提供 1.1.30 APK 后再装回。

### D1 · 只读控制口契约（最低风险）
- **目标**：真机 App 控制口 `/api/*` 契约与只读字段。
- **对应缺口**：`docs/verification.md`「控制接口真机」、`tools/check_all.py` DEVICE_MANUAL。
- **命令**：`ANDROID_SERIAL=<SERIAL> "D:/python/python.exe" -m pytest -m device tests/test_device_api.py -q`（D-B 装好 APK 后同样跑一遍）。
- **判定**：pytest rc=0；`adb forward` 用完自动撤销。
- **副作用**：仅探活不通时把 App 拉到前台；不安装/卸载/清数据。

### D2 · USB 接管不变量
- **目标**：`usb_phone.connect` 在成功或失败下都不留半配置状态。
- **命令**：`ANDROID_SERIAL=<SERIAL> "D:/python/python.exe" -m pytest -m device tests/test_device_usb.py -q`
- **判定**：不变量断言全过；已知部分 ROM `settings put global` 返回 255（缺 `WRITE_SECURE_SETTINGS`），此时不断言 `connect()` 成功，但必须断言代理设置与记账被正确回滚。
- **副作用**：会写 `settings put global http_proxy`；结束后核对为 `null`。

### D3 · 跨端行为语义对拍（本批核心）
- **目标**：真实 `WeakNet.exe --headless` ↔ 真实 APK，同一动作序列逐项比对行为语义字段。
- **对应缺口**：本批闭环 3→5 指标、规则与组合语义在真机上的跨端一致性。
- **命令**：`ANDROID_SERIAL=<SERIAL> "D:/python/python.exe" tests/_t_behavior_parity.py`
- **判定**：rc=0；rc=2 为环境不满足（不算产品失败），须写明原因。
- **副作用**：启动本地 EXE 与 `adb forward`；结束后停止 EXE 并撤 forward。

### D4 · 闭环真实流量跳段（本批核心）
- **目标**：真实 socket 流量打上 `loss_hits` 等指标，验证组合真的提前切段（非仅控制口回读）。
- **命令**：`ANDROID_SERIAL=<SERIAL> "D:/python/python.exe" tests/_t_closed_loop_live.py`
- **判定**：rc=0；记录触发的指标与切段前后段号。
- **副作用**：启停 EXE/APK 组合播放与本地 HTTP 服务；结束后恢复直连态。

### D5 · 手机代理数据面 E2E
- **目标**：`ProxyServer -> Pipe` 的延迟/限速/丢包/切场景立即生效（USB 回环，不依赖跨网路由）。
- **命令**：`ANDROID_SERIAL=<serial> "D:/python/python.exe" tests/_t_phone_proxy_e2e.py`
- **判定**：各相位完整性、延迟注入与恢复基线逐字节一致。
- **副作用**：`adb forward 18888` + `adb reverse 9126`；结束后撤销并检查 `http_proxy=null`。

### D6 · TUN 真机数据面
- **目标**：`VpnNetService -> TcpSession` 经公网镜像的延迟/完整性/拒连/黑洞，对照关 VPN 的 wlan 基线。
- **命令**：`ANDROID_SERIAL=<serial> "D:/python/python.exe" tests/_t_apk_tun_real.py`
- **判定**：完整性/延迟/拒连/黑洞按脚本严格口径，吞吐容差 0.55~1.35x；撤销弱网后与基线逐字节一致。
- **副作用**：启停手机 VPN；需外网镜像，耗时较长；结束后确认 VPN 已关闭。

### D7 · 双机专项（A12 强杀 + 多设备独立链路）
- **目标**：补 `docs/op-matrix.md` §五第 3 条 A12（Android 12 强杀）与「多设备独立链路」未验证项。
- **执行**：在 D-B（Android 12）上拉起弱网 VPN/组合后，用 `adb -s <SERIAL> shell am force-stop com.weaknet.app` 强杀，检查：VPN 接口是否撤销、`http_proxy` 是否为 `null`、再次启动能否正常恢复；随后 D-A 与 D-B 同时开不同组合，交叉验证两端流量统计与状态互不串扰。
- **判定**：强杀后无 VPN/代理残留；双机状态与统计各自独立；异常可定位到 serial。
- **副作用**：强杀 App、启停双机 VPN；结束后逐台核对还原。

### D8 · 七相位参数采集（长时可选）
- **目标**：`cfg` / `rate` / `delay` / `mtu` / `premise` / `integrity` / 相位汇总的设备侧 100ms 采样精度。
- **命令**：`ANDROID_SERIAL=<serial> "D:/python/python.exe" tests/_t_20261116_param.py all --rounds 3`
- **判定**：按脚本七相位口径，记录稳态速率、首字节增量、MTU 生效与 8MB 下载 sha256 一致性。
- **副作用**：需外网、耗时较长；建议单排时段。

## 4. 执行顺序与推荐批次

| 批次 | 用例 | 说明 |
|---|---|---|
| **第一批（最小必做）** | D0 → D1 → D3 → D4 | 对齐版本后直接补本批最关键的跨端语义与闭环真流量缺口 |
| 第二批 | D2 → D5 → D6 | 补 USB 与两条数据面链路，逐项核对代理/VPN 还原 |
| 第三批 | D7 → D8 | 双机 A12 强杀与独立链路；七相位采集单排 |

## 5. 环境还原与异常处置

- 每条命令结束后执行：
  - `adb -s <S> shell settings get global http_proxy`（期望 `null`）
  - `adb -s <S> shell dumpsys connectivity | grep -i "NOT_VPN\|VPN"`（确认无 WeakNet VPN 接口残留）
  - `adb forward --list` / `adb reverse --list`（期望无遗留映射）
  - `tasklist //FI "IMAGENAME eq WeakNet.exe"`（确认测试启动的 EXE 已退出）
- 双机并行时控制口用不同本地端口（如 D-A `18899`、D-B `18898`）；实测此版本 adb 的 `adb -s <S> forward --remove-all` 会清空**所有设备**的映射，收尾须按 `adb -s <S> forward --remove tcp:<port>` 逐端口移除。
- D6 与 D8 依赖设备端 `nc` 探针（HUAWEI TAS-AN00 无 `nc`，只能记环境限制）；首次建 VPN 需人工在 UI 点「开始弱网测试」并允许系统弹窗。
- 若用例 rc=2 或 SKIP：先查设备授权、ADB 连接、外网与版本对齐，不判产品红；记录具体环境原因。
- 若设备被留在半配置状态：先按 `docs/ownership.md` 的回滚路径恢复手机代理与 VPN，再排查产品代码。

## 6. 结果记录模板

| 用例 | 设备 | APK 指纹 | 命令 | 退出码 | 关键实测值 | 日志路径 | 备注/边界 |
|---|---|---|---|---|---|---|---|
| D0 | D-A / D-B | `c03488f6…36cb05` | `adb -s <S> install -r android/WeakNet.apk` | 0 | 两机均 `1.1.32` / `142` | — | 覆盖 D-A 原 1.1.30 |
| D1 | D-A / D-B | 同上 | `pytest -m device tests/test_device_api.py -q` | 0 / 0 | 各 13 passed | — | 只读契约 |
| D3 | D-A / D-B | 同上 | `tests/_t_behavior_parity.py` | 0 / 0 | 各 24/24 通过 | `_tmp/device_1226/d3_da.log`、`d3_db.log` | 含闭环规则与分布参数对拍 |
| D4 | D-A / D-B | 同上 | `tests/_t_closed_loop_live.py` | 0 / 0 | 各 9/9（EXE+APK 真流量提前切段） | `d4_da.log`、`d4_db.log` | `loss_hits` 口径 |
| D2 | D-A / D-B | 修复后 APK | `ANDROID_SERIAL=<S> pytest -m device tests/test_device_usb.py -q` | 0 / 0 | 各 **5 passed**，结束后 `http_proxy=null`、reverse 清空 | `d2_da_retest.log`、`d2_db_retest.log` | 原断言未考虑 HUAWEI ROM 允许写代理导致 `connect()` 真成功的情况，已改按 `ok` 分支断言并统一核对断开还原；两机均在修复测试后重测通过 |
| D5 | D-A / D-B | 同上 | `tests/_t_phone_proxy_e2e.py` | 0 / 0 | 各 19/19 | `d5_da_retry.log`、`d5_db.log` | D-A 首跑因 OPPO `OplusHansManager` 息屏冻结失败，唤醒后通过 |
| D6 | D-A | 同上 | `tests/_t_apk_tun_real.py` | 0 | **12/12**（VPN 建立、口径快照、逐字节一致、限速 4016 kbps、800ms RTT、5% 丢包、100% 拒连/黑洞、恢复） | `d6_da_auth2.log` | 用户人工授权系统 VPN 后通过；脚本自带守屏线程 |
| D6 | D-B | 同上 | `tests/_t_apk_tun_real.py` | 1 | 0 B 基线，终止 | `d6_db_auth.log` | **环境限制，非产品失败**：HUAWEI 机无 `nc`（`nc: inaccessible or not found`），`toybox` 无网络 applet，探针脚本无法运行 |
| D7 | D-A / D-B | 同上 | `_tmp/device_1226/d7_probe.py` | 0 | **13/13**（A12 强杀后无 `http_proxy`/`tun0` 残留、重启可重建 VPN；双机 4g/satellite 独立不串扰、D-A 计数不被重置） | `d7_final.log` | 本方案一次性探针；此 adb 版本 `adb -s <S> forward --remove-all` 会清空所有设备映射，须按端口移除 |
| D8 | D-A | 同上 | `tests/_t_20261116_param.py all --rounds 3` | 0 | **50/50**（cfg/rate/delay/mtu/premise/integrity/resource；时延注入 Δ≈2.05×(up+down)+38ms R²=0.9937；8MB sha 一致） | `d8_da.log`、`_tmp/param_all_122446.json` | 依赖设备端 `nc`，D-B 无法运行 |
| D9 | D-A / D-B | 初版 1.1.32 APK（`c03488f6…`） | `_tmp/device_1226/d9_probe.py` | 0 | **9/9**（同 Wi-Fi 子网手机↔手机 UDP 发现+PIN、场景/组合推送、闭环 trigger 传播、同名进收件箱 keep/overwrite、非法 peer/空载荷） | `d9_final.log` | PIN 通过且无同名时自动直达本地库（非进收件箱）；另发现 `docs/api.md` 把 `kind` 写成 `env`，实际为 `preset`，已修正 |
| D10 | D-A / D-B | 初版 1.1.32 APK（`c03488f6…`） | `_tmp/device_1226/d10_dual_deep.py` + A10 复验 | 0 | 反向分享 DB→DA 参数一致；接收端播放分享组合生效 `down_kbps=2500`；A9 改接管范围两机 VPN 重建并恢复；A10 改 MTU=9000 两机经 `effective_mtu` 确认 1500→9000→1500 重建并恢复；双机并发流量隔离（A congestion 3.68s vs B direct 0.014s） | `d10.log` | A10 首跑探针用 `ip link show tun0` 读接口为空（探针读取口径问题，非重建失败，`rebuilt=True`），改用 `/api/status` 的 `effective_mtu` 复验两机通过 |
| D11 | D-A ↔ PC EXE | **修复后 APK**（`c5d34cc3…`） | `_tmp/device_1226/d11_win_android_share.py` | 0 | **8/8**：Win→Android 参数一致、Android→Win 首次自动直达 PC 本地库、同名冲突进 PC 收件箱 `kind=preset` 且 `resolve` rename 另存一致、`include_rules` 对 Android 忽略（push 200 有效）、PC 错 PIN 403、线上 8900 直连 Android 缺 PIN 403 / 旧版 `ver=1` 默认 409、无 EXE 残留 | `d11_pass.log` | 首轮暴露 Android 真实缺陷：`resolvePeer` 漏拷 `pin`、`ShareNet.push` 缺 `peers()` PIN 补全，已修 Java + 单测 + 重打 APK；名称 `D11_Android场景` 被 `name_max=10` 截为 `D11_Androi` 属规格行为 |
| D12 | PC + D-A / D-B | 修复后 APK | `_tmp/device_1226/d12_legacy_conflict.py` | 0 | **14/14**：`allow_legacy=true` 时线上 8900 推 `ver=1` 无 PIN 只进收件箱不入库（PC 与两机一致）、关闭后恢复 409、`ver=2` 错 PIN 在兼容模式下仍 403；W10 端口已映射他处时 `connect()` 干净拒绝（`stage=reverse`）不抢映射不改代理，收尾 reverse 清空 | `d12.log` | 收件箱与 `allow_legacy` 开关均已复原 |
| D13 | D-B（真实拔线）+ D-A（回滚路径） | 修复后 APK | `_tmp/device_1226/d13_unplug_probe.py`、`d13_diag.py` | 1（缺陷） | 两轮人工拔线 43.3s / 23.7s：**端口守护未生效**（重插后 `http_proxy` 仍为 `127.0.0.1:<端口>`、守护日志零新增、守护 PID 已死）；诊断心跳在拔线当秒同时停止；`/proc/<pid>/cgroup` = `0::/uid_0/pid_<adbd>` 证明根因是 adbd 结束整组 cgroup 进程；`setsid`/`nohup` 无效、shell 无权迁 cgroup、`pm grant WRITE_SECURE_SETTINGS` 被拒 | `d13_db.log`、`d13_diag_run.log` | 守护在「USB 仍连接但映射单独移除」时实测 3.7s 清代理；重插后二次 `connect`/`disconnect` 正常还原；OPPO 因 ROM 拒绝 shell 写全局代理走干净回滚，无法进入真实接管态。**结论：物理拔线自愈不成立，已改源码注释 / GUI 日志 / guide / op-matrix / README 并加一致性守卫**；缓解方案由用户选定「界面常驻拔线警告」并已落地（`docs/handoff-tasks.md` T10 方案 1），PC 侧重插自动还原与 APK 侧通知未做 |

结果已回填 `docs/verification.md` 未发布段的「2026-12-26 双真机实测与跨端修复」，并同步更新 `docs/handoff-tasks.md`、`docs/op-matrix.md` 对应项状态。

## 7. 本方案不覆盖（不得称通过）

Windows 真实 WinDivert 驱动 I/O、代理模式 UDP/QUIC、24h 浸泡、真休眠唤醒、iOS 多机型、HAR 在线录制、TUN 按进程过滤、P0-2 IPv6、P0-3 macOS/Linux、多语言全量界面。

双机 / 跨端分享专项仍未覆盖的边界：
1. **PC ↔ Android 同子网 UDP 自动发现与按昵称/PIN 推送**：PC 在以太网 `192.168.1.49`（网关 `192.168.0.1`），手机在 Wi-Fi `172.16.3.x`，跨三层子网 UDP 广播互不可达；D11 走 `/api/push` 的 `ip:port` 直连。两手机之间同属 `172.16.3.x` 的 UDP 发现与分享已在 D9 验证通过。`resolvePushPin` 从 `peers()` 兜底补 PIN 的分支有纯 JDK 单测，但其端到端触发依赖对端出现在 `peers()` 中，需 PC 与手机同子网才能自然复现。
2. **USB 物理拔线 / 重插**：已在 D13 实测，结论是**端口守护在物理拔线时不生效**（守护随 adbd 的 cgroup 被结束，手机保留代理直到插回后点「断开」或手动清空）。**Wi-Fi ↔ 移动数据切换**、拔线瞬间的端口占用竞态仍未测。
3. **`allow_legacy=true` 开启后的旧版无 PIN 降级**：仅实测了默认 `allow_legacy=false` 时 `ver=1` 返回 409；打开开关后「无 PIN 一律只进收件箱、不自动覆盖」未做线上实测。
4. **D-B 的 TUN 数据面与七相位采集**：因 HUAWEI 机无 `nc` 二进制未运行，记环境限制而非通过；OPPO 息屏下 `OplusHansManager` 冻结会导致控制口超时，长时测试需保持亮屏或针对 ROM 设置白名单。
5. **24h 浸泡与真休眠唤醒**未在双机上执行。

## 8. 2026-12-28 复跑记录（`_tmp/retest_1226/`，主体 D-B；D-A 后段重新上线）

D-A 在复跑主体阶段离线，只复跑 12-26 晚 `4b2b4b3` 修复后需在新 APK 上回归的 D-B 项；随后 D-A 重新上线（同为 12-26 18:45 重打 APK `7768962c…`），补跑了 D-B 的 D11 发现项与 D-A 的 D5 修正口径。D-A 侧其余 12-26 结论与双机并发项未复测。

| 项 | 脚本/命令 | 结果 | 日志/结果文件 | 备注 |
|---|---|---|---|---|
| 官方脚本（边界+退出残留） | `step4_rerun_official.py DB` | `_t_apk_edge` **30/30** + 自清理 3 条 PASS；`_t_exit_residue_apk` **31/0** | `step4_official_rerun_result.json`、`apk_edge_DB.log`、`exit_residue_DB.log` | 预建名为「自定义」的标记场景，核对脚本不误删基线、按精确 id 删除 |
| 闭环新语义（D1/D2/D8/D10/D12/D13） | `step3a_closed_loop.py DB` | **8/8 PASS** | `step3a_result.json`、`step3a_db_1228.log` | 代理 + TUN 两条数据面、`action=stop`、cooldown、短窗口、`reject_pct` 计 fault_count |
| 分享 D6/D7/D9 + ShareSheet 真机 UI | `step3b_share_db.py` | **17/17** | `step3b_result_db.json`、`step3b_share_db_1228b.log`、`shots/ShareSheet_*_DB.png` | Toast 文案在 EMUI 上 dump 抓不到，由截图目视 + 机器断言状态字段；`pin_unchanged=true` |
| D11 广播/反射 | `step3b_d11_db.py` | **6/6 PASS** | `step3b_d11_result_DB.json`、`step3b_d11_db_1228b.log` | D-A 离线首轮 5 通过 + 1 环境受限；D-A 上线后复跑 `D11_ANDROID_DISCOVERY_ALIVE` 通过（`peers=1`：`PEYM00 / 172.16.3.10`，发现包来源 172.16.3.24×2 + 172.16.3.10×2）；反射项用 DEX provenance 改判（`fix_d11_codesource.py DB`） |
| USB 真接管（D-B） | `step3c_usb_db_takeover.py` | `USB_DB_REAL_TAKEOVER` **PASS**；合并后 `step3c_result.json` **8/8** | `step3c_db_takeover_1228b.log`、`step3c_result.json` | connect→`http_proxy=127.0.0.1:19481`+reverse，`WnHttpProbe code=200 bytes=32768`；disconnect→`null`/空/无账本；D3/D4 沿用 12-26 证据 |
| 设备侧 pytest | `ANDROID_SERIAL=<SERIAL> pytest -m device tests/test_device_usb.py tests/test_device_api.py -v` | **18 passed**（USB 5 + API 13） | — | 15.22s |
| D5 `am crash` 复核 | `step2_d5_db_rerun.py`（修正判据） | **5/5 PASS** | `step2_d5_db_rerun_result.json`、`d5_crash_diag_db.json`、`d5_crash_diag2_db.json`、`d5_crash_followup_db.json`、`shots/d5_crash_*_DB.png` | 详见 `docs/verification.md` 12-28 段：`svc=1,fg=1` 为 AMS `app=null` 系统记录，非假接管；EMUI 崩溃弹窗点「关闭应用」后 `svc=0` 且 60s 无残留 |
| D5 `am crash` 复核（D-A） | `step2_d5_db_rerun.py DA` | **4/5**（唯一 FAIL：notif id=2 残留） | `step2_d5_da_rerun_result.json`、`step2_d5_da_rerun_1228.log`、`d5_da_notif_lifetime.json` | 崩溃后 `pid=0`/`tun=false`/`live_fg=0`/`stale_fg=1`；仅前台通知 id=2 在进程死亡期间残留，重拉 App 后旧 id=2 消失只剩 id=1、force-stop 后无通知；如实记录不标通过 |

- 探针修正：`step3b_share.py` / `step3b_share_db.py` 的 `dlg_open` 改为按 ShareSheet 首屏固定文案/标题栏 ✕ 判定，重试必须重新 dump 取按钮坐标（首轮用「另存为…」可见性误判导致旧坐标盲点落在「随机换一个」，PIN 5377→3990，已恢复 5377 并复跑确认 `pin_unchanged=true`）；`annotate_step3b_ui.py` 与 `fix_d11_codesource.py` 支持 `DA|DB` 角色参数；`step2_d5_db_rerun.py` 把前台服务判定修正为只统计有活进程支撑的 `live_fg`（`app!=null`）。
- 收尾干净态：D-B `http_proxy=null`、无 `pid`/无 ServiceRecord、`tun0` 不存在、`POST_NOTIFICATION: ignore`、`stay_on_while_plugged_in=7`、PIN `5377`、自定义场景 5 条出厂、组合 8 支、收件箱 0；D-A `http_proxy=null`、无 `pid`/无 ServiceRecord、`tun0` 不存在、无本 App 通知、`stay_on_while_plugged_in=0`、`POST_NOTIFICATION` 保持 `Default mode: allow`；两机 `adb forward/reverse` 空；仓库 `git status --short` 仅原有 2 个未跟踪文件 + 3 个 docs 修改。
- 未复测边界：D-A 仅补跑 D5 与作为 D11 对端；D-A 侧其余 12-26 结论（D3 真实 ROM 拒写链、D6 TUN、D8 七相位、D9 双机发现、D13 物理拔线）与双机并发隔离/手机↔手机推送未重跑；D-A 的 `notif id=2` 残留如实记录（重拉自清），不标通过。
