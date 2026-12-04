# 测试入口

仓库里的测试分四层。**日常改动只需要跑第一、二层**，真机层按需。

## 1. 单元 / 集成回归（本机 ~65 秒）

```bash
py -3 -m pytest -q                 # 默认排除 perf 与 device
py -3 -m pytest -m unit -q         # 只跑纯逻辑
py -3 -m pytest -m integration -q  # 只跑真实 socket 链路
```

分层标记定义在 `pytest.ini`：`unit` / `integration` / `perf` / `device`。

### 覆盖率

```bash
py -3 -m pytest -q --cov --cov-report=term-missing --cov-report=html:htmlcov
```

口径由 `.coveragerc` 定义：**只统计生产模块**（`weaknet.py` / `gui_*.py` /
`report_gen.py` 等），排除 `tests/` 与 `tools/`。不排除的话测试代码自己
覆盖自己，总数会从 60% 虚高到 72%，看不出真正的盲区。

2026-12-04 基线：生产模块 **61.0%**（含分支）。CI 的 `unit-tests` job 用
`--cov-fail-under=58` 防倒退；补测把实测值推上去之后再抬门槛。
盲区主要集中在 GUI 逻辑层（`gui_share.py` / `gui_usb.py` / `gui_notes.py`）
与 `weaknet_gui.py` 的事件处理，核心引擎 `weaknet.py` 为 72%。

### 属性测试

`tests/test_prop_invariants.py` 用 hypothesis 断言「任意输入下都成立的性质」，
而不是枚举具体输入：

- CONNECT 目标解析：任意字符串不抛，端口必在 1..65535；
- 参数归一化：任意 dict 进来，字段必在 spec 区间内且幂等；
- 丢包模型：任意 (丢包率, 突发块数)，长跑命中率收敛到设定值；
- 延迟队列：写出顺序恒等于入队顺序，且不早于到期时间。

hypothesis 会自动缩小失败样例，报错信息里直接给可复现输入。
新增解析类 / 归一化类函数时，优先补一条属性断言，而不是再加十个手写用例。

> **性能基线含 `spec_hash` / `version` / `build`**：这三项任一与当前构建不一致时，
> `tests/perf/baseline.py` 的 `compare()` 返回 `stale-baseline`（不判 ok/fail）并提示重刷 ——
> 参数或版本变更后历史中位数已不可比。重刷：`WN_PERF_UPDATE_BASELINE=1 py -3 -m pytest -m perf`；
> 不要手改 `tests/perf/_perf_baseline.json` 里的数字。

## 2. 静态检查

```bash
py -3 -m ruff check .              # E/F：未定义名、未使用导入、语法级问题
```

只开 `E`、`F`，不做风格强制。`tests/_*.py` 是探针脚本，排版类规则已豁免；
`F821`（未定义名）在所有文件上仍然生效。

> **契约一致性脚本的覆盖范围**：`python tests/_t_api_parity.py` 默认只校验 Windows 侧
> API 契约（进程内隔离服务，无需设备）；Android-only 6 项（`/api/float` 读取、旧路径
> `/api/share*` 别名等）只在传 `--android` 时执行。Android 侧契约需在真机连接后先
> `adb forward tcp:18899 tcp:8899`，再本地运行
> `python tests/_t_api_parity.py --android http://127.0.0.1:18899`；CI 不覆盖 Android-only 项。
> 跨端规格 / 算法常量由 `tests/_t_spec_parity.py` 校验，版本一致性由 `tests/_t_version.py` 校验，
> 二者不需要设备。
>
> **发布数字**由 `tests/_t_release.py` 校验。默认只看仓库内能判定的部分（README 三处
> 版本号是否对齐、短指纹是否真是完整摘要的前缀、`_jw/run.sh` 的套件清单与磁盘上的
> `_*Test.java` 是否双向对齐、`docs/testing.md` 声称的套件数是否等于实际）；加
> `--online` 才联网比对 Release 资产的字节数与 `digest`。发版用 `--strict`：额外要求
> README 指向的就是最新正式版。该脚本的 12 项单测会把 README 逐条改坏，确认它真的会红。
>
> **期望来源**由 `tests/_t_expect.py` 校验：每个测试模块必须在 `SOURCES` 登记真值来源；
> 断言里出现「被测常量/函数 ⇒ 被测输出」的镜像比较、或把实现公式抄一遍的，必须在
> `MIRRORS` / `FORMULAS` 登记并写明「这个值本身谁保证」。详见
> [测试期望的来源](test-truth.md)。

