# 验证记录 · v1.1.20（含 14 轮后续）

> 本文件是 [`docs/verification.md`](../verification.md) 的历史归档，按版本段原样迁出，未删改正文。
> 涵盖：v1.1.20 本体与「后续」第一至第十四轮。返回[验证记录索引](../verification.md)。

---

## v1.1.20 后续（第十四轮）· 2026-11-27 变异测试与崩溃注入

前十三轮有一个共同前提：**证据都在仓库内、都是单次操作、都由被测代码自己产出**。
这一轮补它的两个反面：测试本身会不会红（变异测试）、进程在两次写之间消失会怎样
（崩溃注入）。

### ① 变异测试：把实现改坏，测试抓不抓得住

`tests/_t_mutation.py`，零依赖（不需要 mutmut），`ast` + `tokenize` 在 16 个纯函数
里生成单点变异（比较符 / `and`·`or` / `not` / 整数 ±1 / 布尔 / 四则），临时树里
替换 `weaknet.py` 后跑对应测试文件。99 个抽样变异体，单轮 4 分钟。

| 轮次 | 得分 | 幸存 | 结论 |
|---|---|---|---|
| 首轮 | 58.6% | 41 | 9 个等价变异、**32 个真缺口** |
| 次轮 | 81.8% | 18 | 补断言与跑测试并行，数据受污染，不作数 |
| 第三轮（干净） | **89.9%** | 10 | 全部为已判定等价变异，有效得分 89/89 |

32 个缺口里最值得记的三条：

* **令牌刚好够用时仍睡 1ms**（`remain <= 0` 改成 `<`）：这是「take == remain」的
  最常见路径，不是边角；2G 档位下每条连接每秒多几十次无谓调度。
* **正延迟走零延迟快路径**（`delay <= 0` 改成 `<= 1`、入队到期时间 `+` 改 `-`）：
  三个变异体全存活，因为**没有任何用例量过「正延迟到底等了多久」**。
* **100 Continue 当最终响应**（`100 <= status` 改成 `<`）：`Expect: 100-continue`
  的客户端等正文、代理等下一个请求，双向挂死。

还查出探针自己的一个缺陷：为省时间用 `-k` 按测试名收窄，新补的
`test_rewrite_origin_defaults_to_keepalive` 因名字不含关键字**根本没执行**，
于是「补了断言仍然 SURVIVED」。改成按文件收窄，单轮 2 分钟涨到 4 分钟换「不漏跑」。
教训与崩溃探针的 `--legacy` 一致：**探针自己也会说谎，改完探针必须拿已知会红的
变异体验证它真的会红。**

10 个等价变异逐条给了理由（`split(maxsplit=1)` 只取 `[0]`/`[1]`、非 `cl` 模式的
长度字段调用方不读、`i >= 0` 时状态行不可能匹配逐跳头名等），写在
`docs/mutation.md`，避免下次换人再怀疑一遍。

### ② 崩溃注入：写注册表途中被杀

`tests/_probe_crash.py` + `tests/_crash_child.py`：子进程用写穿式假注册表，
在第 N 次写之后直接 `os._exit(9)`，父进程再起一个新进程走启动恢复路径，
逐字段比对注册表。20 个场景覆盖失败注入 ×5、PAC 删除被拒、接管中崩溃 ×5、
还原中崩溃 ×5、回滚中崩溃、记账落盘失败、另一实例存活、记账丢失。

`--legacy` 负对照（换回「全字段匹配才还原」的老逻辑）：**20 个场景 10 个 FAIL**，
说明探针不是空跑。查出并修了三个问题：

| 级别 | 问题 | 后果 |
|---|---|---|
| P0 | 部分接管后被强杀，老逻辑「全字段匹配才还原」不成立 → 删掉记账、一个字段都不还原 | `ProxyEnable=1` + 指向死端口，**整机断网**，且记录已删，再启动也救不回来 |
| P1 | 恢复时用**本次启动端口**探测，而不是记账里的端口 | 上次跑 8899 且仍存活、这次默认 8888 时，会把活实例的代理配置当残留还原掉，界面显示未接管、弱网实际已失效 |
| P2 | 锁文件只删「pid == 自己」的 | 强杀留下的死 pid 锁永久残留（不拦下次接管，但属明确残留） |
| P2 | 建 `adb reverse` 映射与写接管记录之间有窗口（Android 侧） | 窗口内被杀 → 映射留在 adb server、磁盘无记录，残留检测看不见，成孤儿 |

修复后的判定改成「逐字段判归属」：仍等于我们写入值的才还原；代理地址已易主则
路由三字段（开关 / PAC / 自动检测）一个都不动；端口用记录里的端口探测。
20 个场景全 PASS。孤儿映射改为「记录先于动作」：先写 `pending` 记录再建映射，
失败路径用 `_restore_record` 退回上一次的记录，`disconnect()` 对 pending 也撤
映射，记录写不进去则中止接管（`docs/ownership.md` O5，5 条用例）。

### 收尾：三处小修（同日）

- **孤儿反向映射（P2）**：见上表最后一行。`usb_phone.connect` 改为「先写
  `pending` 记录 → 建映射 → 升级为正式记录」，失败路径用 `_restore_record`
  退回上一次记录，`disconnect()` 对 pending 也撤映射；记录写不进去则中止接管。
  5 条假 adb 用例（`tests/test_unit_usb_takeover.py`）。
- **`Pipe.java` 注释乱码**：v1.1.17（`c09ce68`）引入的双重编码，5 行注释里的中文
  变成 `æ¡¶å®¹é`。已恢复；`git diff` 恰好 5 增 5 删，未动任何代码。
- **`docs/precision.md` §4.6 过期标题**：标题仍写「两端不一致（未修，需产品决策）」，
  正文与代码（`Pipe.Bucket.BURST_SEC = 0.25`、`cap() = rate × BURST_SEC`）早已
  对齐。改为「两端已对齐（2026-11-14）」，保留对齐前的 +24% / +98% 作历史对照。

### 边界用例：把「已知限制」也钉住（同日）

三条明确不修 / 做不到的边界，之前只在文档里写着。补上 characterization 用例后，
它们从「口头承诺」变成「改坏了会红」：

- `test_stopped_draft_is_memory_only_across_restart`（W12）：草稿不进 settings、
  冷启动后 `pending_profile` 为空；设置本身仍保留。
- `test_takeover_never_writes_connections_blob`：接管 / 还原前后
  `Connections\DefaultConnectionSettings` 逐字节不变，且不在 `SYSPROXY_REGS`。
- `test_lost_record_falls_back_to_disable_only`：记账丢失后还原阶段只写
  `ProxyEnable=0`，原 `ProxyServer` / `ProxyOverride` / PAC / 自动检测不猜、不还原。

这三条不是「证明功能正确」，而是**证明边界没有悄悄移动**：任何一条变红都意味着
行为变了，必须同步文档、迁移方案或 KNOWN 标记。

### 本轮回归

pytest 收集 563 项 / 562 通过 / 1 失败 —— 仅 `test_golden_script[version]` 的
C5/C6（EXE/APK 产物比源码旧，按约定本轮不重打产物）；`ruff check` 全绿；
`_t_expect` 34 模块 1181 条断言全登记；崩溃探针 20/20 PASS；变异 89/99。

### 仍未覆盖

变异测试只覆盖 16 个纯函数，asyncio 转发主循环 / GUI / 注册表接管 / Android 侧
没有变异体；崩溃注入只覆盖系统代理这一条外部写路径（USB 反向映射的崩溃窗口
改用假 adb 单测覆盖，不在探针里；adb 转发未做）。两者都写进了 `docs/mutation.md`
与 `docs/crash.md` 的「局限」。

