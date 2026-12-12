# WeakNet 全方位质量审核与改进 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> 执行环境若未提供上述技能或子代理，由主代理按任务顺序执行、逐项验证，不假定不存在的工具可用。本文件是审核与实施建议；本轮没有实施产品修复。

**Goal:** 让保存成功、流量计数、限流精度、功能恢复和测试通过分别有可验证的行为契约与证据，并据此改善模块边界和协作。

**Architecture:** 先修验证工具与持久化确认，再修 Android 流控和队列边界，随后统一跨端限流与计量契约。行为测试建立后，将状态写入集中到应用服务与资源所有者，保留现有门面兼容入口，避免再次按行数机械拆文件。

**Tech Stack:** Python / asyncio / Tk、Java / Android VpnService、pytest、纯 JDK 测试、Windows 本地产物及 Android 真机。

**Spec:** 本文件“审核结论与证据”“行为与验收契约”；同时参考 `docs/precision.md`、`docs/ownership.md`、`docs/op-matrix.md`、`docs/architecture.md`、`docs/history/device-validation-20261210.md`。

## Global Constraints

- 用户要求：“没有授权禁止提交，只能打本地包”。不得执行提交、推送、合并、发布；后续打包限本地。
- 本轮授权为再次审核并给方案；不实施业务修改、不重打包、不安装启动应用、不改变系统代理或手机设置。
- 工作区已有大量修改与未跟踪文件；不得重置、覆盖、删除或将其冒充本轮修改。
- 沿用现有规格：`1 kbps = 1024 bit/s`；Android 支持 Android 7.0+。Python 3.8+ 的声明必须由实际运行证据支持，或在后续任务中明确调整支持范围。
- 测试只向自建源站发流量，所有压力有明确时间、并发、内存和终止上限，测试资源单独记账。
- 源码、纯 JVM、EXE 实物、APK 实物、独立 shell 探针为不同证据层，不相互代替。
- APK 应用真机验收仍缺证据。历史独立探针 5/5 不能解释为 APK / TUN 验收成功。

## 审核结论与证据

仍有明确提升空间。现有原子写文件、单调时钟、接收端散列校验、共享限流测试、构建内容指纹、职责映射和资源所有权文档都是可保留的基础。剩余主要问题在“失败如何上报”“多个入口如何提交同一份状态”“真实数据面是否符合契约”以及“测试自身能否拒绝错误结果”。

证据等级：**A** 为隔离诊断复现；**B** 为源码确认行为、真实影响尚需专项验证；**C** 为测试/证据缺口。A 类中的存储并发、浸泡退出使用受控替身和时间调度，不是实机压力复现。

| 编号 | 优先级 / 证据 | 发现与影响 | 当前依据 |
|---|---|---|---|
| F1 | P1 / A | 落盘失败仍返回保存成功，内存已有新条目，重启可能丢失；删除也有相同确认语义问题 | `wn_preset.py:186,354,370,525,557`；`weaknet.py:1988,2048`；GUI 直接调用相同函数 |
| F2 | P1 / A；Android B | 原子替换不等于整个读改写事务串行；较旧快照可以覆盖较新成功保存的内容 | `wn_preset.py` 保存未使用 `wn_store.file_transaction`；Android `MyPresets.save/store`、`MyCombos.save/store` 为 load→modify→apply |
| F3 | P1 / A | 浸泡提前退出后，只要已有三个采样点且资源斜率正常，仍可返回 0；时长未完成未判失败 | `tests/perf/soak.py:293,315,327,344,362`；响应完整性又只按原始 HTTP 字节总数判断 |
| F4 | P1 / B | Android 忽略客户端通告的零窗口；等待约 30 秒后将窗口置 0，以关闭流控方式继续 | `TcpSession.java:292,525`；慢读、后台暂停和恢复可能触发接收完整性问题，尚未用 APK 复现 |
| F5 | P1 / B | UDP 串行队列满/关闭的丢弃静默吞掉，发生在 accepted 计数之前；关闭丢弃剩余任务也未逐项计数 | `UdpSession.java:79,100,250`；每会话 512 个任务并不等于全局字节/线程容量有界 |
| F6 | P1 / B+C | 采集前提失败可能被当成功；IPv6 地址与默认路由不足以证明绕过，Private DNS 也不足以证明绕过 TUN | `tests/device_premise.py:32,84,123`：ADB 异常返回空；无 TUN 时 main 仍返回 0 |
| F7 | P2 / A+C | 三轮中位数能掩盖单轮严重失真；固定速率总量测试尚不能证明动态切换、队列积压后出流和各连接等待符合预期 | `tests/live/package_validation.py:259,384`；两端 consume 所处数据阶段不同；Java/Python 取消与切速实现有差异 |
| F8 | P2 / B+C | 拆分后仍存在跨线程直接写共享状态、门面别名打桩负担、mixin 隐式调用关系；继续按行数拆分收益有限 | `wn_state.G`、`weaknet.py`、`gui/presets.py`、`gui/comboeditor.py`；`docs/architecture.md` 已记录 18 引擎模块及 9 GUI mixin |
| F9 | P2 / C | 现有测试数量与 Python 覆盖率不能证明 Android TCP 状态机、真实 APK 生命周期和当前产物都已验收 | `android/_jw/run.sh`；`pytest.ini` 默认排除 device/perf；CI 有源码/JVM门禁，尚缺同等实际安装产物数据面证据 |

