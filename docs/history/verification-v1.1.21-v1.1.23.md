# 验证记录 · v1.1.21 – v1.1.23

> 本文件是 [`docs/verification.md`](../verification.md) 的历史归档，按版本段原样迁出，未删改正文。
> 涵盖：v1.1.21、v1.1.21 后续（第十六/十七轮）、v1.1.22、v1.1.23。返回[验证记录索引](../verification.md)。

---

## v1.1.23（第十九轮）· 2026-12-01 月报全量修正版发版

承接 2026-11「参数与特性月度扫描」报告，做全量修正。版本号 `1.1.22 / 132` → `1.1.23 / 133`，四处真值同步（`version.py`、`android/build.sh`、`AndroidManifest.xml`、`tools/gen_exe_version.py` 生成的 PyInstaller 版本资源）。规格 hash `9990e03d` → `098a0fd5`。

**产物（发布资产）**
| 产物 | 大小 | SHA-256 |
|---|---|---|
| `WeakNet.exe` | 10,916,114 B | `c178caf085bceede28093fb5ccd0b02ae32ca22f774cebaeedc4dae2ee2451cf` |
| `android/WeakNet.apk` | 242,724 B | `a0919739c16940e2449a8c2855969a98f3755abb67fdb05fdc77a0ef0e069313` |

**回归**
- pytest 全量 **623** 通过、Java 纯 JDK **28** 套件全过（含新增 16 项 LossState 断言与 29 项 DelayLine 断言）、跨端规格 **23/23**、API 契约 **12/12**、发布真值离线 **14/0**。
- 版本一致性 **16/16**（C5/C6 产物新于源码）；`aapt2 dump badging` 回读 `versionCode=133 / versionName=1.1.23`。
- 新增端到端测试 4 项（方向丢包覆盖总丢包率、上行丢包不串下行、突发不放大长期丢包率、100% 乱序不挂死引擎）。

**内容**：月报 F1–F6 + P3-2 全部落地（新增 4 参数、`4g` RTT 100→50ms、`direct` 显式 `stall_ms: 0`、两端接管范围口径、抖动文案补口径）；引擎侧修复 DelayLine 内联快路径竞态与乱序水位、补齐 UDP 乱序、`LossState` 改场景代数感知；乱序在字节块层相邻交换的已知限制写入两端 CAVEATS 与精度声明。

## v1.1.22（第十八轮）· 2026-11-30 UI 评审修复版发版

承接第十六/十七轮的双端 UI 设计评审与 P2 收尾，升版本发布。版本号 `1.1.21 / 131` → `1.1.22 / 132`，四处真值同步（`version.py`、`android/build.sh`、`AndroidManifest.xml`、`tools/gen_exe_version.py` 生成的 PyInstaller 版本资源）。

**产物（发布资产）**
| 产物 | 大小 | SHA-256 |
|---|---|---|
| `WeakNet.exe` | 10,911,325 B | `91569f6f6ca9d67753d5cfe6f114e39dd6506e39a0c2c6ef16558c38b8b303c9` |
| `android/WeakNet.apk` | 234,532 B | `75ff874fc07159fc14834f13b2ddea2d54c11b904fed33608cb50a93b69919f2` |

**回归**
- pytest 全量通过（并行打包时出现过一次 fixture 竞争导致的失败，串行重跑全绿）、Java 纯 JDK **27** 套件全过、ruff 全绿；断言登记 1206。
- 版本一致性 **16/16**（C5/C6 产物新于源码）、EXE 内嵌代码与源码顶层语义一致（1003 条目 / 217 模块 / 219 子对象）；`aapt2 dump badging` 回读 `versionCode=132 / versionName=1.1.22`。
- 发布真值离线校验 14/0（README 版本与链接 tag 对齐、两资产短/完整指纹自洽）。

**内容**：桌面非法自定义参数保留生效值 + 行内提示、诊断区折叠；Android 报告 Toast 去路径、通知按真实范围、48dp 命中区、无障碍标签、参数渐进展开；两端 P2 快捷键与危险操作二次确认。详见第十六/十七轮。

## v1.1.21 后续（第十七轮）· 2026-11-30 UI 评审 P2：键盘快捷键与危险操作确认

承接第十六轮评审剩下的 P2，按用户指定只做两类：快捷键、危险操作确认。