## v1.1.20 后续（第十三轮）· 2026-11-27 测试期望独立推导（第五件）

前四件分别看操作序列、资源所有权、平台默认值、发布数字。这一件不看代码，
看**测试自己凭什么算对**。

起因是第八轮复盘里最刺眼的一条：`scene_sequence` 把 `A→B→A` 去重成 `A→B`，
而测试里写着 `assert seq == ["A", "B"]` —— 实现是怎么做的，期望就怎么写的，
所以它一直是绿的。测试全绿只能证明「实现与期望一致」，不能证明「实现是对的」。

**盘出来的结果**（34 个 pytest 模块、1071 条断言）：

| 类 | 规模 | 典型 | 能发现「值错了」吗 |
|---|---|---|---|
| 常量镜像 | 17 组 | `body["spec_hash"] == W.SPEC_HASH` | 不能；靠锚点用例负责 |
| 公式镜像 | 1 组 | `step_seconds(x) == STEP_MAX_MINUTES * 60 + ...` | **不能，且没有锚点** |
| 恒真断言 | 0 条 | `assert x == x` | 不能 |
| 文案快照 | 292 处（27%） | `assert "下行延迟" in text` | 不适用（措辞契约） |
| 现状契约 | 1 处 | `drains == 3`（每块都 drain） | 不能；有 A/B 实测背书 |

17 组常量镜像逐组登记了「这个值本身谁保证」：管线回显 5 组、规格真值 6 组、
跨端对拍 3 组、产品决策 / 不变量 3 组。没有一组是「实现就是这么写的」。

**真修的一处**：`test_unit_profile.py::test_step_duration_helpers` 把上限公式抄了
一遍 —— `step_seconds(9999, 9999) == STEP_MAX_MINUTES * 60 + STEP_MAX_SECONDS`。
spec 里的上限从 600 分改成 300 分，这条断言会跟着一起变，永远绿。改成字面量
`36059`，改上限必须有人来解释为什么。

**机制**：新增 `tests/_t_expect.py`，六条规则 —— X1 覆盖（每个测试模块必须登记
真值来源）、X2 可解析（来源必须是真实文件 / RFC 编号 / 已定义标签）、X3 恒真、
X4 未登记的镜像断言、X5 登记表过期、X6 抄实现公式。来源分九类：规格真值、
协议真值、平台真值、实测真值、跨端对拍、产品决策、文案快照、管线回显、现状契约。

**登记不是豁免**：登记项必须回答「这个值谁保证」，只能答「实现就是这么写的」
就不该登记，应该改成字面量或从 spec 推导。

**诚实的边界**（已写进 `docs/test-truth.md`）：检查器抓不到照着输出抄的字面量
（`scene_sequence` 那次就是）、文案快照里的语义错误、两端一起错、以及根本没写的
断言。这几类只能靠真机抓包、协议栈对照和变异测试，不是加规则能解决的。

**验证**：pytest 收集 528 项 / 527 通过 / 1 失败（仅 `test_golden_script[version]`
的 C5/C6 产物时效，未重打包属预期）；ruff `All checks passed!`；新增
`tests/test_unit_expect_truth.py` 15 项，逐条证明 X1–X6 真的会红（含「登记表过期」
和「字面量期望不该误报」）；`python tests/_t_expect.py --list` 输出 34 个模块的来源
清单。CI 的 `unit-tests` job 在 pytest 之前先跑一遍该检查。

## v1.1.20 后续（第十二轮）· 2026-11-27 发布真值脚本进 CI（第四件）

前三轮都在读代码找分支不自洽。这一轮对付的是另一种缺陷：**文档里的数字是错的，
而所有测试都是绿的**。第八轮就是这么发现 README 下载表两个资产的 SHA-256 全错
（`9d80713c…` / `04e00ff5…`，真实值是 `9229043b…` / `2a9901b6…`）——那会儿 462 项
回归全过，因为没有任何一条断言碰过 README。这类值的真值只存在于 Release API，
仓库里没有副本，靠人眼看永远看不出来。

**做法**：新增 `tests/_t_release.py`，分三段。

| 段 | 时机 | 查什么 |
|---|---|---|
| R 自洽 | 离线 | 首页版本 == `version.py`；两条下载链接指向同一 tag 且等于该版本；短指纹是 16 位小写 hex 且真是 `<details>` 里完整摘要的前缀；不用 `/releases/latest/download/`（链接会随发版漂移） |
| L 结构 | 离线 | `_jw/run.sh` 的 `for T in ...` 与磁盘上的 `_*Test.java` **双向**对齐；`docs/testing.md` 声称的套件数 == 实际 |
| A 真值 | 联网 | Release API 的 tag 非草稿、表格里每个文件都在资产里、字节数与表格大小一致、`digest` 与短指纹和完整摘要都一致、下载链接就是该资产地址 |

L 段的价值不在数字好看：**新增一个 `_*Test.java` 却忘了写进 `run.sh`，它会永远不跑，
而 CI 依然全绿**。这类静默漏测只能靠双向对齐发现。

**三种模式**：默认只跑 R+L（任何环境都能跑）；`--online` 加跑 A，README 指向的 tag
尚未发布时记 SKIP —— 「先提版本号、过几天再发版」是正常流程，不该让每次 push 变红；
`--strict` 要求 tag 已发布且就是最新正式版，供发版清单和 `release: published` 用
（能发现「发了新版但 README 还指着上一版」）。另有 `--download`：API 不返回
`digest` 的老 GitHub Enterprise 上直接下载资产算 sha256。

**CI**：新增工作流 `.github/workflows/release-truth.yml`，`push` / `pull_request`
仅在 README、docs、版本号、run.sh、脚本自身变化时触发（跑离线段）；`release: published`
与每周定时跑联网段，发版事件额外跑 `--strict`。普通 push 不跑联网段，否则版本号提前
提升的那几天会天天红。

**上线当次就抓到一处**：`docs/testing.md` 还写「26 套测试类」，实际已是 27 套
（上一轮新增 `_RunSharePoolTest` 后没同步）。L3 直接判红，已改为 27。

**脚本自己也要能失败**：新增 `tests/test_unit_release_truth.py` 12 项，用拼出来的
坏 README 逐条验证判定会红——指纹对不上、完整摘要非 hex、缺 `<details>`、短指纹不是
16 位、链接落后于版本号、`/releases/latest/download/`、大小四舍五入边界。另做了一次
真实变异：把第八轮那个错值 `9d80713c00000000` 写回 README 第 31 行，R8 与 A5 同时
判红（`文档 9d80713c00000000 / 资产 9229043b12d93705`），确认它抓得住当初漏掉的那个缺陷。

**本轮验证**：

- `python tests/_t_release.py --online`：**25 通过 / 0 失败 / 0 跳过**
  （EXE 10.38 MB / `9229043b…`、APK 225 KB / `2a9901b6…` 与 Release 逐项一致）
- pytest：收集 **512** 项 / **511 通过 / 1 失败**（仍只有
  `test_golden_script[version]` 的 C5/C6 产物时效，未重打包属预期）
- ruff：`All checks passed!`
- Java 纯 JDK：27 套 **433 项 PASS / 0 FAIL**（本轮未改 Java 代码，数字与上轮一致）