P1 表示影响数据保存、连接可靠性或验收真实性，优先修复；P2 表示精度契约、维护成本和覆盖增强。没有将本轮尚未复现的风险升级为已发生的实机事故。

### 本轮诊断记录

1. 在独立 Python 进程将 `_dump_store` 替换为返回 False，直接调用实际 `_h_upreset_save`，输出：`HTTP/1.1 200 OK`、`ok=True`、`memory_items=1`。没有写用户存档。
2. 对实际两个 upsert 调用控制原子写入替身的完成顺序：A 取得旧快照后停住，B 保存 A+B，再释放 A。结果内存为 A+B，最终持久化替身为 A，两次调用均无异常。说明缺少事务串行，而非声称 os.replace 本身不原子。
3. 调用实际 `soak.main()`，以虚拟时钟和模拟子进程复现：请求 1200 秒，采到 3 点/约 3 秒后子进程退出码 7，脚本仍返回 0 且打印 OK。该诊断未真实等待 20 分钟。
4. 对现有中位数判断输入 `[500, 500, 10000]`，目标 500，仍通过 ±8% 判据；这是判断逻辑的负向样本，不是声称测得该带宽数据。
5. `parse_premise()` 空输入返回 `tun_present=False, ipv6_bypass=False, scope=no-tun`；main 仅根据 ipv6_bypass 决定失败，源码可确认前提缺失未阻断。
6. 本轮定向命令：`D:/python/python.exe -m pytest tests/test_repair_store.py tests/test_device_premise.py tests/test_live_measurement.py tests/perf/test_soak_baseline.py -q`。结果 18 项通过、退出码 0；perf 标记的真实一分钟浸泡由默认 marker 排除，本轮没有执行该长测。这些通过项未覆盖 F1–F3 的业务边界。

本轮没有重跑全部默认回归、真实 EXE 或 APK。历史记录的 1409 项默认回归、EXE 主 48 项/扩展 22 项以及 JVM 30 入口仍是历史快照，不宣称本轮重新验收。

## 行为与验收契约

### 保存与状态

- 保存成功表示约定存储介质已确认提交，而非只改内存或已安排异步写入；断电持久性与文件系统保证另行限定，不作绝对承诺。
- 持久化失败保留原状态，API 返回非成功状态与稳定错误码，GUI 保留输入、允许重试，共享接收方不提前确认已保存。
- 一次事务覆盖预设与组合的共同快照；跨进程必须在文件锁内重新读当前版本、校验 revision、修改和原子提交，不能仅在写旧缓存时加锁。
- Android 将序列化写入放到专用工作线程；不能为得到保存确认在 UI 线程直接同步落盘。

### 限流、损伤与采集