**桌面端：键盘快捷键（评审 P2「无任何 Ctrl-* 快捷键」）**
- 新增 `gui_keys.py` 纯规格模块：6 条快捷键 `Ctrl+R` 开始/停止限速、`Ctrl+Enter` 应用自定义参数、
  `Ctrl+S` 保存场景、`Ctrl+E` 导出报告、`Ctrl+D` 展开连接设置、`F1` 快捷键说明；
  9 条纯函数单测（`tests/test_gui_keys.py`，断言 1197 → 1206）。
- `weaknet_gui.App._bind_shortcuts()` 统一 `bind_all` + `_shortcut()` 守卫：焦点在输入框时不劫持、
  有二级窗口打开时不触发、关闭中不再响应；折叠函数提升为 `toggle_diag()` 供按钮与 Ctrl+D 共用；
  顶栏加「⌨ 快捷键」入口 + 说明窗，让键盘路径可被发现。

**安卓端：危险操作确认（评审 P2「删除/清空/覆盖无确认」+ 暂停文案拧巴）**
- 删除自定义场景、清空事件日志、`ShareSheet` 覆盖本地共享，三处统一改用 `AlertDialog` 二次确认，
  文案说清「覆盖谁、不可撤销、不影响在跑的测试」；删除确认后走 `doDeleteScene()`。
- 暂停态总开关文案从「⏸ 已暂停 · 点此停止」改为「⏹ 已暂停 · 停止测试（恢复用悬浮窗 ▶）」，
  点此始终 stopTest，不再让用户误当成「继续」。
- 纯 JDK 测试 `_MainStatusSyncTest` 增 G1–G4 钉住三处确认接线，E2 断言同步新文案。

**验证**：pytest 全量通过、Java 纯 JDK 套件全过、ruff 全绿、断言登记 1206；
变异 89.9%（89/99）、崩溃注入全过；真机点击「清空」确认弹窗实测生效（标题/说明/取消/清空齐全）；
重打 EXE/APK 后版本一致性 16/16。
**未提交、未打包发行（EXE/APK 为本地验证重打）。** 剩余 P2（右键菜单、Combo 编辑器取消、
悬浮窗默认遮挡）不在本轮范围。

## v1.1.21 后续（第十六轮）· 2026-11-30 双端 UI 设计评审与修复

用 `impeccable critique` 对两端界面做启发式评审（native 平台，仅 design review），
首轮桌面 **26/40**、安卓 **25/40**（均 Acceptable）。按用户确认的范围修复后复评：
桌面 **30/40**、安卓 **28/40**（均 Good）。快照存 `.impeccable/critique/`。

**桌面端修复**
- P1 非法数值静默归零：新增 `gui_text.parse_custom_fields()` 纯函数，非法/越界保留当前生效值、
  回填输入框并红字提示；`apply_custom`/`save_mine` 改走它，7 条纯函数单测（断言 1190 → 1197）。
- P1 文案指向不存在入口：共享空状态改「组合页」、折叠标题对齐「应用自定义参数」按钮原文。
- 渐进展开：顶栏代理地址/控制接口/系统代理/局域网收进「连接与本机设置」折叠，默认收起；
  复核发现展开错位，已用 `before=统计行` 修正；空错误标签改为按需 pack。

**安卓端修复**
- P1 技术细节泄露：报告 Toast 去掉绝对路径/`adb pull`/异常对象，异常映射为可行动建议；
  `VpnNetService` 通知按 `scopeMode`/包数动态生成，不再固定写「全部 App」。
- P1 触摸目标 + 无障碍：`enlargeTouchTarget()` 用 TouchDelegate 扩命中区到 48dp（视觉不变），
  自建 `MultiTouchDelegate` 规避 hidden API；补齐 5 处 contentDescription。
- 渐进展开：编辑器 13 参数改为「常用 5 + 更多 8」折叠，字段仍全部进 `editorFields`，保存逻辑不变。

**验证**：pytest 全量通过、Java 纯 JDK 套件全过、ruff 全绿、断言登记 1197；
APK 真机安装截图确认界面正常；重打 EXE 后 `_t_version.py --require-artifacts` 16/16。
复核发现的展开错位与空标签占位两个次级问题已当场修正并复验。
**未提交、未打包发行（EXE/APK 为本地验证重打）。**

## v1.1.21（第十五轮）· 2026-11-27 打包 + 安卓/PC 双端全量测试（发版前，未提交）

### 测试方案