**边界**：`digest` 是 GitHub 2025 年才在 Release API 稳定提供的字段；更早的
GHES 需要 `--download`。联网段在无 token 时会撞 60 次/小时的匿名限流，CI 里已注入
`GITHUB_TOKEN`。本机若有会改写证书的代理（企业网 / 抓包工具），`urllib` 必然报
`CERTIFICATE_VERIFY_FAILED` 而 `curl` 正常 —— 这是代理的中间人证书不在 Python 的
信任库里，脚本给出明确提示并支持 `--no-proxy` 直连，**不提供「跳过证书校验」的开关**。

## v1.1.20 后续（第十一轮）· 2026-11-27 平台默认值清单（第三件）

前两轮看「操作序列」和「资源所有权」，这一轮看**默认值**：凡调平台 API 或依赖协议
规范，先把「不显式设置时是什么」查成可引用的原文，再对照代码。完整清单（9 项
`VpnService.Builder`、5 项运行时、10 项 HTTP、3 项 DNS，共 27 条）与来源见
[`docs/platform-defaults.md`](../platform-defaults.md)。

**命中 9 项（HTTP 6 + Android 3）**：

- **H1（P1）请求同时带 TE+CL，CL 原样转给上游**。RFC 9112 §6.3 第 3 步要求中间件
  **先删 CL 再转发**；原样透传等于把走私形态递给上游——上游按 CL 定界就会把 chunk
  头当正文、剩余字节当下一个请求。修：转发前删 CL；响应后强制关客户端连接（§6.1）。
- **H2（P1）`Expect: 100-continue` 被降级成裸隧道，上游不发 100 时双向死锁**。
  原调用方把带 Expect 的请求交给 `run_tunnel`，注释写「客户端会等 100，先读正文会
  死等」；但上游若也不主动发 100，客户端等 100、源站等正文，两边互等到超时
  （集成测试实测 8s 无响应）。修：代理自己承担应答——删 `Expect`、向 HTTP/1.1
  客户端立即回 `100 Continue`、再读正文。
- **H3（P2）响应 TE+CL 并存时 CL 原样下传**。客户端按 CL 读完就停，chunked 的结尾
  留在连接里，下一条响应必然错位。修：响应带 TE 就删 CL。
- **H4（P2）TE 用子串判定**。`Transfer-Encoding: chunked, gzip` 里 chunked 不是最后
  一个编码，按 §6.3 第 4 步只能读到关闭；`b"chunked" in te` 会判成分块。
- **H5（P2）HEAD 与 1xx 判定顺序反了**。先判 `method == HEAD`，对 HEAD 的 103 被当成
  最终响应发完就等下一条请求，真正的 200 留在上游缓冲。
- **H6（P2）非法 CL 没有 400**。非数字/负数/多个不一致的值，按 §6.3 第 5 步必须 400；
  原实现当成「有体」继续，残留字节被当成下一条请求。
- **H7（P2）`setMetered` 默认把 VPN 标成计费网络**。targetSdk 33，官方文档明确
  「Q 及以上的 VPN 默认被视为 metered」；App 会据此降码率、推迟后台传输、切
  Data Saver —— 测出来的是「系统告诉 App 这是计费网」之后的表现。修：
  `setMetered(false)`，并加 API 29 判断（minSdk 24，否则低版本 `NoSuchMethodError`）。
- **H8（P2）DNS 首选 8.8.8.8 在国内不可达**。不是 SDK 默认值，而是「8.8.8.8 通用」
  这个隐含假设：它排第一时，每个未命中缓存的解析都要先等它失败。修：
  223.5.5.5 + 119.29.29.29。
- **H9（P2）`ShareNet` 用无界线程池**。`Executors.newFixedThreadPool` 内部是
  无界 `LinkedBlockingQueue`，慢客户端多时任务无限堆积。修：4 线程 + 64 容量有界
  队列 + `AbortPolicy`，拒绝时立即关连接。

**同时校正文档两处**：`README` / `docs/precision.md` 原写「部分系统会阻断 IPv6」，
按 SDK 原文应为「某地址族没有任何地址/路由/DNS 时该族出站被确定性阻断」；
`docs/verification.md` 第九轮（操作序列矩阵）的章节标题在上一轮插入时被吞掉，
正文挂在第十轮末尾，已补回。

**本轮验证**：

- pytest：收集 **500** 项 / **499 通过 / 1 失败**（仅
  `test_golden_script[version]` 的 C5/C6 产物时效，未重打包属预期）。
  新增 `tests/test_unit_http_framing_rules.py` 13 项，
  `tests/test_integration_http_framing.py` 增 6 项（真实 socket：TE+CL、响应删 CL、
  100-continue、HEAD+103、非法 CL、TE 非 chunked）。
- ruff：`All checks passed!`
- Java 纯 JDK：**27 套 / 433 项 PASS、0 FAIL**。新增 `_RunSharePoolTest` 6 项。
- 契约：`_t_spec_parity` 23/23、`_t_api_parity` 12/12。
- 未做：真机复测（`setMetered` / DNS / IPv6 阻断三项需设备确认）、重打包。

## v1.1.20 后续（第十轮）· 2026-11-27 资源所有权四问（第二件）

第九轮看「操作 × 操作」，这一轮看「资源」。对系统代理注册表、ADB 反向映射 +
手机代理、TUN 路由、监听端口逐个问四件事：谁写 / 写前存不存原值 / 释放前比对
不比 / 部分失败怎么回滚。方法、判定表与遗留风险见 [`docs/ownership.md`](../ownership.md)。

**TUN 路由与监听端口四问全过，本轮不改**。命中三项：

- **O1 系统代理只中和静态代理，没中和 PAC（P1，静默失效）**。字段清单只有
  `ProxyEnable / ProxyServer / ProxyOverride`，而 WinINET 用
  `INTERNET_OPEN_TYPE_PRECONFIG`（Chrome / Edge / .NET 默认）时的解析顺序是
  `AutoConfigURL（PAC）→ AutoDetect（WPAD）→ ProxyServer`。企业网开 PAC 的用户
  接管后仍走 PAC，界面显示「已接管」、实际一点弱网都没加，且不报错。
  修法：`SYSPROXY_REGS` 扩到 5 字段，接管时删 `AutoConfigURL`、置
  `AutoDetect=0`；释放按所有权还原，代理地址已易主时这组路由决策字段一个都不动。
- **O2 USB 强杀后重连，把自己写的值当用户原值（P1，原配置永久丢失）**。
  `connect()` 无条件 `read_proxy` 当快照：重启后读到的是上次写的
  `127.0.0.1:P`，断开时再还原成它，用户真正的公司代理彻底丢失，现象只是
  「断开后手机没网」。系统代理早有 `if sysproxy_owned(): prev = 旧 prev`，
  手机侧没有对应实现。修法：记录的 proxy 与手机当前值一致时沿用旧 `prev`，
  并继承 `reverse_created`（上次建的映射还活着要认领，否则断开不撤）。
- **O3 USB 残留没有跨进程发现机制（P2，可观测性）**。系统代理有
  `release_stale_sysproxy`，手机侧没有。记录加 `pid`，`stale_serials()` 返回
  死进程的记录，GUI 刷新设备时提示并自动选中在线残留那台；不自动清理
  （改手机设置必须用户确认，且会拆掉另一实例的接管）。

**兼容处理**：v1.1.20 的记账只有 3 个键。`sysproxy_owned` /
`release_stale_sysproxy` / `_sysproxy_release` 一律只比对「记录里有的字段」，
缺的按「当初没动过」跳过；再次接管时用当前注册表值补齐 `prev`，避免把用户
真实的 PAC 当成自己写的删掉。