- 必须区分配置值、令牌预算、socket/TUN 写出、对端实际接收；写入成功不等于对端收到，不用 UI 回显值证明精度。
- 固定速率的模型上界建议为 `bytes(T) <= rate_bytes_per_second*T + burst_bytes + chunk_allowance`；仅适用于约定的发放/放行边界。实际对端到达受底层缓冲影响，单独采样和解释。动态速率用分段积分，切换前时段按旧速率计，不补发不存在的历史配额。
- 保留当前 0.25 秒桶容量约定；明确冷启动、空闲恢复、取消、切直连、切场景、已入延迟队列任务使用哪个 generation、是否允许继续发送。
- 聚合限流不自动等于公平调度。第一阶段至少报告每连接吞吐、最长无进展时间和完成率；如需承诺公平，另设调度策略与门槛，不能凭总带宽通过推定公平。
- TCP 代理的 loss 是停顿，不是真实 IP 丢包；在字节流层交换数据块可能破坏应用数据。将其与 TUN TCP 报文重排、UDP 数据报损伤分别列能力表，不宣传为 netem 等效。
- 队列计量须在同一边界、同一字节定义下满足：入口字节 = 完成写出字节 + 明确丢弃字节 + 待处理字节；清空排队后待处理为 0。对端确认单列，截断未知原长不得伪造为已知完整字节数。
- 测试结果四态：PASS / FAIL / BLOCKED / NOT_APPLICABLE；必需前提缺失、空样本、采样失败不能成为 PASS。CI 中 BLOCKED 不作绿色验收。

## 文件边界与任务安排

新增文件是拟议边界，仅在相应实现任务启动后创建。优先复用现有存储、指标、时钟和测试基础设施，避免再造一套。

### Task 1：让验证工具拒绝提前退出和错误响应（F3）

**Files:** 修改 `tests/perf/soak.py`、`tests/perf/test_soak_baseline.py`；新增 `tests/test_soak_verdict.py`。

**Interfaces:** 拟新增 `evaluate_run(requested_s, elapsed_s, child_exit, sample_count, max_gap_s, payload_ok) -> str`；返回上述四态。进程自然异常退出与测试结束后清理产生的退出码分别记录。`child_exit=None` 表示截止检查时仍存活。

- [ ] 用虚拟时钟驱动实际 main，先建立“三点后退出 7 不能成功”的红测；同时覆盖提前正常退出、sample 返回 None 和控制口未就绪。
- [ ] 解析 HTTP 状态及正文，检查固定正文长度与 SHA-256；大错误页、仅头部凑够字节、截断正文均失败。
- [ ] 记录请求时长、有效运行时长、采样跨度、最大间隔与退出原因；运行时长小于请求值直接 FAIL，预热/启动另计；采样不足 BLOCKED，不依据三个点代替完整时长。
- [ ] 将功能崩溃、资源增长和工具采集失败分开报告；保留 short 的冒烟语义与现有长测泄漏门槛。
- [ ] 运行 `python -m pytest tests/test_soak_verdict.py tests/test_live_measurement.py`，再单跑 `python -m pytest -m perf tests/perf/test_soak_baseline.py`。

拟议核心断言：

```python
assert evaluate_run(1200, 3, 7, 3, 1, True) == 'FAIL'
assert evaluate_run(1200, 3, 0, 3, 1, True) == 'FAIL'
assert evaluate_run(60, 60, None, 12, 5, False) == 'FAIL'
```

**独立验收：** 注入提前退出必红；完整短跑只产出 SMOKE_OK；未满时长绝不产出正常浸泡 OK。

### Task 2：重建采集前提与结果身份（F6、F9）

**Files:** 修改 `tests/device_premise.py`、`tests/test_device_premise.py`、`tests/live/package_validation.py`、`tests/live/advanced_validation.py`、`tests/live/DeviceProbe.java`；新增 `tests/live/run_context.py`、`tests/test_live_preconditions.py`。

**Interfaces:** `RunContext(run_id, artifact_sha256, installed_version, serial, uid, mode)` 保存结果身份；`check_required_premise(observations, mode) -> str` 返回四态。ADB 观察保留 returncode、stdout、stderr、timeout，不再压成空字符串。