## 3. Android（纯 JDK，无需设备）

```bash
cd android
sh _jw/run.sh
```

29 套测试类，覆盖令牌桶、延迟队列、乱序注入、丢包分布模型、参数夹取、MTU、
组合计划、控制口 Host 校验、代理目标拦截、共享鉴权等。CI 的 `lint-and-java` job
会跑同一份脚本。

套件清单以 `_jw/run.sh` 的 `for T in ...` 为唯一来源：`tests/_t_release.py` 会
双向核对「清单里写的」与「磁盘上有的」，新增测试文件忘了列入会被它判失败 ——
那种情况下测试永远不跑，而 CI 依然全绿。

## 4. 真机 / 真网络（需要设备或外网）

按用途选一个入口，不要挨个跑：

| 场景 | 入口 |
|---|---|
| 参数采集七相位（限速/时延/MTU/前提/完整性/资源） | `tests/_t_20261116_param.py all --rounds 3` |
| 时延专项复核（curl 精确计时 + 线性拟合） | `tests/_t_delay_curl_verify.py` |
| APK TUN 数据面（透明转发、限速、丢包） | `tests/_t_apk_tun_real.py` |
| APK 边界（拒连、黑洞、超 int 参数） | `tests/_t_apk_edge.py` |
| Windows 全功能 | `tests/_t_win_full.py` |
| 版本真值一致性 | `tests/_t_version.py` |
| 发布数字真值（README 的字节数 / SHA-256 / 套件数） | `tests/_t_release.py --online` |
| 测试期望来源（防「改实现 → 改期望 → 绿」） | `tests/_t_expect.py` |
| 变异测试（测试能不能抓住改坏的实现） | `tests/_t_mutation.py`（抽样 99 个变异体，约 4 分钟） |
| 崩溃一致性（写注册表途中被 kill） | `tests/_probe_crash.py`（20 个场景，约 20 秒） |
| Windows 浸泡（RSS / 句柄 / 线程斜率） | `tests/perf/soak.py --minutes 30`（短跑自检用 `--minutes 1`） |

变异探针会把 `WN_TEST_TIMEOUT` 收到 5 秒：被改坏的循环条件经常变成死循环，
默认 30 秒会让一轮变异跑一小时。正常测试不受影响（默认仍是 30 秒）。

约定：
- 真机脚本必须在**VPN 已授权、`tun0` 已建立**后跑，否则流量绕过 TUN，
  限速/时延全部失真（表现是「稳态采样 0 个点、速率等于直连」）。
- 脚本会自己重建 `adb forward tcp:18899 tcp:8899`；设备后台冻结时先
  `adb shell am start -n com.weaknet.app/.MainActivity` 再跑。
- `tests/_t_apk_stab.py`（并发 / 长稳）依赖 `tests/_svc_all.py` 常驻提供
  9126 下载源；服务没起会**立即以退出码 2 报错**，不再让每个探针挂到
  100s 超时后伪装成数据面故障。启动方式：`python tests/_svc_all.py`。
- `tests/_t_phone_tun_e2e.py` 已自带 9126 / 9130 两个回显服务，
  不需要外部 `_svc_all.py`；端口被占用时直接复用。

## 5. 历史脚本

`tests/_t_*.py` 共 70 余个，包含早期逐项验证与一次性探针。**新增测试请写进
`tests/test_*.py`（pytest 收集）**，不要再加 `_t_` 脚本；旧脚本保留作为历史证据，
不再维护参数兼容性。清理时按前缀成组归档（`dev` / `combo` / `note` / `apk` /
`win` / `share` / `usb`），不要逐个删。