**验证**：pytest 收集 481 项 / 480 通过 / 1 失败（仅 `test_golden_script[version]`
的 C5/C6 产物时效，未重打包属预期）；ruff `All checks passed!`；Java 纯 JDK
26 套 **428 项 PASS / 0 FAIL**。新增 `tests/test_unit_sysproxy.py` 7 项（PAC
中和 / PAC 还原 / 易主时不装回 PAC / 旧记账兼容 / PAC 删不掉时报失败并回滚 /
PAC 下换端口重接管 / 旧记账补齐不误删 PAC）、`tests/test_unit_usb_takeover.py`
7 项（强杀重连保留原 `prev` / 认领自己的映射 / 不认领别人的 / 三种
`stale_serials` / pid 记账）。

**遗留**：`DefaultConnectionSettings` 二进制 blob 未纳入记账（实测系统会同步
散值，但不是契约）；PAC 用户接管期间失去内外网分流；手机残留只提示不自动清理。



## v1.1.20 后续（第九轮）· 2026-11-27 操作序列矩阵（第一件）

前八轮都是「读函数找分支不自洽」。这轮换提问方式：列出 12 个有副作用的操作，
按它们共享的资源两两判定「先后执行会怎样」。方法、资源表与逐格结论见
`docs/op-matrix.md`，探针 `tests/_probe_ops.py` 可复跑。

**命中 3 项（双端同构修复）**：

- **S1 运行中调参 → 停止 → 再开启，参数回退到预设**。实测：`4g` 把延迟调到 800 →
  关闭 → 再开启，回到预设 60ms，前后两次测的不是同一套参数。修法：`set_limit(False)`
  关闭前把当前生效参数存成草稿（组合 key 除外，下一段由播放器重新给）。
  Android `setLimitOn(false)` 同构。
- **S2 运行中切「直连」，开关仍显示开启**。`select_scene` 末尾无条件
  `limit_on = True`，而参数已被清成全零 —— 界面/API 显示弱网、实际零限制，
  导出报告还会把直连流量当成弱网结果。修法：按 `has_limits(prof)` 落开关；
  Android `selectScene` 同构。
- **S3 开启时目标组合已失效、又无历史场景可回落，开关停在开启**。兜底分支把
  `limit_on` 置 True 而 `last_profile` 为空 → 同样的「假开启」。修法：兜底按
  `has_limits(G.profile)` 落；Android `resumeIfCombo` 同构。

**判定为安全 / 入口已处理的格**（不重复改）：系统代理所有权与残留、USB 按 serial
记账与退出还原、监听重绑失败恢复、组合播放先 `stop_combo`、并发开关最后一次生效、
删除组合的两个入口各自停播。

**已知限制**：停止态草稿只在内存（退出即丢）；`delete_combo` 不负责停播，依赖调用方。

**本轮验证**：

- `pytest`：467 项收集，466 通过 / **1 失败**——`test_golden_script[version]` 的
  C5/C6「产物比源码新」，未重打包属预期。
- `ruff`：All checks passed。
- Java 纯 JDK：26 套 / **428 项 PASS、0 FAIL**（新增 8 项序列断言）。
- 探针：`tests/_probe_ops.py` 12 组序列，S1/S6/S14 三项修复前后对比由红转绿。
- 未做：EXE/APK 重打、真机复测。

## v1.1.20 后续（第八轮）· 2026-11-27 外部审查（`WeakNet-缺陷审查与优化建议`）修复

外部审查以 `63f8830` / v1.1.20 为基线，覆盖接管与退出、转发、报告与发行。第七轮已落地的
项目（系统代理记账、USB 回滚、Android 范围与停止竞态、组合空转、HTTP 报文定界、断网门闸、
UDP 截断/分片、TCP 半关闭与下行池、双水位延迟）本轮逐项复核确认在位；下面是本轮新增修复。

### 报告与发行

- **报告按测试会话统计**：新增会话基线（`test_seq / test_started_at / test_base / test_fault_base`）。
  `set_profile` 从「未开启」变为「开启」时打点，同一次测试内切场景不重置；`status_payload`
  输出 `session` 增量，报告的有效性判定、连接/字节统计只读增量，另列引擎累计值作参考。
  实测：引擎累计 12 条历史连接、本次零流量 → 判「不能用于评估弱网效果」并提示历史不计入。
- **故障计数脱离环形缓冲**：`log_event` 落事件时按五类故障累计（`G.fault_cum`），
  `full_fault_counts()` 的故障键改用累计值；报告再按会话基线取本次增量。长测时早期故障
  不再被 300 条环形缓冲挤掉。Android 端同构（`WeakNet.faultCum` / `sessionMap()`）。
- **场景序列保留 A→B→A**：`scene_sequence` 只去相邻重复，切回旧场景复测不再被全局去重吞掉。
- **README 校验值**：按 Release API 的实际资产摘要修正（EXE 10,883,116 B
  `9229043b…`、APK 230,436 B `2a9901b6…`）；此前贴的是本机重打产物指纹。
  `_t_version.py` 新增 `--require-artifacts`：正式发版缺产物直接失败；`docs/build.md`
  补发布前检查清单（回下载重算 SHA-256）。

### 接管与转发

- **局域网监听重绑**：`restart_proxy` 改为先绑新地址、成功后再关旧监听；同端口换绑失败时
  先关旧再试，仍失败则恢复旧监听并抛错。GUI 按返回值提示，不再「绑失败也说已开启」。
- **保活下行活动时间**：`_send_down` 每块写成功后 `ctx.touch()`，持续长下载不再被空闲回收
  当成挂死连接误杀（60s 阈值）。
- **停止态编辑**：两端保存草稿（`G.pending_profile` / `WeakNet.pendingProfile`），
  开启时优先按草稿生效，`custom` 不再回落到旧场景或全零；草稿落地后清空，避免旧值覆盖
  测试中新调的参数。
- **IPv6 如实声明**：顶栏、README、`docs/precision.md` 与双端报告统一写明「IPv4 TCP/UDP
  接管；IPv6 不接管、不施加弱网，部分系统会阻断纳管 App 的 IPv6 出站」，不再声称
  「IPv6 走真实网络」。

### CI 与门禁

- **功能回归独立必过**：新增 `unit-tests` job（windows-latest，全量 pytest），不再塞在
  `perf-quick` 的 `continue-on-error` 里；性能子集仍只提示、不拦合并。

### 本轮验证

- `pytest`：462 项收集，461 通过 / **1 失败**——`test_golden_script[version]` 的 C5/C6
  「产物比源码新」。本轮改了源码但按约定未重打包，属预期；其余均通过。
- `ruff`：All checks passed。
- Java 纯 JDK：26 套 / **420 项 PASS、0 FAIL**（新增报告会话与停止态草稿断言）。
- 契约脚本：`_t_spec_parity` 23/23、`_t_api_parity` 12/12。
- 未做：EXE/APK 重打、真机复测（Android 报告会话与草稿逻辑仅纯 JVM 验证）。

## v1.1.20 后续（第七轮）· 2026-11-27 第六次从零审查修复（未发版）

对「第六次从零审查」发现的 21 项问题（高 4 / 中 9 / 低 8）全量修复。
**用户红线不变：弱网开启不加访问码 / 鉴权 / token，不增加任何测试门槛**。仍沿用 v1.1.20 / 130。

### 高危 4 项

- **H1 代理回环绕过**：新增 `_target_forbidden` / `_proxy_target_blocked`，CONNECT 与普通 HTTP 分支
  拒绝回环目标（localhost / 127.* / ::1 / 0.0.0.0 / ::）与控制口/共享口（8899/8900）。运行时仅在
  代理绑非回环地址（`--proxy-host 0.0.0.0`）时拦回环目标，绑 127.0.0.1 时保留「用弱网测本机服务」
  的常用路径——攻击面（局域网可达）已封，且未加任何鉴权。