- [ ] 建立 ADB 不可用、设备离线、无 TUN、包不符、UID 未纳入范围、空探针列表的失败/阻断测试。
- [ ] 把 PC 地址、序列号、端口、输出目录参数化；结果按 run_id 分目录，绑定实际产物指纹、已装应用身份和用例模式，防止覆盖或拼接旧结果。
- [ ] 明确测试客户端 UID 与 VPN 应用 UID 的排除关系；用实际受控请求、TUN 计数增量、源站收据联合证明路径，不仅观察 vpn_active 或 tun0 名称。
- [ ] IPv4、IPv6、DoT、DoH 分别主动探测可达性与故障作用范围；仅有地址/路由时输出 UNKNOWN 观察，不下绕过结论。DoT 走 TCP/IPv4 时仍可能经过 TUN，但不受只针对 UDP/53 的 DNS 故障注入影响。
- [ ] 在清理日志逐项记录恢复动作；一项恢复失败继续尝试其余动作，并同时保留原始测试异常。仅恢复测试拥有的资源。
- [ ] 运行 `python -m pytest tests/test_device_premise.py tests/test_live_preconditions.py`；真机步骤留到 Task 10 验收。

```python
assert check_required_premise({'adb_ok': False}, 'apk_tun') == 'BLOCKED'
assert check_required_premise({'adb_ok': True, 'tun_present': False}, 'apk_tun') == 'BLOCKED'
```

**独立验收：** 无应用、无 TUN、无样本不能通过；壳层直连结果清楚标为独立探针，不能计入 APK。

### Task 3：Windows 保存改为完整事务与明确确认（F1、F2）

**Files:** 修改 `wn_preset.py`、`wn_store.py`、`weaknet.py` 的预设/组合/共享处理、`gui/presets.py`、`gui/comboeditor.py`；新增 `wn_preset_store.py`、`tests/test_preset_transactions.py`；扩展 `tests/test_integration_ctrl_regress.py`、`tests/test_integration_share_engine_push.py`。

**Interfaces:** `PresetRepository.transact(change, expected_revision=None) -> StoreSnapshot`；`change` 接收独立候选副本并返回修改后的候选副本；`StoreSnapshot` 含 `revision, items, combos, path`；失败抛 `StoreError(code, stage)`，版本冲突抛 `StoreConflict`。旧 facade 成功返回值保持兼容，失败不再返回看似成功的 tuple。

- [ ] 先将本轮两个隔离复现变为实际业务入口红测，复用 tmp_path；注入不可写、磁盘满、备份失败、替换失败，不改用户存档。
- [ ] 在事务内读取最新已提交快照、复制后修改、持久化、发布新内存状态；失败不发布候选；明确首选路径与回退路径，不允许启动时静默读回另一份旧库。
- [ ] API 对 IO 错误返回 500 与稳定错误码，锁忙返回 503、revision 冲突返回 409；GUI 保留输入并显示可重试错误；共享接受回执只在持久化成功后发出。
- [ ] 并发覆盖同一份库中的新增、更新、删除、预设与组合混写；同时覆盖 GUI 与 API 入口，以及两个独立进程写同一库。
- [ ] 运行 `python -m pytest tests/test_repair_store.py tests/test_preset_transactions.py tests/test_integration_ctrl_regress.py tests/test_integration_share_engine_push.py`。

```python
before = repo.snapshot()
with pytest.raises(StoreError):
    repo.transact(add_preset, expected_revision=before.revision)
assert repo.snapshot() == before  # 使用失败存储替身时
```

**独立验收：** 写失败 API 非 2xx、内存与重启后均无幽灵条目；N 个独立成功新增重启后仍有 N 项；冲突明确上报、不静默覆盖。自定义场景与组合共库的一致性必须一并验证。

### Task 4：Android 保存服务串行化并确认落盘（F1、F2）

**Files:** 修改 `android/src/com/weaknet/app/MyPresets.java`、`MyCombos.java`、`CtrlServer.java`、`ShareNet.java` 及相关 UI 保存入口；新增同目录 `PresetRepository.java`、`android/_jw/com/weaknet/app/_PresetRepositoryTest.java`；更新 `android/_jw/run.sh`。

**Interfaces:** 专用串行仓库 `saveAsync(SaveCommand command, SaveCallback callback)`；`SaveCommand` 为预设/组合保存或删除的值对象；`SaveCallback` 提供 `onSuccess(long revision)` 和 `onFailure(String code)`。UI 回调切回主线程，控制/共享请求等待有超时的提交结果。