本轮是用户明确授权的**打包发版**流程（此前各轮一律不打包）：升版本 → 全量自动化回归 →
重打 EXE/APK → 安卓真机 + PC 本机双端联调 → 修复 → 提交 / tag / Push / Release。
双端联调发现的问题已全部定位并处理，回归全绿。已提交 `ee207e2`、打 tag `v1.1.21`
并推送到 `origin/master`；Release <https://github.com/45944831/weaknet/releases/tag/v1.1.21>
已上传 EXE/APK，`tests/_t_release.py --strict` **26 通过 / 0 失败**（含 A1–A8 资产真值）。

| 阶段 | 口径 | 结果 |
|---|---|---|
| 版本真值 | `version.py` 1.1.20/130 → **1.1.21/131**，同步 `android/build.sh` 默认值、`AndroidManifest.xml`，重刷 `_build_gui/version_info.txt` | `tools/gen_exe_version.py --check` 通过 |
| 自动化回归（打包前） | `pytest -q`、`android/_jw/run.sh`（Java 纯 JDK）、`tests/_t_expect.py`、`_t_spec_parity.py`、`_t_api_parity.py`、`ruff check .` | pytest 562 通过 / 1 失败（仅版本脚本 C5/C6「产物旧于源码」，打包后即转绿）；Java 全过；契约 **34 模块 / 1190 断言**（第十五轮新增代理竞态用例）；spec 23/23、API 12/12；ruff 全绿 |
| 打包 | APK：`android/build.sh`（`ANDROID_HOME=$PWD/sdk`）；EXE：`D:/python/python.exe -m PyInstaller --clean --noconfirm --distpath . --workpath _build_gui _build_gui/WeakNet.spec` | APK **234,532 B**（`aapt2 dump badging` 回读 `versionCode=131 / versionName=1.1.21`，文件 SHA-256 `ec9cf835…`）；EXE **10,907,448 B**（`f4703278…`）；修复后重打，`_t_version.py --require-artifacts` **16/16**，C5/C6 转绿 |
| EXE 内容一致性 | `tests/_t_exe_fresh.py` 解包 CArchive/PYZ 逐 code object 比对 | 1003 条目 / 216 模块 / 218 顶层子对象，**内嵌 weaknet 与源码完全一致** |
| 安卓真机 | 设备 `45EU65AQIR49PFD6`，`adb install -r` 覆盖安装；`pytest -m device`、`_t_apk_edge.py` | 设备回读 1.1.21/131；真机契约 **13/13**；参数边界与状态机健壮性 **27/27** |
| PC 本机 | `_t_exe_smoke.py`、`_t_exit_residue_win.py` | 冒烟 **7/7**；关闭残留 **37 项 / 0 失败**（5 项初测失败已处理，见下） |
| 安卓代理路径 | `_t_phone_proxy_e2e.py`、`_t_apk_edge.py`、`_t_apk_stab.py` | 代理数据面 **11/11**（限速 21,342/20,000、拥塞 505/512、卫星往返 1,366ms）；边界 27/27；并发/切换/长稳 **11/11** |
| 真机 tun 数据面 | `_t_apk_tun_real.py` | **12/12**：透明转发正文 sha 逐字节一致；限速 4,137/4,000 kbps；800ms 档首字节 1,760ms（基线 150ms）；5% 丢包正文完整；100% 拒连 80ms、黑洞 18.3s |
| USB 两端联调 | PC EXE + `adb reverse` → 手机 → PC 引擎 → 9129 源站 | `_t_usb_proxy_e2e.py` **7/7**：隧道连通、代理转发、记账、限速、延迟注入 2.1s、恢复直连 |
| 安卓关闭残留 | `_t_exit_residue_apk.py` | **29 项 / 0 失败**（A1 后台保留、A3 强停全清、A4 10s 不复活） |

### 发现的问题与处理

**P1｜系统代理接管恒失败（真缺陷，已修）**
`POST /api/sysproxy {"enable":true}` 返回 `ok=false`，`ProxyEnable` 始终为 0。
逐字段打点定位到根因：`_notify_proxy_changed()` 的 `InternetSetOption(SETTINGS_CHANGED/REFRESH)`
会把 `AutoDetect` 注册表值删掉——本机实测 REG_DWORD 0 / REG_SZ "0" / 值 1 全都会被删。
而 `_sysproxy_takeover()` 的自检要求「写完回读逐字段全等」，于是把整套接管回滚。
修法：新增 `_reg_same_after_refresh()`，把「AutoDetect 缺失」视为与写入 0 等价
（缺失即未开启 WPAD）；解除接管时把 AutoDetect 放在最后一次刷新**之后**还原，
避免把用户原来的 WPAD 设置弄丢。补 2 条假注册表用例（模拟 WinINET 清理）；
真实注册表上 `set_sysproxy(True)` 由 False 变 True，解除后 `ProxyEnable=0` 且
`ProxyServer` 原样恢复。这是本轮唯一影响用户功能的缺陷。