- **H2 打包命令**：README / docs/build.md 的 PyInstaller 命令补 `--add-data "spec/spec.json;spec"`，
  并注明正式发版走 `_build_gui/WeakNet.spec`（已断言收集 spec.json）。按文档打包不再启动即崩。
- **H3 组合暂停恢复**：`PauseState.remainWait(remain, full)` 统一「剩余」语义；`runCombo` 的
  `waitMs = remainWait(remain, full)`；段尾暂停（remain=0）直接跳到下一段，不重等整段。
  `_PauseResumeTest` 删除影子 `PauseMark/remainMs`，改为直调生产纯函数并断言 12s→18s、29s→1s。
- **H4 性能基线**：`baseline.compare()` 新增 `stale_fields()` 校验 version/build/spec_hash，不一致
  返回 `stale-baseline`（不参与 ok/fail），提示用 `WN_PERF_UPDATE_BASELINE=1` 重刷；补 3 条单测。

### 中危 9 项

- **M1 Android 报告脱敏**：`ReportGen.redactText()` 在 `build()` 末尾统一脱敏（IPv4 前两段、
  IPv6 首组、版本号豁免、回环/监听保留、全角归一），补 11 组 Java 单测。
- **M2 `/api/stop` CSRF**：GET 写操作若带 `Sec-Fetch-Site` 且非 `none` 返回 403；curl/adb 无该头照常。
- **M3 `/api/profile` 语义**：Android 仅在 `/api/profile` 分支按 `hasLimits` 落 `limitOn`，与 Windows
  对齐；`setProfile` / `selectScene` 仍保持「选中不生效」。
- **M4 `has_limits`**：Python 排除 `stall_ms` / `flap_blackout_sec`，与 Java 一致。
- **M5 事件汇总 0 值**：`report_gen.build` 只渲染 `c > 0`，空运行输出「本次运行没有记录到事件。」
- **M6 `stats.active`**：`TcpSession` / `UdpSession` 构造/close 成对增减 `connActive`（幂等），
  VPN 模式活跃连接不再恒 0。
- **M7 读头上限**：代理读头复用 16KB/100 行上限，超限回 431 并记日志。
- **M8 VPN 线程池**：`newCachedThreadPool` 改固定 32 + 有界队列 256 + AbortPolicy，拒绝时 RST 并记日志。
- **M9 系统代理残留**：启动时 `release_stale_sysproxy()` 检测本端口残留并还原（非 Windows 跳过）。

### 低危 8 项

工单编号残留（weaknet.py 18 处 / Manifest / _FloatSettingsTest）改自解释；主转发路径异常加日志；
控制口抽 `_json_ok/_json_err/_parse_json` 助手（语义逐字节不变）；默认端口提常量；脱敏全角句点/数字
归一；README 口径（26 套件、gui_text 仅 import font、删不存在的 test_drain_ab 引用、产物由本机构建）；
`requirements.txt` 去 pytest（CI 读 dev 文件）；CI 新增 Python 3.8 语法校验 job。

### 验证

- Python `py -m pytest`：**402 passed / 18 deselected**；版本一致性 **16/16**（含 EXE/APK 产物新鲜度
  C5/C6）；API 契约 **12/12**；规格契约 **23/23**；Java 纯 JDK **26 套件全过**。
- 实测：`_target_forbidden` 10 组（回环/控制口拒、正常域名放行）；`has_limits` stall/flap 单独设不开启；
  全角 `10．0．0．1` → `10.0.x.x`；空 payload 事件汇总无 0 行；脱敏 12 组绕过尝试全拦（五段数字、
  `v 10.0.0.1`、`host.10.0.0.1`、全角数字）。
- 重打产物（本地，未上传 Release）：EXE 10,883,116 B /
  `9229043b12d93705675a1634c1985acaf0e26620ba3d35be9faefbe931dd5511`；
  APK 230,436 B / `2a9901b698aebf8634e2f2417d7637d07c558bf4d7e088d9e4ef0df9c874720e`
  （内容指纹 `9631320e297dbe013b4478278cd19252a62389a50e73d26ebe7b0c108b45f98a`）。
  APK 的 SHA-256 随签名块时间戳变化，对外核对以内容指纹为准。
  文档中的发布指纹仍指向 Releases 现有资产，待正式发版时再统一更新。

## v1.1.20 后续（第六轮）· 2026-11-27 第五次审查补充修复（未发版）

对「第五次审查」新发现的 7 项问题（中危 1 / 低危 6）全量修复。
**用户红线不变：弱网开启不加访问码 / 鉴权 / token，不增加任何测试门槛**。仍沿用 v1.1.20 / 130。

### 修复清单

- **中危 N1（隐私红线）**：版本前缀紧贴真实 IP 被当版本号放过（`v 10.0.0.1` 完整外发）。
  `_hold_version` 增加 `_looks_like_host_ip` 判定（四段各 0-255、首段为私网/回环/公网段），疑似 IP
  不占位、直接交给 `_IPV4_RE` 脱敏；`_IPV4_RE` 后顾改 `(?<!\d)`，修 `host.10.0.0.1` 点号紧贴绕过。
  真版本号 `v 1.2.3.4` / `v1.1.20` 仍原样保留。补 27 条单测。
- **低危 N2**：Java 端 CAVEATS 第 4 条补齐"故障计数取全量缓冲（fault_counts_full）"，双端口径说明逐字一致。
- **低危 N3**：Android `conclusion`/`interpretation` 的故障判定由 `containsKey` 改真值 `v > 0`，
  防 0 值键误报"注入了故障"。
- **低危 L1 续**：README 与 tools/perf_* 的 12 处工单编号改自解释描述，全仓源码零残留。
- **低危 git 暂存**：全部改动（含新测试、text_layout.py、LICENSE、docs/testing.md）`git add -A`，
  消除"部分暂存 + 关键新文件未跟踪"，无未跟踪文件残留。
- **低危 CI**：ruff 安装改读 `requirements-dev.txt`，与其余 job 依赖口径一致。
- **低危文档**：docs/testing.md Java 套件数据实际 26 套修正。

### 验证

- Python `py -m pytest`：**366 passed / 18 deselected**；版本一致性 **16/16**；API 契约 **12/12**；
  Java 纯 JDK 套件全过。
- 隐私脱敏实测：`v 10.0.0.1→v 10.0.x.x`、`version 10.0.0.1.2→version 10.0.x.x.2`、
  `V 192.168.1.100→V 192.168.x.x`、`版本 172.16.0.1→版本 172.16.x.x`、`host.10.0.0.1→host.10.0.x.x`、
  `10.0.0.1.2→10.0.x.x.2`；真版本号 `v 1.2.3.4`、`version 2.3.4.5` 与原文哨兵串原样保留。
  说明：首段 1~9 的地址（如 `v 8.8.8.8`）按版本号放过——该段多为知名公共服务无隐私画像，
  扩展会误伤四段式版本号，故保留此权衡。
- 重打产物（本地，未上传 Release）：EXE 10,880,570 B /
  `f64f3a2998014771fbdbb338a42c1a142e4e6e506c479728af8e2d2f618b574b`；
  APK 226,340 B / `1ec35c43bef5f660bc99e7871ff7455c57c1190244da70469496a3c1cfa09fdc`
  （内容指纹 `d354eecdb437c1025990acb542c22d34198f7ab8743c290865c575dc700b8295`）。
  文档中的发布指纹仍指向 Releases 现有资产，待正式发版时再统一更新。