- [ ] 将实际序列化与存储适配隔离，使用屏障复现两个 load 后覆盖的问题；不只验证 SharedPreferences 一次 edit 原子。
- [ ] 在同一工作线程完成读取、修改、提交确认，再发布结果；存储适配负责检查 commit 的布尔结果并转换异常，避免 UI 线程同步 IO。
- [ ] 组合引用预设的变更和共享接收结果遵循同一 revision/冲突策略；缓存失效发生在确认之后。
- [ ] 纯 JVM 跑并发保存、提交失败、Context 未绑定和删除失败；真机强退后保留结果交由 Task 10。
- [ ] 运行 `bash android/_jw/run.sh`，要求新增入口被实际执行；后续本地构建任务再验证 Android 编译。

**独立验收：** UI/API/共享同时保存不丢已确认条目；失败可见且可重试；没有“已安排 apply”冒充“已落盘”。

### Task 5：Android TCP 流控状态可验证（F4）

**Files:** 修改 `TcpSession.java`；新增同目录 `TcpFlowControl.java`、`android/_jw/com/weaknet/app/_TcpFlowControlTest.java`；更新 `android/_jw/run.sh`。

**Interfaces:** 纯状态组件 `onAck(long ack, int window, long nowMs)`、`canSend(int length)`、`onSent(int length)`、`onTimeout(long nowMs)`；注入现有单调时钟。生产调度仍由会话负责，状态类不写 socket、不 sleep。

- [ ] 为真实零窗口、窗口重开、重复/旧 ACK、序号回绕、FIN 与 payload 边界、30 秒慢读创建表驱动红测。
- [ ] 零窗口必须禁止新增普通 payload；移除超时后无限放行。第一阶段到达明确超时阈值时有界关闭并报告原因；若产品要求长时间保活恢复，则实现并验证 persist probe，不能直接把 window=0 当不限。
- [ ] 明确已排队、已发送、未确认的序号与字节归属，避免队列任务重复预留窗口。评估 TUN 出流丢弃后的重传能力：选择可验证的保留/重发机制或明确关闭，不能悄悄丢字节后仍称完整传输。
- [ ] 同时测试关闭唤醒、不持锁阻塞 ACK 调度、停止模拟恢复与连接资源回收。
- [ ] 运行 `bash android/_jw/run.sh`；Task 10 使用慢读客户端、后台暂停超过 30 秒、恢复与两端散列完成实机验证。

**独立验收：** 零窗口不继续灌 payload；重开后完整恢复，或按约定超时明确失败；绝不以关闭流控方式制造假成功。

### Task 6：UDP 队列记账和全局容量预算（F5）

**Files:** 修改 `UdpSession.java`、`VpnNetService.java`、`TransferMetrics.java`；新增同目录 `PacketJob.java`、`PacketBudget.java`、`android/_jw/com/weaknet/app/_UdpQueueAccountingTest.java`；更新 `android/_jw/run.sh`。

**Interfaces:** `PacketJob` 含 `flowId, generation, bytes, enqueuedAt, direction`；`submit(PacketJob job) -> boolean` 明确接收结果；`PacketBudget.tryAcquire(int bytes)` / `release(int bytes)` 管总排队字节。拒绝原因为 queue_full / closed / shutdown / session_budget。

- [ ] 用小容量队列稳定覆盖满队列、关闭后提交、shutdownNow 剩余任务和多会话同时占用，测试无需向公网发包。
- [ ] 在入口记账后让任务只进入一次终态；拒绝或取消释放预算并记录原因。避免执行层再次 accepted 造成双计。
- [ ] 不仅限制任务数，还限制总字节、会话数和工作线程；初始建议按全局 16 MiB 排队字节、128 UDP 会话、16 个共享发送工作线程开始实验，三项均为可配置候选值，需结合低内存设备实测定稿。
- [ ] 压力卸载后等待所有任务终态，检查 pending=0、预算归零、活跃连接归零、关闭回调幂等；截断另记不能猜原报文长度。
- [ ] 运行 `bash android/_jw/run.sh`；记录容量、拒绝计数、峰值资源与卸载恢复，不能只看没有 OOM。

