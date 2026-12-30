# WeakNet — 弱网环境模拟测试工具

把设备流量接管到本地通道，按场景施加**带宽限速、延迟抖动、丢包卡顿、随机断连、黑洞超时、DNS 故障、周期断网**等网络损伤，用来验证 App 在真实弱网下的表现。

<p align="center">
  <img src="assets/demo.gif" alt="WeakNet 演示：选场景 → 开始弱网测试 → 实时生效" width="360">
</p>

<p align="center">
  <sub>选一个场景 → 点「开始弱网测试」→ 全机流量立刻被接管。gif 为 Android 真机实录。</sub>
</p>

> **30 秒复现一个弱网 Bug**：App 只在 WiFi 下正常、切到 4G 就转圈？选中「4G 弱网」或「弱 Wi-Fi」并点开始，
> 不用改代码、不用装抓包工具，整台手机立刻进入该网络环境。限速、延迟、丢包参数实时可调，停止后网络瞬间恢复。
> Windows EXE 与 Android App 操作一致；也能给**没装 App 的手机**做弱网（见[USB 手机弱网](#usb-手机弱网手机免装-app)）。

**v1.1.33** · Windows（EXE） · Android 7.0+ · [下载最新版](https://github.com/45944831/weaknet/releases/latest)

> **v1.1.33**：功能对齐与可靠性版（build 143，`spec_hash=b0f99da1`，相对 v1.1.32 的 `845ce9cf` 有规格变化：闭环触发指标由 3 项扩到 5 项，新增 `jitter_ms` 与 `throughput_kbps`）。双端闭环触发同步支持 5 项指标；双端新增配置模板导入导出（schema=1 互通，导入为本机新建副本、不覆盖已有项、悬空引用零写入）与实时曲线 SVG 导出（Android 另补 RTT 曲线），Android 报告补齐 Markdown/HTML/CSV 与闭环触发时间线，双端停止态草稿重启可恢复；规则面板补完整参数只读视图，Windows TUN 按域名规则覆盖 UDP/QUIC 包层；修复 Android 推送对端丢 PIN 与跨端 trigger 契约两处差异（跨语言对拍已知差异清零）；PC 侧 USB 插回后台自动尝试还原，物理拔线不覆盖的边界不变（界面常驻拔线警告）。以重打后的 EXE/APK 完成 artifact 层 6/6、Java 40 套 + 跨语言对拍 18 项 0 差异、全量 pytest 2014 通过、真机 D-A 7/7（含双机 13/13）与 D-B 5 通过 + 2 显式跳过。弱网开启/控制**未增加任何访问码或鉴权**，局域网共享的既有便利机制保持不变。
>
> 历次版本的变更说明与实测数据见 [Releases](https://github.com/45944831/weaknet/releases) 与[验证记录](docs/verification.md)。

## 功能

| 能力 | 说明 |
|---|---|
| **17 支内置场景** | 常规 / 弱网 / 极端三组，覆盖 4G、5G、弱 Wi-Fi、卫星、高丢包、高延迟、断连、黑洞、DNS 故障等 |
| **20 项参数可调** | 上下行带宽、延迟、抖动、长尾抖动、丢包、上行/下行丢包、丢包突发、丢包间隔、乱序率/深度、卡顿、断连、黑洞、DNS 故障、拒连、周期断网等，可存成自定义场景 |
| **时间轴组合 + 闭环触发** | 把多支场景按顺序排成一条，可循环；也可设「RTT / 丢包次数 / 故障次数 / 抖动 / 下行吞吐」阈值，达到就自动跳下一段或停下 |
| **接管范围** | 全部接管 / 仅接管指定项 / 排除指定项（Windows 按进程名，Android 按包名） |
| **一键接管与还原** | Windows 自动改系统代理并在退出时还原；Android 一个开关接管整机，停止即刻恢复 |
| **整机接管 TUN（Windows，可选）** | 以管理员 + WinDivert 驱动按 IPv4 IP 包接管 TCP/UDP/ICMP（含 QUIC）；`--tun` / GUI 按钮 / `/api/tun` 开关，不开也照常用代理模式，不增加鉴权步骤 |
| **按域名规则（Windows，高级）** | 对指定主机/端口施加不同参数与连接级故障（指定状态码 / RST / 挂起 / 慢响应），默认空规则零行为变化；整机接管按 DNS 解析生效；GUI「诊断区 → 按域名规则」或 `/api/rules` |
| **实时速率曲线** | GUI「诊断区 → 实时曲线」看最近 30 秒上下行，与顶栏同源；条件采样、窗口关着零开销 |
| **USB 手机弱网** | 手机不装 App，通过 `adb reverse` + 系统代理给 USB 连接的手机施加弱网 |
| **环境共享** | 同一局域网互推场景与组合，对方不用手抄参数 |
| **报告与诊断工具** | 录制/回放、HAR 瀑布、SVG 曲线、A/B 对比、事件时间线（含甘特图）、断言式验收、网络画像反推；双端报告可导出 Markdown/HTML/CSV，双端均支持配置模板导入导出与实时曲线 SVG（导出前请先停止弱网，未停止直接退出会丢会话） |
| **CI / 自动化集成** | 断言验收输出 JUnit XML / JSON、Python SDK（`wn_client.py`）、API 契约导出（`wn_api.py`），无鉴权、标准库 |
| **多语言基础** | 术语表单一真源 `i18n/glossary.json`，`WEAKNET_LANG=en` 可切换核心界面英文（默认中文恒等，缺词回退） |
| **新版本提示** | 后台查 GitHub 最新 Release，有新版时顶栏版本号变红，点击直达下载页 |

两端共用同一套场景、参数与文案规格（`spec/spec.json` 是**数据规格**唯一真源；API 路由/状态码由两端控制层实现并通过 `tests/_t_api_parity.py` 校验一致性），Windows ↔ Android 结果可直接对照。

> **覆盖范围**：Windows / USB 默认走 HTTP 代理，只影响遵循系统代理的 HTTP/HTTPS 流量 —— UDP、QUIC（HTTP/3）、ICMP 与 IPv6 不经过隧道。Windows 另可选**整机接管 TUN**（管理员 + WinDivert 驱动），按 IPv4 包接管 TCP/UDP/ICMP（含 QUIC），IPv6 仍不接管；开启后代理解层自动直通。Android 走 TUN 用户态转发，接管 IPv4 的 TCP 与 UDP（含 QUIC）；IPv6 不进入隧道（系统会阻断该族出站）。**桌面端仅提供 Windows 版**，暂无 macOS / Linux 客户端；IPv6 双端隧道与 macOS/Linux 桌面端因缺少可验收的真机/目标 OS 环境而有意暂不做。差异见 [docs/precision.md](docs/precision.md)。

## 下载

> 源码仓库不含 EXE / APK 产物：二者由本机构建 / 发布流程生成，已加入 `.gitignore` 不入库。
> 请从下方 Releases 链接下载，不要指望 clone 仓库后直接拿到二进制。

| 文件 | 平台 | 大小 | SHA-256（前 16 位，发布资产） |
|---|---|---|---|
| [`WeakNet.exe`](https://github.com/45944831/weaknet/releases/download/v1.1.33/WeakNet.exe) | Windows GUI，免装 Python，无 DOS 黑框 | 10.42 MB | `a6ff7225e3292b6e` |
| [`WeakNet.apk`](https://github.com/45944831/weaknet/releases/download/v1.1.33/WeakNet.apk) | Android 7.0+ | 273 KB | `187e70875fa2d9e4` |

> 上表是 **Releases v1.1.33 发布资产**的指纹，由 `tests/_t_release.py --strict` 从 Release API
> 取回字节数与 SHA-256 逐项比对。发布资产即本次本机构建并过了产物层的同一份文件，字节一致
> （每次重打都会变，见 [验证记录](docs/verification.md)）。校验下载完整性时只与 Release 页
> 公布的值比对，不要拿后来重打的值套发布资产。

发布页：<https://github.com/45944831/weaknet/releases/latest>

<details>
<summary>完整 SHA-256</summary>

```text
a6ff7225e3292b6e9c69664308e2f2b04933bcf5eabb5a616639116e6cd367ef  WeakNet.exe
187e70875fa2d9e4eb574dd69d8628a6b757611859bb9c1b8708ee3594a32b16  WeakNet.apk
```

以上两项是 Releases v1.1.33 **发布资产**的完整指纹，即本轮重打并上传的同一份文件。

</details>

> GitHub 下载慢时可在链接前加 `https://ghfast.top/` 走镜像，例如
> `https://ghfast.top/https://github.com/45944831/weaknet/releases/download/v1.1.33/WeakNet.exe`。

## 快速开始

### Windows

1. 双击 `WeakNet.exe` 打开界面
2. 点 **「一键接管本机流量」** 写入系统代理（不点也行：开启限速时若本机还没接管，会弹窗问一次是否一键接管）
3. 选择场景（只是选中，不会开始限速）
4. 点 **「▶ 开启限速」** 开始；点 **「⏹ 停止限速（恢复直连）」** 恢复直连
5. 退出程序会自动解除系统代理

也可以从源码运行（Python 3.8+，GUI 需 tkinter）：

```bash
python weaknet_gui.py     # GUI
python weaknet.py         # 无界面引擎：代理 8888 / 控制接口 8899
```

### Android

1. 安装 `WeakNet.apk`（允许未知来源）
2. 点 **「▶ 开始弱网测试」**，首次按系统提示允许 VPN
3. 需要只测某些 App 时点 **「指定程序…」** 勾选
4. 点 **「⏹ 停止弱网测试」** 断开接管，网络立即恢复

### USB 手机弱网（手机免装 App）

1. 手机打开「开发者选项 → USB 调试」，插线并允许调试
2. 界面右栏 **「📱 USB 手机弱网」→ 刷新设备 → 连接手机**
3. 选择场景，点 **「▶ 开启限速」**
4. 测完点 **「断开」** 或退出程序，都会还原手机；直接拔线也有守护进程自动清理

> 这条路径走系统 HTTP 代理，只影响按系统代理走的 App；要整机接管请用 APK。
> Android 13+ 的部分国产 ROM 会拒绝 adb 改全局设置，界面会给出替代途径，详见[使用说明](docs/guide.md#手机usb-弱网免装-apk)。

## 内置场景

| 分组 | 场景 |
|---|---|
| 常规 | 直连（不限制）、Wi-Fi 良好、4G LTE、5G（良好覆盖） |
| 弱网 | 4G 弱网（边缘/室内）、5G 弱覆盖（室内/边缘）、弱 Wi-Fi（隔墙/远端）、网络拥塞、卫星链路（高延迟）、高丢包（30% 丢包）、高延迟（RTT 800ms） |
| 极端 | 高铁 / 地铁（高速移动）、电梯 / 地下室（信号极差）、频繁断连（网络切换）、黑洞（请求无响应）、DNS 故障（无法解析域名）、完全断网（立即拒连） |

场景可查看参数摘要与适用症状，也能以此为底子另存为自定义场景。参数行为、组合编排与界面细节见[使用说明](docs/guide.md)。

## 工作原理

- **Windows**：`weaknet.py` 是一个 `asyncio` 本地 HTTP/HTTPS 代理。双向令牌桶全局共享带宽，延迟、抖动、丢包、断连、黑洞、DNS 故障与周期断网都在转发链路上注入；接管系统代理通过注册表 + `InternetSetOptionW` 完成，退出自动还原。
  - 接管时会临时摘掉「自动配置脚本（PAC）」和「自动检测设置」。Windows 的解析顺序是 PAC → WPAD → 静态代理，不摘掉这两项的话，写进去的代理地址会被直接忽略（企业网里很常见）。退出时按原值还原，且只还原仍是我们写的那部分。
- **Android**：`VpnService` 建立 tun 接口，用户态 TCP 状态机解析并转发 IPv4 / TCP / UDP，限速统一收敛到 `vpn.write` 一个出口，保证整机共享带宽不叠加。仅接管 IPv4。
- **USB 手机弱网**：`adb reverse` 把手机的 `localhost:8888` 映射到电脑代理端口，再 `settings put global http_proxy` 指向它；连接时在手机侧装一个端口守护，**USB 仍连接但反向端口消失**时几秒内自动清掉代理。物理拔线不在守护范围内（真机实测守护随 adb 会话被系统结束，手机会保留代理而断网）——拔线前请先点「断开」；已拔线则插回 USB 后电脑侧后台会自动尝试还原，也可点「断开」或手动清空代理。

## 构建与测试

Python 依赖见 [`requirements.txt`](requirements.txt)：运行时只用标准库（该文件不含任何要装的包）；
测试与静态检查的依赖在 [`requirements-dev.txt`](requirements-dev.txt)（pytest / pytest-cov / ruff），
py-spy / PyInstaller / Pillow 是按需安装的可选工具。

```bash
# Android（JDK 8+、Android SDK）
cd android && bash build.sh

# Windows EXE（Python 3.8+、PyInstaller）
# --add-data 必须带上 spec/spec.json，否则打出的 EXE 启动即报「规格文件读取失败」。
# 分隔符按平台写：Windows 用分号 "spec/spec.json;spec"，Linux/macOS 用冒号 "spec/spec.json:spec"。
python -m PyInstaller --onefile --windowed --clean --noconfirm --name WeakNet \
  --icon assets/weaknet.ico --add-data "spec/spec.json;spec" \
  --distpath . --workpath _build_gui --specpath . weaknet_gui.py

# 正式发版请用 _build_gui/WeakNet.spec（已含 spec 收集与版本资源），见 docs/build.md
python -m PyInstaller --clean --noconfirm --distpath . --workpath _build_gui _build_gui/WeakNet.spec

# 回归（先 pip install -r requirements-dev.txt）
python -m pytest
python -m pytest -m perf              # 性能门禁：同机指纹 + 相对基线
python -m pytest -m device            # 需先设置 ANDROID_SERIAL

# 分层全量门禁（pytest 只是其中一层，不等于全量）
python tools/check_all.py --list                       # 打印全部分层与命令
python tools/check_all.py                              # 本地确定性全门禁（默认）
python tools/check_all.py --layer local,java,artifact  # 加 Java 单测与产物层（需 JDK/已重打）
```

「全量」是分层的（local / java / artifact / mutation / perf / release / device），每层的条件与跳过语义见
[测试入口](docs/testing.md#全量的统一口径先读这一节)与[参与贡献](CONTRIBUTING.md#全量是分层的不是一句-pytest)；
产物层要重打 EXE、Java 层要 JDK+android.jar、线上层要 token、真机层要设备，它们不在 pytest 里，别把默认套件当全部。

性能门禁默认**只比较不写入**：同机指纹才判定（warn 5% / fail 15%，每项 7 次取中位数与 p95），
确认要换基线时才置 `WN_PERF_UPDATE_BASELINE=1`。依赖、版本号约束、签名口令与测试夹具说明见
[构建与测试](docs/build.md)，弱网参数能信到什么程度（含实测偏差表）见[精度声明](docs/precision.md)。

<details>
<summary>性能采样与 iperf3 外部真值（工具用法）</summary>

```bash
# 采样（py-spy，约 5% 开销，可直接 attach EXE）
python tools/perf_profile.py record -d 30 -o perf-flame.svg
python tools/perf_profile.py top
python tools/perf_profile.py dump            # 卡死时看调用栈

# 外部真值（结果与 JSON 归档在 tests/perf/archive/）
python tools/perf_iperf.py --quick                        # 链路自检：服务端 / 隧道 / 引擎
python tools/perf_iperf.py                                # 8 场景 × 7 次 × 20s，正式外部真值
python tools/perf_iperf.py --curve                        # 带宽偏差曲线（6 档）
python tools/perf_iperf.py --curve-latency --curve-loss   # 高延迟×低带宽 + 丢包×带宽曲线
python tools/perf_coldstart.py                            # -X importtime 冷启动导入归因
python tools/perf_exe_measure.py --exe <exe> --runs 5     # EXE 冷启动就绪时间 + 进程树 RSS

# 慢回调清单：把事件循环里阻塞超过 50 ms 的同步回调列成表
WN_SLOW_CB_MS=50 python tools/perf_profile.py record --source --slow-cb 50 -d 30
```

> **外部真值的主口径是接收端**（iperf3 的 `sum_received`），不是客户端本地的 `sum_sent`：
> 多流共享瓶颈时后者会系统性少计最多 36%，拿它当限速精度结论会造出假缺陷。口径由
> `tests/perf/test_iperf_extract.py` 锁死，详见 [精度声明 §4.2](docs/precision.md)。
>
> **采集质量自证**：每轮记 `cpu_busy_pct` / `engine_kbps`，归档给出 `cv_pct` /
> `suspect_rounds` / `quality.usable`。**`cv_pct > 5` 时禁止引用中位数** ——「稳定 7946」与
> 「双峰 2459/7946」的中位数与 p95 完全相同，只有变异系数能区分。详见
> [精度声明 §4.5](docs/precision.md)。

</details>

## 目录结构

```text
weaknet/
├── weaknet.py          门面：re-export 全部旧符号 + __main__（业务块已全部下沉）
├── wn_conf.py          规格常量底座（spec.json 载入结果，零依赖）
├── wn_base.py          Win32 底座 + 日志落盘（平台开关 / ctypes / 时钟，零依赖）
├── wn_spec.py          规格判定（LossState / 丢包与限速判定 / 组合文档串 / 直通档）
├── wn_state.py         全局状态 G（50 个类属性做单例容器）
├── wn_proc.py          进程名反查（Win32 连接表 → PID → exe 名）
├── wn_scope.py         接管范围 + 事件环（log_event / nap）
├── wn_preset.py        组合 / 预设存储与文档串
├── wn_data.py          数据面（令牌桶 / 延迟线 / 双向管道 / 隧道）
├── wn_http.py          转发目标校验 + HTTP 中继
├── wn_http_codec.py    HTTP 协议层（请求改写 / 头解析 / 响应成帧）
├── wn_metrics.py       写出阶段指标
├── wn_session.py       会话统计与封账快照
├── wn_store.py         原子存储与跨进程事务锁
├── wn_notes.py         文案与时长格式
├── wn_ports.py         端口探测 + 本机 IP 探测
├── wn_sysproxy.py      系统代理接管（注册表事务 / 残留还原 / 接管锁）
├── wn_ctrl_http.py     控制口 HTTP 编解码与来源校验
├── wn_loops.py         后台循环（抖动 / 空闲连接回收）
├── wn_proxy.py         代理入口（CONNECT 隧道 + 普通 HTTP 转发）
├── wn_rules.py         按目标主机/端口规则与连接级故障（/api/rules，Windows-only opt-in）
├── wn_tun.py           Windows 整机接管（WinDivert 包层损伤 / DNS 反查域名的规则匹配）
├── wn_netutil.py       网络工具（TCP_NODELAY / GC / 端口顺延）
├── wn_identity.py      设置与身份（用户名 / PIN / 分享节流）
├── wn_snapshot.py      状态快照（GUI /api/status 同源）
├── wn_ctrl.py          运行时控制（场景 / 组合 / 限速 / 重启）
├── wn_share.py         局域网共享与发现
├── wn_ctrl_api.py      控制口路由（_route + _h_* 处理函数）
├── wn_serve.py         入口 serve / main（CLI）
├── wn_config_tpl.py    配置模板导出/导入根模块真源（GUI 与 tools/wn_config.py 共用）
├── wn_client.py        CI/脚本用 Python SDK（无鉴权、标准库）
├── weaknet_gui.py      Windows GUI 主窗口（tkinter）与 App 多继承装配
├── gui/                GUI 视图层包：各面板 Mixin + 主题/文本/视图模型/快捷键/帧统计
│                       （面板 actionbar·chart·comboeditor·configtpl·header·leftcol·notes·
│                        presets·rules·scope·share·usb；底座 theme·text·state·keys·perf）
├── usb_phone.py        USB 手机弱网（adb reverse / 系统代理 / 拔线守护）
├── usb_transport.py    USB 传输层（adb 定位与调用）
├── usb_journal.py      USB 接管记录（owner 记录）
├── usb_autorestore.py  PC 侧插回自动尝试还原（后台轮询 + 归属铁律，不覆盖物理拔线边界）
├── report_gen.py       测试报告生成（纯函数：状态快照 → Markdown / HTML / CSV）
├── text_layout.py      Android 文案排版纯函数（与 Java NoteWrapTest 双端金样对拍）
├── i18n_runtime.py     多语言运行时（读 i18n/glossary.json，缺词回退中文）
├── update_check.py     GitHub 新版本检查（后台线程 + 跳转域名白名单）
├── version.py          版本号唯一真值（VERSION / BUILD）
├── product_manifest.py 产品输入清单（构建指纹）
├── spec/spec.json      数据规格（参数 / 场景 / 组合规则）唯一真源；界面文案不在此列
├── i18n/glossary.json  多语言术语表（英文界面单一真源）
├── tests/              pytest 用例（test_*.py）+ 历史回归脚本（_t_*.py）
├── tools/              性能采样、iperf3 真值、冷启动、限速校验服务端等工具脚本
├── packaging/          正式打包用 PyInstaller spec（入库）
├── assets/             图标与演示 GIF
├── LICENSE             MIT 许可证文本
└── android/            Java 源码、资源、build.sh（WeakNet.apk 产物不入库）
```

## 验证与已知限制

**能自动判定的**（`python -m pytest`，不需要真机 / iperf3）：纯逻辑单测（参数夹取、spec 规则、
场景与组合、名字限长、更新检查）；从 GUI 抽出的可注入层 `gui/text` / `gui/state` / `gui/perf`
不创建 Tk 窗口、不需要显示器，可直接喂构造状态；`report_gen.build()` 只读快照、不碰 GUI；
跨端规格（`_t_spec_parity.py`）与版本一致性（`_t_version.py`）通过 `tests/test_golden_scripts.py`
登记后在离线环境执行。`integration` 用例起本机真实 socket，但仍在单机内。

> **API 契约的覆盖范围**：`python tests/_t_api_parity.py` 默认只跑 Windows 侧（进程内隔离服务，
> 无需设备）；Android-only 8 项（`/api/float` 读取、`/api/config/template` 配置模板、旧控制口别名 404 等）只在传
> `--android` 时执行。Android 侧契约需在真机连接后先 `adb forward tcp:18899 tcp:8899`，
> 再本地运行 `python tests/_t_api_parity.py --android http://127.0.0.1:18899`；CI 不覆盖 Android-only 项。

**仍需真机 / 外部工具**（默认不跑，`pytest -m device`）：TUN 逐字节转发、限速精度
（iperf3 外部真值）、adb 写全局代理与部分 ROM 的拒绝路径。这些没有可注入替身，CI 绿灯
不能替代真机回归，也不代表限速精度已达标。

当前版本（v1.1.33）实测：pytest 全量 **2014 通过 / 2 跳过 / 24 选测跳过**、覆盖率 **94.41%**（门槛 94）；
Java 纯 JDK **40 套**全过（含 JaCoCo 覆盖率下限与跨语言黄金样本对拍 **18 项 / 0 已知差异**）；版本一致性 **18/18**（含产物新鲜度）、期望来源 **145 模块 / 4792 断言 / 23 镜像**、
双端规格 **26/0**、API 契约 Win **13/0** + Android 真机 **18/0**、artifact 层 **6/6**、release 离线 **14/0**、
变异 **153/164 = 93.3%**（2026-12-30 复跑，无效 0）。真机实测 D-A `device --dual-serial` **7/7**（含双机联调 **13/13**）、
D-B `device` **5 通过 / 0 失败 / 2 显式跳过**（TUN 因 ROM 缺 `nc` 返回 77，不算覆盖）。历史实测与发布资产指纹见[验证记录](docs/verification.md)。

已知限制：

- Android 首次使用需在系统弹窗允许 VPN，无法绕过；悬浮窗权限需手动授予一次
- USB 手机弱网依赖 adb 写全局设置，部分 ROM 会拒绝（报 `WRITE_SECURE_SETTINGS`），可改用 APK 或手动 Wi-Fi 代理
- USB 路径只影响走系统 HTTP 代理的 App，直连 socket 或自带代理的 App 不受影响
- Android 仅接管 IPv4 TCP/UDP；IPv6 **不经过 WeakNet**、不会施加弱网。按 `VpnService` 的规定，某个地址族没有任何地址/路由/DNS 时系统会**阻断该族出站**——我们只加了 IPv4，所以纳管 App 的 IPv6 会被确定性阻断（IPv6-only 环境会无法联网），需要时请关闭 VPN 或改用 IPv4 网络；分片的 IP 包会被丢弃
- 低带宽 + 高延迟档位的实测吞吐可能高于设定值，判读时请比较「开场景前后」而不是「实测 vs 设定」
- EXE 为 PyInstaller 单文件，首次启动需解压临时文件，稍慢属正常
- APK 声明 `QUERY_ALL_PACKAGES` 是为了列出可接管的 App（Android 11+ 包可见性限制）。若计划上架 Google Play，需改用 `<queries>` 精确声明并申报用途；自发布 APK 不受影响

## 平台要求

- **Windows**：**Windows 10 及以上（64 位）**。EXE 由 PyInstaller 打包并内置 Python 3.10 运行时；Windows 7 / 8 不在支持范围（Python 3.9+ 与打包运行时均已停止支持）。
- **Android**：**Android 7.0（API 24）及以上**。APK 为纯 Java 实现、不含原生 `.so`，arm64-v8a / armeabi-v7a / x86_64 设备均可直接安装。
- **EXE 未做代码签名**：首次运行可能被 SmartScreen 提示「Windows 已保护你的电脑」，点「更多信息 → 仍要运行」即可；请用 Release 页公布的 SHA-256 校验完整性。

## 许可证

[MIT](LICENSE)

## 文档

- [使用说明](docs/guide.md)：Windows / Android / USB 全功能操作、17 支场景与 20 项参数说明
- [控制接口](docs/api.md)：控制口访问规则、端点清单与双端差异
- [参与贡献](CONTRIBUTING.md)：产品红线、本地门禁、PR 与 issue 约定
- [更新记录](CHANGELOG.md)：当前版本与最近发行版的用户可见变化
- [构建与测试](docs/build.md)：两端构建、版本号约束、pytest 回归
- [精度声明](docs/precision.md)：模拟层次、各参数真实语义、已知偏差与校准方法
- [验证记录](docs/verification.md)：v1.1.0 – v1.1.33 与未发布段实测、已修缺陷
- [测试入口](docs/testing.md)：分层测试怎么跑、真机脚本选哪个、历史脚本约定
- [引擎架构与职责地图](docs/architecture.md)：29 个引擎模块 / 31 个职责块的边界、依赖方向、模块别名，以及拆分要付的门禁与打桩成本
- [操作序列矩阵](docs/op-matrix.md)：12 个有副作用操作的共享资源与两两组合结论
- [资源所有权四问](docs/ownership.md)：系统代理 / ADB 映射 / TUN 路由 / 监听端口的所有权判定
- [平台默认值清单](docs/platform-defaults.md)：Android SDK / HTTP / DNS 不显式设置时的真实默认值，以及被默认值坑到的 9 处
- [测试期望的来源](docs/test-truth.md)：全绿 ≠ 正确 —— 哪些期望是从实现抄来的，以及每条期望由谁保证
- [变异测试](docs/mutation.md)：把实现改坏 164 次，最近一次抓住 153 次（93.3%）；剩下 11 个为什么可以放过
- [崩溃一致性](docs/crash.md)：进程在写注册表途中被杀，原配置会不会永久丢失

问题与建议请提 [Issue](https://github.com/45944831/weaknet/issues)。