## v1.1.20 后续（第五轮）· 2026-11-27 第四次独立审查修复（未发版）

对「第四次独立审查」发现的 8 项问题（中危 3 / 低危 5）全量修复。
**用户红线不变：弱网开启不加访问码 / 鉴权 / token，不增加任何测试门槛**。仍沿用 v1.1.20 / 130。

### 修复清单

- **中危 M1**：`run_tunnel` 的失败判定改为直接调用纯函数 `task_failed(t)`，消除"测试测影子实现"——
  日后改内联逻辑会同步触发回归；新增 monkeypatch spy 断言生产路径确实调用它。
- **中危 M2**：`report_gen._IPV4_RE` 去掉 `(?!\.\d)` 仅留 `(?!\d)`，修五段数字串完整泄露；
  实测 `10.0.0.1.2 → 10.0.x.x.2`、句尾 IP 与正常 IP 仍正确，长数字 `10.0.0.1234` 不被拆。
- **中危 M3**：CI 引用的 `ruff.toml` / `requirements.txt` / `requirements-dev.txt` / `docs/testing.md`
  已加入 git 暂存（`git add`，未 commit），避免 push 后 CI 因缺文件失败。
- **低危 L1**：GUI / tools / weaknet_gui 里 17 处审查工单编号改自解释描述。
- **低危 L2**：3 个新单测补 `pytestmark = pytest.mark.unit`，`pytest -m unit` 不再漏跑。
- **低危 L3**：Python `merge_fault_counts` 改为用全量 `fault_counts_full` 整体覆盖，与 Android
  `summarizeEvents` 对齐；connect/config/error 也取全量值。
- **低危 L4**：版本占位哨兵改每次调用随机前缀（uuid4）+ 正则单遍还原，消除固定哨兵碰撞与 O(n·m)。
- **低危 L5**：`tmp_store` 进入与 finally 中一并复位 `share_fail`。

### 验证

- Python `py -m pytest`：**338 passed / 18 deselected**；版本一致性 **16/16**；API 契约 **12/12**；
  Java 纯 JDK 套件全过。
- 脱敏边界实测：`10.0.0.1.2→10.0.x.x.2`、`10.0.0.1.5.6→10.0.x.x.5.6`、`host 10.0.0.1.→host 10.0.x.x.`、
  `192.168.1.100→192.168.x.x`、`v 1.2.3.4` 与原文哨兵串原样保留。
- 重打产物（本地，未上传 Release）：EXE 10,880,272 B /
  `e81de2629357f254005c62a3a82419553e4b95e55d906dc1225a5f943f35791a`；
  APK 226,340 B / `5d9007a9514acfaa1b3f0db797248c56bdaffd7aa0e9c99c31ee2e3440312b60`
  （内容指纹 `cf0722ecf4f8f62400ef7df33baa9a2b39e7f9cd13368f0967f85abed2605cff`，与上一轮相同——
  本轮 Android 端未改代码，仅重打更新时间戳）。
  文档中的发布指纹仍指向 Releases 现有资产，待正式发版时再统一更新。

## v1.1.20 后续（第四轮）· 2026-11-27 第三次从零审查修复（未发版）

对「第三次从零审查」发现的 13 项问题（P1×3 / P2×4 / P3×5 + 1 项合并）全量修复。
**用户红线不变：弱网开启不加访问码 / 鉴权 / token，不增加任何测试门槛**。仍沿用 v1.1.20 / 130。

### 修复清单

- **P1-1 正确性**：`run_tunnel` 的 hard_stop 判定改用 `Task.exception()` 返回值（抽出纯函数
  `task_failed(t)`，先判 `cancelled()`）。旧逻辑把「pipe 抛 Abort/ConnectionError」误当正常 EOF，
  挂起 keep-alive 客户端要多活 60–120s；现在异常立即 hard_stop，且不对已 abort 的 writer 做无效
  `write_eof()`。新增 `tests/test_unit_tunnel_hard_stop.py` 覆盖异常/正常/取消三态与隧道集成路径。
- **P1-2 安全（脱敏）**：`report_gen.redact_text` 修两处绕过——IPv4 负向前瞻改 `(?!\d)(?!\.\d)`，
  句尾 IP（`host 10.0.0.1.`）不再原样外发；全 8 组纯数字 IPv6 不再被保守跳过。新增
  `_VERSION_TOKEN_RE` 占位保护 `v/version/版本` 前缀版本号，消除 `v 1.2.3.4` 误脱敏。
- **P1-3 CI 门禁名副其实**：CI 步骤更名「版本 / 规格与 Windows API 契约一致性」，不再宣称双端；
  README / docs/testing.md 明确 Android-only 6 项需真机 `--android` + adb forward 本地验证。
- **P2-1 安全**：`update_check.safe_page_url` 拒 userinfo（`https://user@github.com/`）、空主机与
  畸形端口，与 Android `SafePageUrl` 行为对齐。
- **P2-2/4 可测试性**：`tmp_store` 进出统一复位 `share_pin`/`allow_legacy`，用例改用 `monkeypatch`；
  `_t_api_parity.py` 加入 golden SCRIPTS，默认 pytest 覆盖 Windows 契约。
- **P2-3 / P3 文档与规范**：`docs/build.md` 唯一真源措辞与 README 同步；docstring 如实描述、
  审查工单编号改自解释描述；re-export 完整性加 `hasattr` 单测；两套字节格式化经比对确有输出差异
  （GUI KB 取整 / 报告 KB 一位、MB 两位），保留并加注释说明，**未强行合并**以免破坏 GUI 显示。

### 验证

- Python `py -m pytest`：**328 passed / 1 skipped / 18 deselected**；`tests/_t_api_parity.py` 12 通过 0 失败。
- Java 纯 JDK 套件全过（Android 端本轮未改代码）。版本一致性 `tests/_t_version.py` **16/16**。
- 脱敏 10 组实测：尾随句点 IP、全数字 IPv6、版本号、正常 IP、回环、监听地址、时间、域名、
  版本串、多 IP 均符合预期。
- 重打产物（本地，未上传 Release）：EXE 10,879,165 B /
  `3ea29024e895195aa861dcc8e94b8e6e82d35e31fa5453f1903e8d5583353c12`；
  APK 226,340 B / `e98c6a9a2d78c40aebfeed6930ffed51868458bb365f1bcbbffac91a8c0a2200`
  （内容指纹 `cf0722ecf4f8f62400ef7df33baa9a2b39e7f9cd13368f0967f85abed2605cff`）。
  文档中的发布指纹仍指向 Releases 现有资产，待正式发版时再统一更新。

## v1.1.20 后续（第三轮）· 2026-11-26 二次审查残留修复（未发版）

对「二次审查」发现的 17 项问题再次全量修复。**用户红线：本项目是弱网测试工具，弱网开启不加访问码 /
鉴权 / token，不增加任何测试门槛**；安全修复只在「不增加用户门槛」前提下进行。仍沿用 v1.1.20 / 130。

### 修复清单

- **安全**：S1 Android 控制口删掉 `Origin: null` 放行，对齐 Windows `ctrl_host_ok`——任何非空 Origin
  一律拒绝；无 Origin 的 curl/adb 照常通行，**不加 token、不要求 Content-Type**（不增加门槛）。
  S2 新增纯 JDK `SafePageUrl`，更新页 `html_url` 只允许 https + `github.com`/`www.github.com` + 443，
  非法回退 `PAGE_LATEST`。S3 拒绝请求的日志只记脱敏摘要，不写原始 Host/Origin。