**独立验收：** 静默丢弃路径消失；同层计数守恒；达到容量时明确拒绝且资源有界，卸载后正常收发恢复。

### Task 7：限流模型、动态边界和独立校准（F7）

**Files:** 修改 `wn_data.py`、必要时 `wn_http.py`、`Pipe.java`、`VpnNetService.java` 的限流放置；扩展 `tests/live/measurement.py`、`tests/live/package_validation.py`、`tests/live/advanced_validation.py`；新增 `tests/test_bucket_contract.py`、`tests/test_live_rate_verdict.py`、`android/_jw/com/weaknet/app/_BucketContractTest.java`；更新 `android/_jw/run.sh` 与 `docs/precision.md`。

**Interfaces:** 两端桶支持可控时钟和等待适配；模型输入为 `(timestamp, rate_change/consume/cancel, bytes, flow_id)`，输出累计放行量及等待时间线。`judge_rate_rounds(target, rounds, expected_count, max_error, max_cv) -> str` 独立于采样实现。

- [ ] 用确定性模型验证冷启动、0/1 kbps、块大于桶容量、1→8 并发、等待中切速、切直连、取消后重新开启；专门测试 Python sync 是否把旧时段按新速率补令牌。
- [ ] 固定速率按放行边界检查桶上界；动态速率按时间积分检查预算。Java 取消退还与 Python 部分扣减的差别必须得到一致契约或明确跨端差异。
- [ ] 对延迟、抖动、积压释放分别记录预算发放、实际 write 和对端到达；根据明确产品契约决定 consume 放置，不为让单项平均数好看随意搬动。
- [ ] 校准分快速冒烟与参考测试：参考档每方向每档至少 7×20 秒、预热 3 秒，保留完整接收散列；基础带宽为目标 500/1000/2000/4000/8000，额外对低速和短对象单列量化误差。
- [ ] 建议参考档门槛为每轮偏差不超过 ±8%、CV 不超过 5%；不满足时报告单轮失败或环境不稳定，不能只凭中位数放行。旧三轮数据不能自动按新门槛宣称合格；低速量化与组合损伤应依据模型另设包络。
- [ ] 增加上下行、HTTP/CONNECT/TUN、8/32 客户端、小大流混合、场景 500→8000→停止、抖动+低带宽；记录每连接无进展最长时间，不把总速率当公平性证据。
- [ ] 运行 `python -m pytest tests/test_bucket_contract.py tests/test_live_rate_verdict.py tests/test_live_measurement.py`、`bash android/_jw/run.sh`；真实产物校准在 Task 10。

```python
assert judge_rate_rounds(500, [500, 500, 10000], 3, .08, .05) == 'FAIL'
assert judge_rate_rounds(500, [], 7, .08, .05) == 'BLOCKED'
```

**独立验收：** 限流模型跨端可对照，单轮异常不能被中位数掩盖；报告明确测量边界、速率单位、突发与样本质量。

### Task 8：计量、报告与概率损伤的可信度（F5、F7、F9）

**Files:** 修改 `wn_metrics.py`、`wn_session.py`、`report_gen.py`、Android `TransferMetrics.java`、`SessionTracker.java`、`ReportGen.java`；扩展 `tests/test_repair_accounting.py`、`tests/test_report_gen_regress.py`、`android/_jw/com/weaknet/app/_RepairAccountingTest.java`；新增 `tests/test_impairment_statistics.py`。

**Interfaces:** 沿用现有 snapshot；新增字段使用明确名称 ingress / local_written / discarded / pending / peer_confirmed，避免将旧 down/up 无版本地改义。每个快照带时间、generation、会话边界与字节层级说明。