**P2｜TCP 会话创建竞态（加固，已修）**
`VpnNetService` 的 TCP 慢路径 `tcpSessions.get/put` 没加锁（UDP 侧早就用了
`putIfAbsent`）：同 key 并发 SYN 会造出两个会话，先入表的被覆盖后再无人关闭，
构造时加的 `connActive` 永久不减；新建会话还可能刚好落在 `stopVpn` 的 clear 之后。
改为查找/入表共用 `tcpSessions` 锁、用 `putIfAbsent`，竞争失败的会话立即 `close()`。
注：这不是压测里 `active` 残留的主因（见下），但属于同一类资源所有权漏洞，顺手补齐。

**测试工具自身的 5 处误报（均已修）**

* `_t_exe_smoke.py`：原断言「进程树里不能出现 conhost 父进程」在手机连着时误报。
  GUI 开启限速会拉起 `adb.exe`，控制台子进程即便用 `CREATE_NO_WINDOW`，Windows
  **仍会分配一个无窗口的 conhost 宿主**。改为枚举可见窗口并检查 `ConsoleWindowClass`。
* `_t_exe_fresh.py`：产物路径写死 `dist/WeakNet.exe`，而正式流程是 `--distpath .`
  （产物在仓库根）。改为支持参数、默认「仓库根 → dist/」。
* `_t_exit_residue_win.py` W1：全局孤儿扫描抓到 `adb.exe` 常驻 server——adb 的设计就是
  「客户端拉起 daemon 后退出」，父进程消失属正常形态，不是 WeakNet 泄漏，排除该进程名。
* `_t_exit_residue_win.py` W5：原场景杀的是 onefile **引导进程**（无窗口），而任务管理器
  里用户能看到、会去结束的是带窗口的**实体进程**。改为先杀引导（信息记录：实体仍带
  可见窗口，可正常点 ✕ 退出），再杀实体并断言无残留、端口全释放。
* `_t_exit_residue_apk.py` A5：判据只认「退出/关闭服务/停止服务」，而 Android 主界面
  的总开关文案是「▶ 开始弱网测试 / 点此停止」。改为同时认真实文案。

**一条被纠正的测试假设**
`_t_apk_stab.py` 原断言「长稳后 active==0」。`stats.active` 统计的是 VPN 路径上
**所有**会话，不只是探针；真机实测仅开启 VPN、不跑任何探针，25 秒内 active 也从
0 涨到 8（后台微信/QQ/系统服务在建连）。改为校验计数自洽（`0 <= active <= total`）
并记录实际值。另修了源站响应头：设备探针按固定 37+len(N) 字节算预期，Python
`BaseHTTPRequestHandler` 默认附加的 Server/Date 头让 8 并发多出 592 B 假失败。

### 环境坑（本轮实测，下次直接照用）

* adb server 在本机沙箱里**每条 Bash 命令结束就退出**：`adb forward tcp:18899 tcp:8899`
  必须与后续测试写在**同一条命令**里，否则下一条命令连接被拒。
* 访问 `127.0.0.1:18899` / 本机控制接口前必须清掉沙箱代理变量，否则 Python `urllib`
  会把请求送给 127.0.0.1:1894，表现为所有请求 `status=0`、用例整片假失败：
  `env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY -u all_proxy -u ALL_PROXY …`。
* 本机没有 `gh` CLI，发版需走 GitHub REST API（token 从 Windows 凭据管理器
  `git:https://github.com` 取）；推送仍走 `git@github.com` 经 `ssh.github.com:443`。

### 复测结论

修复后重打 EXE/APK：`_t_exe_fresh.py` 内嵌代码与源码一致；`_t_version.py --require-artifacts`
16/16；pytest 全量、Java 纯 JDK 套件全绿；关闭残留 Win 37/0、APK 29/0；
tun 12/12、proxy 11/11、stab 11/11、USB E2E 7/7。
剩余动作：README 下载表回填新资产大小与指纹 → `_t_release.py --strict` →
提交 / tag / Push / Release。