- **正确性**：C1 `set_profile` 把代数检查提到 `flap_task=None` 之前，堵住双 flap 竞态；
  C2 `ConnCtx` 出生即标记 `bypass_pending`，flap 跳过未判定连接，堵住 await 窗口误掐直通；
  C2-Android `selectScene` 不再写 `lastProfile`（只由 `setProfile` 真正落地时写），报告不再谎报测过；
  C4 双端 `fault_counts_full` 统一为全类型全量统计；C5 暂停中切场景记「选择场景：」而非「切换场景：」；
  C6 `/api/preset` 单场景返回 `applied` 字段，与 combo 语义对齐。
- **性能**：P1 Android 控制池/推送池拒绝策略由 CallerRuns 改为直接回 503，避免 accept 线程停摆；
  P2 VPN 会话表 `clear`/遍历/`remove` 统一加同步块，cleanup 双重代次校验，堵住 CME 窗口。
- **可维护性/依赖**：README 目录树补全 4 项新增文件；`requirements.txt` 与 `requirements-dev.txt`
  的 pytest 约束统一为 `>=8,<9`，CI 三个 pytest job 改读 `requirements-dev.txt`；
  测试脚本与文档中的真实内网 IP / 设备型号脱敏为占位符。

**按用户红线保留现状**（不加门槛优先于这些安全加固）：局域网共享 `allow_legacy` 旧版降级仍为显式开关、
PIN 仍随 UDP 广播下发（去掉需用户手动录入，增加门槛）——风险已在二次审查报告记录，不改。

### 验证

- Python `py -m pytest -q` 全绿；`py -c "import weaknet, report_gen"` 通过。
- Java 纯 JDK 套件 **25 套 / 429 断言全过**（新增 `_SafePageUrlTest`），`_CtrlHostCheckTest` 的
  `Origin: null` 断言已改为「拒绝」。
- 版本一致性 `tests/_t_version.py` **16/16**（C5/C6 产物新鲜度通过）。
- 当时的重打产物（本地，未上传 Release）：EXE 10,877,977 B /
  `537d9608c40bad1d21dca95bcfeff63db94d921afa9b5d1676a4956e2863d0c8`；
  APK 226,340 B / `7e3709c88d4c4a0cf6ffd03b618c2ffc74bd46b9e9640e4f270c48307d6d8351`
  （内容指纹 `b8a8131ddcfeab52f726d76789e1e056ee4d65d7484890baaa2d3a17b4709929`）。
  **此为本轮历史值**；因后续第四轮改动又重打过，磁盘当前产物指纹见上一节。
  文档中的发布指纹仍指向 Releases 现有资产，待正式发版时再统一更新。

## v1.1.20 后续（第二轮）· 2026-11-26 二次审查问题全量修复（未发版）

上一节修完 25 项后，又按同样的六个维度做了一轮独立审查，新增 2 项 P1、
7 项 P2、4 项 P3。本节记录修复结果。仍沿用 v1.1.20 / build 130，**未发版**。

### P1（安全，2 项）

| 编号 | 问题 | 修复 |
|---|---|---|
| S1 | Windows 局域网代理绑定 `0.0.0.0` 后无鉴权、无提示，等于开放代理 | **已评估并撤销鉴权方案**：Android 原生 Wi-Fi 代理设置只有主机名 / 端口 / 绕过列表，没有凭据输入口，任何 `Proxy-Authorization` 都会让「手机 Wi-Fi 直连」这条主路径返回 407、客户端侧无法补救。改为：开启前二次确认并明确提示「同网段设备可访问」，顶栏常驻显示地址；不做代理层鉴权，把是否开启的决定权交给用户（仅建议在可信任网络使用）。Python 与 Android 两端的 token 生成、407 校验、`/api/listen` 的 `require_token` 已全部移除 |
| S2 | 导出报告含完整对端 IP，无脱敏开关 | `report_gen.build(redact=True)` 默认脱敏：IPv4 保留前两段（`64.233.x.x`）、IPv6 保留首组；版本号/时间不误伤。GUI 导出前询问一次，报告「口径说明」显式标注脱敏状态；选「否」时标注「未脱敏，仅限内部」 |

### P2（7 项）

| 编号 | 问题 | 修复 |
|---|---|---|
| S3 | 共享 PIN 明文 + 无失败限制；Android 侧本机无 PIN 时 fail-open | 双端加失败退避：按来源 IP 计数，前 5 次不锁，之后 60s 起翻倍、上限 15 分钟；锁定期内即使 PIN 正确也拒绝；成功即清零；表超 512 条清过期项。Android `authError` 同时修掉 `mine.length()>0 &&` 的 fail-open，与 Windows 的 409 对齐 |
| C1/M4 | `except Exception: pass` 静默吞异常 | 存储层（自定义场景/组合/设置读写、落盘）与日志轮转改为记日志；日志系统自身的失败不能递归走 `log()`，改 `_warn_stderr()` 打 stderr。UI 事件回调等「失败即无意义」的兜底保留静默 |
| M1 | 单文件 4565 行，260 行中文文案排版与引擎混杂 | 抽出 `text_layout.py`（277 行纯函数），`weaknet.py` 用 re-export 保持 `W.wrap_note_lines` 等旧路径可用；新增 `tests/test_unit_text_layout.py` 6 项直测 |
| M3 | 无 lint / 类型检查 | 引入 `ruff.toml`（只开 E/F，忽略 E501/E402）；`tests/_*.py` 探针脚本豁免排版类规则但保留 F821。核心源码与 `test_*.py` 全绿 |
| T1 | Java 24 套件未进 CI | `perf.yml` 新增 `lint-and-java` job：ubuntu + JDK 17 + `bash _jw/run.sh`，同时跑 `ruff check .`；`run.sh` 的 `ANDROID_HOME` 分支补 android-33 兜底 |
| D1 | targetSdk 29 明显落后 | 升到 **33**：Manifest 与 `build.sh` 同步；补 `POST_NOTIFICATIONS` 权限与 `MainActivity.requestNotificationPermission()`。已核对 30+ 分区存储（只写 `getExternalFilesDir`）、31+ `exported` 与 `FLAG_IMMUTABLE` 均已满足。APK 构建通过，`aapt2 dump badging` 确认 `targetSdkVersion:'33'` |
| D2 | 无 LICENSE | 补 MIT |

### P3（4 项）

| 编号 | 问题 | 修复 |
|---|---|---|
| T2 | 无覆盖率 | 新增 `requirements-dev.txt`（pytest / pytest-cov / ruff）；PR job 跑 `pytest --cov=. --cov-report=term-missing`，只报告不设门槛 |
| T4 | 73 个手工 `_t_*.py` 入口分散 | 新增 `docs/testing.md`：四层测试入口、真机脚本选型表、历史脚本约定（新增测试写 `test_*.py`，旧脚本按前缀成组归档，不逐个删） |
| D3/D4/D5 | EXE 未签名、Windows 最低版本、ABI 未声明 | README 新增「平台要求」：Windows 10+（64 位）、Android 7.0+、APK 无原生库故全 ABI 通用、SmartScreen 提示与 SHA-256 校验说明 |
| S4/S5 | `QUERY_ALL_PACKAGES`、口令明文文件 | README 说明用途与上架前改 `<queries>` 的条件；`build.sh` 本就优先读 `KS_PASS` 环境变量，`docs/build.md` 补充「CI/共享构建机只用环境变量，不要把口令文件拷进去」 |

### 验证