- [ ] 独立源站与客户端双向核对长度、散列和应用正文，报告明确 HTTP 头、TCP/IP 头是否计入，不混用跨层字节守恒。
- [ ] 对停止冻结、重新开启、导出与关闭同时发生、旧 generation 延迟任务、失败恢复后的残留流量做状态序列测试。
- [ ] 对 0%/100% 用确定性断言；对中间概率用固定种子及事先定义的二项分布置信区间，突发损伤检验连续长度/相关性，避免要求有限随机样本恰好等于设定百分比。
- [ ] 延迟测量区分 DNS、连接建立、首字节与包到达间隔；抖动用分布/分位数描述，不用单次 RTT 证明单向抖动正确。
- [ ] 建立跨端、代理/TUN 的能力表；将字节流重排标明可能破坏内容的实验模式，评估默认禁用。源站散列不符必须失败，不能计作正常网络丢包现象。
- [ ] 运行 `python -m pytest tests/test_repair_accounting.py tests/test_report_gen_regress.py tests/test_impairment_statistics.py`、`bash android/_jw/run.sh`。

**独立验收：** 配置、实际损伤、写出和对端收到各有定义；停止快照稳定；随机测试有可解释容差且可重复。

### Task 9：建立状态写入边界后再拆分（F8）

**Files:** 修改 `weaknet.py`、`wn_state.py`、`weaknet_gui.py`、`gui/presets.py`、`gui/comboeditor.py`；新增 `wn_commands.py`、`wn_runtime.py`、`wn_share_service.py`、`gui/contracts.py`、`tests/test_command_ownership.py`；更新 `docs/architecture.md`、`docs/ownership.md`、`docs/op-matrix.md`、`tests/_engine_modules.py` 和打桩映射。

**Interfaces:** `EngineCommands.submit(command) -> concurrent.futures.Future`，所有写运行状态的命令在 engine owner 执行；`EngineCommands.snapshot()` 返回隔离快照。`RuntimeService` 管启动/停止、切场景/组合；`ShareService` 消费 Task 3/4 的已确认仓库结果；GUI 合约列出所需命令与快照字段。

- [ ] 先测试跨线程写入必须排队到 owner、只读快照不能反向修改状态、关机拒绝新命令；保留当前 API 行为契约。
- [ ] 优先搬运行时编排、共享业务、持久化调用；HTTP handler 只做解析、调用、错误转换；GUI 只做输入与呈现，逐步减少对 G 和门面细节的直接访问。
- [ ] 大 Android 类按同样原则提取控制业务与状态/IO 边界；MainPanels 的展示拆分放在行为风险修复之后，不与 TCP/UDP 修复混为一批。
- [ ] 保留 facade 一轮兼容；逐项迁移测试到真实依赖注入点，检查双份别名和直接赋值打桩，避免靠扩大动态转发弥补所有边界。
- [ ] 保留已有 800 行职责块门禁，并补依赖方向、owner 断言、公开接口说明；不把文件数和行数下降当功能成功。
- [ ] 运行 `python -m pytest tests/test_command_ownership.py tests/test_integration_cross_state.py tests/test_gui_callbacks.py`、`python tests/_t_split_ready.py`、`python tests/_t_patch_runtime.py`、`python tests/_t_import_order.py`。

**独立验收：** 新调用通过明确服务接口完成，线程/资源所有者可查，旧 API 与主要 GUI 操作行为不变，测试不依赖新增导入顺序。

### Task 10：测试矩阵、协作约定与本地产物验收（F9）

**Files:** 修改 `docs/testing.md`、`docs/build.md`、`docs/verification.md`、`README.md`、`requirements-dev.txt`、`.github/workflows/perf.yml`；新增 `docs/test-matrix.md`、`requirements-dev.constraints.txt`；复用 `tools/build_manifest.py`、`product_manifest.py` 与 live 测试入口。

**Interfaces:** 测试矩阵每行包含 capability / platform / path / fault / automated_case / evidence / status / owner；结果使用 Task 2 的 RunContext，不另建身份机制。CI 修改仅作为后续实现任务，本轮不写外部服务。

- [ ] 补实际支持的 Python 最低运行时与主运行时组合；如果放弃 3.8，先统一文档与打包声明，不能以 ast 语法通过冒充运行兼容。开发依赖保留约束文件、明确升级周期。
- [ ] 建立控制、数据、保存、分享、范围、组合、报告、USB/系统代理、VPN 生命周期的“功能×平台×路径×故障”矩阵；标明自动化、人工、阻断，现有 ownership/op-matrix 继续维护而非重复创建。
- [ ] 增加测试工具负向控制、当前产物构建/指纹与包内行为冒烟；保留源码覆盖率、JVM、变异测试，但把它们与包级/设备级结果分栏。
- [ ] Windows 实际 EXE 做 UI/API/HTTP/真实 TLS CONNECT/分享/恢复；Android 最低 API 对应环境与 API 33 真机做 ART/VPN 数据面，厂商机补后台、锁屏、切网、VPN 撤销、进程被系统回收、MTU 和 UID 范围。
- [ ] 双端分享、USB 拔插/多实例接管、端口占用、低磁盘、源站半关闭/重置、慢读、DNS 故障/加密 DNS 差异用受控服务验证；控制端 Host/Origin、请求体上限和分享 PIN 继续作为回归项，本轮未据此宣称存在新安全漏洞。
- [ ] 负载逐档推进：30 分钟有界并发与反复切换 → 4 小时稳定性 → 24 小时浸泡；每档检查完整时长、零静默丢失、错误率、峰值资源、卸载后恢复和清理。受热/断网影响须记录，不能删异常轮求通过。
- [ ] 更新文档中历史覆盖率、旧 gui_*.py 路径与旧耗时；历史成绩保留日期、命令和指纹，当前验收只引用当前 run_id。

**验收命令：** `python -m pytest`；`python -m pytest -m perf`；`bash android/_jw/run.sh`；`python -m ruff check .`；`python tests/_t_version.py`；`python tests/_t_spec_parity.py`；`python tests/_t_api_parity.py`。本地构建和设备命令依据更新后的 `docs/build.md` / `docs/verification.md` 执行；live 入口使用 Task 2 参数化后的 `--help` 所列参数，先完成前提核验再运行。

**独立验收：** 不以覆盖率或总通过数替代功能矩阵；EXE/APK 各自有当前指纹和数据面证据；BLOCKED 清晰保留。任何必需 APK 真机项未完成，不出具“双端全功能通过”。

## 顺序、并行与工作量

1. **第一阶段：Task 1–2，约 1–2 工程日。** 先保证后续红绿判定和路径证据可信。无需等待设备即可修复工具负向控制。
2. **第二阶段：Task 3–4，约 2–4 工程日。** 两端仓库可并行，先约定确认、冲突与错误码；不与大面积 GUI 拆分交叉。
3. **第三阶段：Task 5–6，约 3–5 工程日。** TCP 与 UDP 分开验收，共享指标改动需约定同一边界。若决定更换/完善 TCP 核心，另行评估，不能塞进小修承诺。
4. **第四阶段：Task 7–8，约 2–4 工程日。** 精度契约与计量契约一起审定；纯模型先行，受控实测复核。
5. **第五阶段：Task 9–10，约 3–5 工程日，另加长测墙钟时间。** 行为保护后拆分，文档、矩阵和包级验证收口。

粗估共 **11–20 工程日**；并行可缩短日历周期，Android TCP 修复深度、真机条件与失败返工会影响估算，不作为完成时间保证。设备条件不满足时继续单元/集成工作，APK 实物验收保持 BLOCKED。

每个任务独立交付：问题复现用例、最小修复、针对性测试结果、相关文档与残余风险。每批先检验新断言能拒绝原始错误，再运行受影响回归；不执行提交。优先完成 Task 1–8 的可靠性与精度工作，再开展 Task 9 的结构调整。

## 方案自检

- [x] 功能可靠性：保存确认/并发、TCP 流控、UDP 容量、生命周期与资源恢复均有任务和独立验收。
- [x] 限流与采集准确性：模型预算、独立接收、动态场景、单轮质量、随机分布、计数层级及路径前提均有约定。
- [x] 可读与协作性：复用现有文档与边界门禁，先建立 owner/接口，再拆编排与业务；包含依赖与支持版本协作约定。
- [x] 测试遗漏：包含工具负向控制、持久化业务并发、Android TCP 状态机、包级/设备级及长时间测试，不靠扩大测试总数结案。
- [x] 证据边界：已复现、源码风险、待证项分开；本轮定向测试与历史成绩分开；没有把 shell 探针当 APK。
- [x] 用户约束：本轮仅新增方案文件，未实施修复、提交、推送、发布或打包。