- `py -3 -m pytest tests/ -q` → **304 项全过**
- `py -3 -m ruff check .` → **All checks passed**
- `sh android/_jw/run.sh` → **24 套件全过**
- `py -3 tests/_t_version.py` → **16/16**（重建 EXE/APK 后产物新鲜度 C5/C6 通过）
- APK：`versionCode=130 / versionName=1.1.20 / targetSdk=33`，签名 `CN=WeakNet`
- **真机冒烟（PEYM00 / Android 13 / SDK 33）**：覆盖安装成功、启动无 crash；
  `/api/vpn {enable:true}` 后 `tun0 = 10.8.0.2/24`、`vpn_active=true`、
  `mtu_ready=true`、`effective_mtu=1500`；`/api/status` 200；关闭后 `tun0` 消失。
  过程中修掉一处上一轮引入的回归：Android 控制口 Host 校验要求端口一致，
  导致 `adb forward 18899→8899` 全部 403；已改为只校验回环主机名
  （与 Windows 端 `ctrl_host_ok` 一致），Origin 校验仍要求端口一致。
- 新增测试：`test_integration_proxy_auth.py` 13 项、`test_unit_text_layout.py` 6 项、报告脱敏 4 项、PIN 退避 3 项

> 本轮只改源码与测试，**未发布**：Release 资产仍是 11-20 的 v1.1.20 旧包；
> EXE/APK 已按「源码改了必须重打」的项目规则在本地重新构建，未上传。

## v1.1.20 后续 · 2026-11-26 六维审查问题修复（未发版）

基于六维代码审查（正确性 / 可维护性 / 安全性 / 性能与资源 / 可测试性 / 依赖与兼容性）
修复 25 项发现，仍沿用版本号 v1.1.20 / build 130（**未发版**，Release 资产仍是 11-20 的旧包）。

### 修复清单（按维度）

- **正确性**：C1 仅选中场景不记「切换场景：」落地事件；C2 未生效选中不写 `last_profile`；
  C3 周期断网只掐被接管连接、bypass 直通连接豁免；C4 报告故障计数改用全量 300 条
  （双端同名字段 `fault_counts_full`），不再被 60 条展示窗口截断；C5 `/api/sysproxy` 只认真布尔；
  C6 `set_profile` 加 `G.profile_gen` 代数校验防并发覆盖。
- **可维护性**：M1 文档版本号改动态表述；M2 README 补全目录结构；M4 系统代理异常记日志；
  M6 EXE/APK 从 git 索引移除（本地保留），改由 Releases 分发。M3 轻量收敛三个模块级状态进 `G`。
- **安全性**：S1 Android 控制接口加 Host/Origin 校验（新 `CtrlHostCheck`）；S2 token 仅校验通过才返回；
  S3 共享无 PIN 改默认拒收（去掉 fail-open）；S4 更新 URL 域名白名单 + `update_api` 仅 debuggable 允许；
  S5 错误响应泛化、`allowBackup=false`。
- **性能与资源**：P1 Android 控制池/推送池改有界队列 + 背压；P2 VPN 清理线程换代次 + `interrupt()`/`join()`；
  P3 半开连接 30 秒超时。
- **可测试性**：T1 抽 `PauseState` 纯逻辑类，暂停/恢复/组合竞态补真实回归（不依赖 org.json Stub）；
  T2 新增 C1/C2 端到端与 C4/C5/S3/C6 回归。
- **依赖与兼容性**：D1 新增 `requirements.txt`；D2 构建命令改 `python -m` + 相对图标；
  D3 CI 中文步骤加 `shell: bash`；D4 Manifest 显式 `uses-sdk 24/29`；M5 CI 去掉 PR paths 过滤。

### 验证结果

- Python：`py -m pytest -q` 全绿（排除产物新鲜度用例时 285 passed；全量仅 `test_golden_script[version]`
  的 C5/C6 因源码改动早于重打产物而失败，重打后已消除）。
- Java：纯 JDK **24 套件**全过（`WN_JW_OUT=_jw/out_final sh _jw/run.sh`），含新增 `_CtrlHostCheckTest`。
- 版本一致性：`tests/_t_version.py` **16/16**，C5/C6 产物新鲜度通过。
- 重打产物（本地，未上传 Release）：EXE 10,872,822 B /
  `93f9de7d3d764eafcb476ea26e32d2572fe2f50eb28037d3899d60a655c272b9`；
  APK 226,340 B / `89e503c56396c7979850e0dcafaf1c186270043a21ba3da0af431414fd4f2821`。
  文档中的发布指纹仍指向 Releases 现有资产，待正式发版时再统一更新。

## v1.1.20 · 2026-11-20 可解读报告 + 悬浮窗交互修复版

发布页：<https://github.com/45944831/weaknet/releases/tag/v1.1.20>（tag `v1.1.20`）。
产物 EXE 10,883,116 B / `9229043b12d93705…`、APK 230,436 B / `2a9901b698aebf86…`
（**发布指纹 = Releases v1.1.20 现有资产**，2026-11-27 按 Release API 的实际资产摘要校正；
此前记录误贴了本机重打产物。本机重打产物的指纹与大小见各轮验证记录，每次重打都会变，
两者不同属正常）。
规格 hash 未变（`9990e03d`），版本 v1.1.20 / build 130。

### 新增：两端测试报告与「解读总结（给开发）」

`report_gen.py`（Windows）与 `ReportGen.java`（Android）生成同样的 9 段 Markdown 报告：
一句话结论 / 解读总结 / 测试概况 / 流量统计 / 参数快照 / 事件汇总 / 帧统计 / 口径说明 / 产物指纹。
解读总结做诊断：有效性判定（空跑 / 可能直连 / 有效）、测过场景、参数变更、关注点、下一步行动。
场景序列识别补齐主界面 `开始弱网测试：` 与组合播放多套文案；修复场景事件被 300 条环形缓冲
挤出后误判「全程直连」——用非默认 `last_profile` 兜底。两端各补回归单测。

### Android 悬浮窗交互

- 设置界面新增显示内容多选（勾选即时保存 + `FloatWindow.reload()`），移除没有输入入口的
  「自定义文本」勾选项；底层 `custom` 字段与 `/api/float` 参数保留供脚本使用。
- 悬浮窗切场景 / 暂停后主界面状态即时同步（`MainActivity` 注册为 `WeakNet` 的 uiWatcher）。
- 暂停态总开关改橙色「⏸ 已暂停 · 点此停止」，点击仍是彻底停止（恢复交给悬浮窗 ▶）。

### 修复：暂停态三个缺陷（代码审查发现，非测试可扫出）

1. `paused` 标志残留——`setLimitOn()` 关闭时不清暂停，导致「暂停 → 停止 → 再开始」
   界面误报「已暂停」而实际正在限速。新增 `clearPauseLocked()` 统一在总开关与
   `setProfile()` 落地参数时清理。
2. 暂停中切场景 / 组合会静默恢复限速——`selectScene` / `selectCombo` 暂停分支改为
   保持暂停、只更新恢复目标（`pausedProfile` / `pausedComboStep=0`）。
3. 组合线程竞态——`runCombo` / `sleepOwning` 补 `paused` 校验，防止暂停后线程挤进锁
   把暂停态清掉。

### 验证

版本一致性 16/16、pytest 全量通过、Java 纯 JDK 23 套件全过。真机三步闭环：
暂停→停止→再开始不误报暂停；暂停中 API 切 high_loss 保持直连、界面「已暂停 · 高丢包」；
点 ▶ 恢复后 `loss_pct=30` 按新场景生效。设备最后已复位（停限速 / 收起悬浮窗 / 清端口转发）。
