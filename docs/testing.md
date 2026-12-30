# 测试入口

## 「全量」的统一口径（先读这一节）

过去把 `pytest` 默认套件叫「全量」，导致多次「pytest 全绿、推送后才在产物/线上
发现问题」—— 那些门禁根本不在 pytest 的收集范围里（`python_files = test_*.py`
不收 `tests/_t_*.py`，产物要重打、线上要 token、真机要设备）。现在**全量是分层的**，
可执行清单只有一个：

```bash
py -3 tools/check_all.py --list                       # 打印全部分层与命令
py -3 tools/check_all.py --layer local                # 本地确定性全门禁（默认，CI 必过）
py -3 tools/check_all.py --layer local,artifact       # 多层组合
py -3 tools/check_all.py --layer all --skip-mutation  # 全部可自动层
```

| 层 | 内容 | 条件 / 跳过语义 |
|---|---|---|
| `local` | EOL + Python 3.8 兼容（语法 + 常用 3.9+ API）+ ruff + bandit + 期望来源登记 + 测试 marker 归属 + 测试资产登记 + 5 契约（版本/规格/API/职责块/打桩运行时）+ 崩溃一致性 + keep-alive 定向 + 关窗收尾 + 全量 pytest（覆盖率门槛 94）+ 关键新模块单文件覆盖率下限 | 无外部依赖，CI 必过 = 日常所说的「全量」（CI 已逐项覆盖这 18 项） |
| `java` | Java 纯 JDK 单测 40 套（`tools/check_java.py` 包装 `android/_jw/run.sh`）+ 桌面真实 `org.json` 桥接测试 + JaCoCo 覆盖率下限 + Python↔Java 黄金样本对拍 + 门禁自证（故意改坏必红） | JDK + android.jar + `python tools/fetch_test_jars.py` 拉的测试专用 jar（不进 APK）；CI lint-and-java 必跑 |
| `artifact` | `_t_version --require-artifacts` + `_t_exe_behavior` + `_t_exe_fresh` + `_t_exe_smoke` + `_t_exit_residue_win`（W1~W5）+ `_t_gui_takeover_closed_loop_win`（GUI 动作入口→接管→数据面耗时→还原） | 需先重打 EXE，缺产物 SKIP 不算失败但要说明；后两项会临时接管系统代理（脚本内自行还原），故不进 `local`；加 `--exe-only` 时首项换成 `_t_version --require-exe`（EXE 缺失仍必 FAIL，APK 缺失跳过，APK 存在则照常校验） |
| `mutation` | `_t_mutation --min-score 85`（164 变异体，约 8 分钟） | 慢，可 `--skip-mutation`，但夜间与发版 job 必跑 |
| `perf` | `pytest -m perf`（相对 runner 基线的带宽/时延判定） | 需基线文件 + 同机指纹；受噪声影响，CI 都不做 PR 阻断，不进 all |
| `release` | `_t_release` 离线 R+L；`--online` 联网 A；`--strict` 发布强校验 | GITHUB_TOKEN + 网络 + 已发版；联网/strict 默认 SKIP |
| `device` | 跨端行为语义对拍 / 闭环真流量跳段 / APK TUN 数据面 / 手机代理 E2E / 控制接口真机 / USB 接管真机（6 项可执行）+ 指定 `--dual-serial` / `ANDROID_SERIAL_2` 时追加 `tools/dual_device_check.py` 双机联调 + 七相位 / 浸泡 / 真休眠 / 旧版对照（只列不跑） | `ANDROID_SERIAL` 对应状态精确为 `device` 的设备才执行（offline/unauthorized 不算在线），无设备逐条显式 SKIP；子脚本以退出码 **77** 报环境不满足（如 D-B 无 `nc`/`timeout`、缺 EXE、APK 控制口未就绪）记为 **SKIP 而非 FAIL**，但明确写入跳过清单不算覆盖；**EXE 产物存在却起不来控制口属于启动失败判 FAIL**（不再当环境 SKIP 放过）；进层前快照 forward/reverse 与 `preset_key`/`limit_on`/`vpn_active`，退层后（`try/finally` 停唤醒线程并）恢复；进 `--layer all`，不进默认 `local` |

双机联调与 CI 纯 EXE 产物层用法：
```bash
py -3 tools/check_all.py --layer artifact --exe-only                 # 只打了 EXE 的环境（CI artifact job 同口径）
py -3 tools/check_all.py --layer device --dual-serial <第二台序列号>  # 单机 6 项 + 双机 13 项联调
py -3 tools/dual_device_check.py --serial-a <DA> --serial-b <DB>      # 单独跑双机联调（也可用 ANDROID_SERIAL / ANDROID_SERIAL_2）
```
> 真机隔离约定：device 脚本把 `WeakNet.exe` **复制到临时目录**再启动（打包后 `_app_dir()` 取 `sys.executable` 目录、无视 `cwd`），adb 一律显式 `-s` + 动态空闲端口 forward/reverse 并在 `finally` 自拆，测试组合删除放 `finally`；双机收件箱清理走 `/api/inbox/resolve`（`action=keep`）并回读核对差集清零，不 `force-stop` 用户 App。
> 守屏约定：ColorOS 一息屏就冻结 App 进程（`OplusHansManager freeze uid scene: LcdOff`，端口仍 LISTEN 但不回包），跑超过 60s 的脚本必须守屏——`_t_phone_proxy_e2e.py` / `_t_apk_tun_real.py` / `test_device_api.py` 用 `_device_awake.keep_awake`，`_t_behavior_parity.py` / `_t_closed_loop_live.py` 起跑前发 `KEYCODE_WAKEUP`（单次 <30s）；双机 `tools/dual_device_check.py` 对冷启动 UDP 发现做 15s `wait_peer` 轮询。

> `--layer all` = local + java + artifact + mutation + release + device（`AUTO_LAYERS`），
> 不含 perf（需基线、受噪声影响）；其中 device 在无 `ANDROID_SERIAL` 时逐条显式 SKIP
> （0 条执行命令、不算覆盖、不影响退出码），artifact 在缺 `WeakNet.exe` 时对应项 SKIP。
> `--layer` 的目标集不含「跳过即失败」强约束，正式发版须看跳过清单确认真机项确实跑过。
>
> **`check_all.py` 会给 pytest 自动加唯一 `--basetemp`**：pytest 默认在结束时清空
> `%TEMP%/pytest-of-<user>/`，用例多时一次删几百个文件会触发本机安全钩子的批量删除
> 确认，**把退出码从 0 改成 1**（perf 层实测：6 passed 却判 FAIL）。显式 basetemp
> 不被 pytest 删除，残留落在 `_tmp/pytest_env/basetemp_*`，由用户统一清 `_tmp`。
> 同理 `tools/check_java.py` 的输出目录也放 `_tmp` 且不做事后清理。
>
> CI（`.github/workflows/perf.yml`）触发：`push`（master）、PR、每日 schedule、release。
> `lint-and-java` 先 `tools/fetch_test_jars.py` 再 `tools/check_java.py`（40 套 + JaCoCo 覆盖率 +
> 跨语言黄金样本对拍 + 门禁自证）；`py38-syntax` 跑真 3.8 的 `check_py38.py` 与
> `py38_runtime_smoke.py`；`py312-compat` 跑 `-m "unit or integration"`；`unit-tests` 追加
> `check_critical_cov.py`；`artifact` 在 windows runner 重新打包 EXE 并跑 `check_all.py --layer artifact --exe-only`（6 项全跑，首项只强制要求 EXE，不要求本 job 未构建的 APK）；
> `mutation` 在 push/schedule/dispatch/release 触发；`device` 层已可执行并进 `--layer all`，
> 但 CI runner 无 `ANDROID_SERIAL`，会逐条显式 SKIP（不算覆盖），真机需本地设备在线时跑
> `py -3 tools/check_all.py --layer device`。

下文第 1~4 节是各层的**具体入口与踩坑说明**；「全量」一律指上表的 `local` 层起，
不再单指 pytest。变更影响矩阵见 [CONTRIBUTING.md](../CONTRIBUTING.md#变更影响矩阵改了--必须补跑什么)。

下面按区域展开具体入口（分层口径以上表为准）。**日常改动至少跑 `local` 层**，真机层按需。

## 1. 单元 / 集成回归（本机 75~100 秒，随负载浮动）

```bash
py -3 -m pytest -q                 # 默认排除 perf 与 device
py -3 -m pytest -m unit -q         # 只跑纯逻辑
py -3 -m pytest -m integration -q  # 只跑真实 socket 链路
```

分层标记定义在 `pytest.ini`：`unit` / `integration` / `perf` / `device`。

### 按区域拆开的用例文件（2026-12-09）

下面这些组原来各是一个大文件，现已按分节拆成兄弟文件。**本文其他地方提到的主文件名
仍然指整组**，例如「系统代理的异常分支在 `test_unit_sysproxy.py`」说的是这一组，
不一定就在主文件里：

| 主文件（保留） | 兄弟文件 | 共享辅助 |
|---|---|---|
| `test_gui_callbacks.py` | `test_gui_cb_{scenes,combo,notes_share,usb,scope,params,startup,window,defensive}.py` | `_cb_probe.py`、`conftest.py` 的 `cb` |
| `test_report_gen.py` | `test_report_gen_{redact,regress}.py` | `_report_gen_support.py` |
| `test_unit_sysproxy.py` | `test_unit_sysproxy_{pac,edges}.py` | `_sysproxy_fakes.py` |
| `test_unit_engine.py` | `test_unit_engine_protocol.py` | 各自自带辅助 |
| `test_unit_usb_phone.py` | `test_unit_usb_phone_{takeover,watch}.py` | `_usb_fakes.py` |
| `test_integration_share_engine.py` | `test_integration_share_engine_{push,discovery}.py` | `_share_engine_support.py` |
| `test_unit_keepalive_relay.py` | `test_unit_keepalive_relay_recovery.py` | `_keepalive_relay_support.py` |
| `test_integration_keepalive.py` | `test_integration_keepalive_inject.py` | `_keepalive_support.py` |
| `test_unit_usb_takeover.py` | `test_unit_usb_takeover_{recovery,residue}.py` | `_usb_takeover_support.py` |
| `test_unit_share.py` | `test_unit_share_{rules,discovery}.py` | `_share_unit_support.py` |
| `test_integration_ctrl.py` | `test_integration_ctrl_{malformed,regress}.py` | `_ctrl_support.py` |

`tests/_t_expect.py` 的 `SOURCES` 登记的是每个实际文件；拆完只改主文件不改兄弟文件
会触发 X1。夹具从 `_*.py` 模块 import 进 `test_*.py` 会被 ruff 误判 F811/F401，
已在 `ruff.toml` 定点豁免。

耗时不是一个固定值：**最慢的单项是
`test_integration_concurrency.py::test_profile_swap_never_exposes_empty_dict`，
它要跑 400 次「切场景 + 等事件循环回话」，实测 16~28 秒，完全看当时机器负载**。
机器一忙，总耗时就从 75 秒涨到 100 秒 —— 这是负载，不是回归。
要判断是不是真的变慢了，看 `--durations=15` 里除它之外的项。

另外 `pytest.ini` 里已经有 `-q`，命令行再写 `-q` 就是 `-qq`，
**汇总行（`N passed in Xs`）会被压掉**，只剩进度点。要看数字就别再加 `-q`。

### 覆盖率

```bash
py -3 -m pytest -q --cov --cov-report=term-missing --cov-report=html:htmlcov
```

口径由 `.coveragerc` 定义：**只统计生产模块**（`weaknet.py` / `gui_*.py` /
`report_gen.py` 等），排除 `tests/` 与 `tools/`。不排除的话测试代码自己
覆盖自己，总数会从 60% 虚高到 72%，看不出真正的盲区。

**当前实测（2026-12-30 v1.1.33 发布包复测）：生产模块 94.41%**（含分支，
11715 语句 / 580 缺失 + 3770 分支 / 254 半分支，2014 passed / 2 skipped / 24 deselected；
期望来源 145 模块 / 4792 断言 / 23 镜像；`local` 层 18/18 PASS；2026-12-30 `device` 可执行层 D-A 7/7（含双机 13/13）、D-B 5 PASS + 2 SKIP（TUN 因 ROM 缺 `nc` 返回 77 + 未指定双机）；变异 153/164 = 93.3%；上一轮第二批修复后为 94.39% / 2011 passed / 145 模块 4779 断言）。
历史基线（2026-12-21）：94.26%（10251 语句 / 519 缺失 + 3170 分支 / 225 半分支，1838 passed；
期望来源 136 模块 / 4150 断言 / 22 镜像；`local` 层 17/17）。
历史基线：2026-12-09 为 92.11%（1366 passed），拆分后 92.32%（1398 passed），
2026-12-11 补测后为 92.70%（8206 语句 / 1411 passed），2026-12-12 为 93%（1426 passed），
2026-12-14 v1.1.29 为 92.56%（1460 passed），2026-12-16 v1.1.30 为 92.52%（1477 passed），
2026-12-16 补测异常/边界路径后为 94.87%（1584 passed），
再补断言式验收工具后为 94.85%（1595 passed），
2026-12-17 落地 P1/P2/P3 能力（规则层 / 连接级故障 / 7 个 CLI 工具）后为 94.89%
（1638 passed；缺失行 391 / 分支未全 176，新增模块 `wn_rules.py` 95%）；
同日补 P0-1 整机接管（`wn_tun.py` 90%，新增 43 条用例）后为 94.39%（1681 passed）；
再补覆盖率第三档（`test_unit_coverage_tier3.py` 28 条，notes 84→87%、share 87→92%、
usb 89→91%）后为 94.70%（1709 passed；期望来源 127 模块 / 3822 断言 / 22 镜像）；
同日收尾能力落地（规则 GUI / 实时曲线 / 甘特图 / i18n 运行时 + 工程化遗留）后为
94.35%（1755 passed；132 模块 / 3922 断言；`test_unit_gui_views_tier4.py` 假 widget
直驱 Tk 视图路径）；再落地产品缺口第一批（CI 自动化 / 报告 HTML+CSV / 画像反推）
新增 4 个测试文件后为 94.24%（1762 passed；期望来源 136 模块 / 3993 断言 / 22 镜像）；
2026-12-18 复查补漏（GUI 导出 HTML/CSV 入口 + 画像输出可下发结构，+2 条断言）后为
94.25%（1763 passed + 1 已知 flake；136 模块 / 4006 断言 / 22 镜像）；
2026-12-18 晚损伤分布 + 闭环触发后为 94.02%（136 模块 / 4070 断言）；
2026-12-19 界面说明 + 两轮从零复查修复后为 94.09%（1816 passed；136 模块 / 4095 断言 / 22 镜像）；
第三轮全版本复查（修 SVG 转义、打包术语表、Android 动态参数数、两条概率性丢包断言）后
为 94.09%（1818 passed；136 模块 / 4105 断言 / 22 镜像）；
2026-12-20 第五轮从零复查（并发锁重试、双端闭环阈值 NaN、CSV 原值、规则校验、CLI 坏输入防御、
长尾抖动文案对齐）后为 94.26%（1837 passed；136 模块 / 4141 断言 / 22 镜像）；
2026-12-21 新增 3 支默认闭环组合与 Android 详情样式测试后为 94.26%（1838 passed；136 模块 / 4150 断言 / 22 镜像）。
CI 的 `unit-tests` job 用 `--cov-fail-under=94` 防倒退；当前 94.41% 余量约 0.41 个点。
全局门槛会掩盖单模块盲区，`local` 层另跑 `tools/check_critical_cov.py` 对关键新模块设
行/分支下限（只升不降，2026-12-29 实测值）：`wn_config_tpl.py` 96.4%/93.0%（下限 94/90）、
`usb_autorestore.py` 93.7%/94.2%（91/90）、`wn_identity.py` 99.5%/98.1%（97/95）、
`report_gen.py` 98.9%/97.1%（96/94）、`gui/chart.py` 86.5%/88.2%（85/85）。

> **拆分后模块基准变了，别再按旧文件名读这张表。** `weaknet.py` 已从整块引擎降为
> **440 行门面**，业务分散到 28 个 `wn_*.py`。当前覆盖率较低的模块是
> `wn_client.py` 86%、`gui/actionbar.py` 87%、`gui/rules.py` 87%、`gui/notes.py` 88%、
> `weaknet.py` 89%、`weaknet_gui.py` 89%、`wn_tun.py` 90%，其余未满 100% 的模块都在 91% 以上
> （`usb_phone.py` / `usb_transport.py` / `gui/theme.py` / `wn_session.py` /
> `wn_identity.py` / `update_check.py` 等 20 个文件已 100%）。剩余缺口多是
> **真机 adb / 真窗口几何 / 防御性 except 兜底**，硬补会引入脆弱测试（断言打在
> mock 上），保持现状（见下节）。
> 历史补测过程（v1.1.27 拆分前）见 `docs/verification.md` 的对应版本段。

`weaknet_gui.py` 与 `gui/*` 的覆盖不是「界面没法测」：建窗、点按钮、关窗都在
`tests/_gui_callbacks_probe.py` 里真跑过（自定义参数、导出报告、系统代理、
局域网开关、限速总开关、退出还原、快捷键守卫、左栏滚轮、自定义场景与组合的
增删边界、刷新兜底），另外在 `tk scaling` 1.0 / 1.25 / 1.5 / 2.0 四档下用同一把
尺子复测布局（`test_gui_layout.py`；2.0 档曾让两个预设按钮顶出左栏 36px，现在
按钮按像素折行、列数按字体实测决定）。剩下的是**只有真进程启动才会走到的**
`main()` 里的 Tk 分支与 `engine()` 线程体（真绑端口、真跑事件循环），以及几处
只能靠「控件已销毁」才触发的 `except`。

**本机大屏测不到「小屏 + 大字体」的塌缩。** 2026-12-10 的夜间 CI（1024x768
runner）红了两个 job，根因是同一处：窗口被屏幕夹到 678px 高、字体再放大 1.5/2.0
后，右栏 USB 卡的请求高度涨到 348/453px，把「事件日志」压成 **9px**（2.0 档直接
不再映射）。本机 1920x1080 上窗口能建满 860px，这条路径永远走不到 —— 所以探针
留了 `WN_GUI_H=678` 覆盖口（在 App 按屏幕重算 geometry 之后二次夹取，否则无效）：

```
WN_GUI_H=678 py -3 -m pytest tests/test_gui_layout.py -q    # 复现 runner 的可用高度
```

修法不是放宽断言，而是右栏改成 grid 两行按权重分配：日志先保 6 行，USB 卡取
剩余高度并把自己的内容放进滚动容器；连「USB 卡自然高度 + 日志 6 行」都放不下时
（小屏 + 2.0 字体 + 展开诊断区），USB 卡整卡让位，日志独占右栏。

**子进程也要采集，否则「测了没记账」。** 默认口径只统计 pytest 本进程执行到的行，
而 `main()`、GUI 建窗、adb 调用恰恰只在子进程里跑 —— 它们会一直显示 0 覆盖，
看起来像「这块没人测」。`tests/support.py` 的 `subcov_*` 负责把子进程接进同一条
数据流：父进程测覆盖率时给子进程分配一个**以父数据文件名为前缀**的数据文件
（`Coverage.combine()` 按前缀 glob 找并行文件，名字对不上就永远合并不进来），
pytest-cov 收尾时自动并进总数。`main()` 那 47 行就是这么从 0% 变成有覆盖的。
子进程的 `omit` 必须转成绝对路径：它的 cwd 是测试临时目录，`.coveragerc` 里的
相对模式一条都匹配不上，辅助脚本会以 0% 混进报告。`tests/support.py` 的
`_subcov_omit()` 直接读同一份 `.coveragerc` 再拼成绝对路径，所以配置只有一处真源。
（`gen_icon.py` 已挪到 `tools/`，被 `tools/*` 覆盖，不再需要单列一行。）

**同一个数字要能复现，否则覆盖率没有意义。** 2026-12-05 踩过一次：同一条
`pytest --cov` 命令连跑三次得到 63% / 23% / 63%，看起来像代码退化，实际是
**测量不稳**——`test_gui_layout.py` 在 pytest 进程里建了 Tk 根窗口，随后
`test_gui_refresh.py` 再 `tk.Tk()` 时会间歇性抛
`couldn't read file ".../tcl8.6/auto.tcl"`（文件其实存在），而它把 TclError
当成「没有可用显示」`skip` 掉，7 个用例静默消失，`gui/scope.py` 就从 63%
掉到 23%，整套测试却还是绿的。

两条规矩，避免再被同类问题骗：

- **建窗的测量一律放子进程**（`tests/_gui_layout_probe.py` 就是这么做的），
  pytest 进程里只读它写出的 JSON。跨用例的 Tk 状态无法可靠清理。
- **`skip` 必须带上原始异常文本**。只写「没有可用显示」，真实原因就会被
  这句通用文案盖住，排查时只能靠猜——上面那个问题正是靠异常文本才定位到。

判覆盖率是否真的变了，看 `--cov-context=test` 记录的行级归属：

```bash
py -3 -m pytest -q --cov --cov-context=test
py -3 -c "from coverage import Coverage; d=Coverage().get_data(); \
print(sorted(d.contexts_by_lineno('gui_scope.py')[42]))"
```

某个用例本该覆盖的行突然只挂在别的用例上，就是「它被跳过」而不是「代码没跑」。

### 属性测试

`tests/test_prop_invariants.py` 用 hypothesis 断言「任意输入下都成立的性质」，
而不是枚举具体输入：

- CONNECT 目标解析：任意字符串不抛，端口必在 1..65535；
- 参数归一化：任意 dict 进来，字段必在 spec 区间内且幂等；
- 丢包模型：任意 (丢包率, 突发块数)，长跑命中率收敛到设定值；
- 延迟队列：写出顺序恒等于入队顺序，且不早于到期时间。

hypothesis 会自动缩小失败样例，报错信息里直接给可复现输入。
新增解析类 / 归一化类函数时，优先补一条属性断言，而不是再加十个手写用例。

写属性断言有个坑：**期望值必须按实现归一化之后的输入来推**。2026-12-05
撞到过一次——`_split_host_port` 会先 `strip()` 整串，属性测试却拿未 strip 的
原始串去算「方括号后面有没有垃圾」，于是随机生成到 `"0] "` 就断言
`host == ""`，而实现正确地返回了 `"0"`。本地有反例库时它记着这条、一直红；
CI 每次都是全新反例库，于是**红得很随机**。修法是对齐归一化（先 `strip` 再
推期望值），不是放宽断言。

`.hypothesis/` 是运行产物、不入库（见 `.gitignore`）：别人的反例库会掩盖
你自己代码路径下的新反例。

### 端到端旅程

`tests/test_e2e_journey.py` 真的起一个 WeakNet 进程（走 `weaknet.py` 的
`main()`：argparse、端口冲突顺延、`serve()`、日志落盘），然后按用户的操作
顺序走一遍：控制口就绪 → 经代理取一个本地 origin 的响应 → 下发带宽并开启
限速 → 同一个请求被压到设定速率 → 停止后立刻回到直连 → 进程退出后端口释放。
第二条用例复现「停止后再开启，参数不能被预设冲掉」。

它补的是进程内夹具（`conftest.engine`）到不了的那一段：夹具直接调 `W.serve()`，
跳过了参数解析与进程生命周期。浏览器那一侧用裸 socket 发 absolute-URI
（`GET http://host:port/path`，RFC 9112 §3.2.2）—— 不用 `urllib` 是因为
`ProxyHandler` 会按 `no_proxy` / 注册表把 `127.0.0.1` 直接绕过代理，测出来是直连。

系统代理那一段（接管 → 经代理仍能上网 → 解除 → 注册表逐字段逐类型还原）
会真的写本机注册表，**默认跳过**，要显式开：

```bash
WN_E2E_SYSPROXY=1 py -3 -m pytest tests/test_e2e_journey.py -q
```

CI 的 `unit-tests` job 里开着（runner 是一次性的）。用例自己会在 `finally`
里按接管前的快照无条件还原，不依赖被测代码的回滚。

### 验证链补强（产物 / 报告 / 交叉状态）

覆盖率过了 90% 之后，剩下的缺口不在「有没有测」，而在「测出来的东西对不对」。
这一组把验证链上几个断点接上：

- **报告数字端到端对拍**（`test_report_e2e_numbers.py`）：真发三条已知长度的
  请求穿过进程内引擎，用 GUI 导出报告的同款入口 `W.status_payload()` 取快照，
  再核对报告正文的「本次连接数 / 本次下行字节 / 测试会话」逐行等于快照里的
  实测值 —— 而不是照抄实现常量。另有一条验「测完点停止，报告仍写最后一次
  真正生效的场景」。
- **交叉损坏态**（`test_integration_cross_state.py`）：存档半截 JSON + 系统代理
  记账版本不认 + 接管锁挂死 PID 同时存在时，首启残留清理不崩、指向死端口的
  代理开关被关掉、死 PID 的锁被清掉。另有「组合播到第 2 段时系统校时跳变」
  的自动化对拍（休眠脚本只模拟连接全死，校时这一半原来只能靠真人）。
- **真实 ctypes 反查**（`test_unit_proc_lookup_ctypes.py`）：不 mock 系统 API，
  用当前进程自己的 PID 和监听端口作已知真值，真跑 `GetExtendedTcpTable` /
  `Process32FirstW` / `OpenProcess`，把网络字节序、64 位 HANDLE、查名失败降级
  这些历史根因钉住（非 Windows 整体跳过）。
- **跨平台 locale**（`test_unit_locale_robustness.py`）：AST 钉住「所有文本文件
  都显式 `encoding=`」，再在受控子进程里把默认编码换成 cp1252，验证含中文的
  存档仍按 UTF-8 读出。多显示器负坐标 / 非管理员权限需要真实桌面，见下节手动项。
- **采集准确性**（`test_integration_collection_accuracy.py`）：让已知长度的字节真
  穿过引擎，与 `G.bytes_*` / `G.conns_total` / `G.fault_cum` **精确**对拍，覆盖
  明文 HTTP 请求头、直通连接的请求体与下行、keep-alive 后续请求的故障注入。
  这一层抓到 4 个「流量真发生了、报告里却是 0」的记账缺口（详见
  `docs/verification.md` 的采集审计一节）；断言一律精确到字节而非 `>=`，
  否则「请求体漏记」会被请求头的字节蒙混过去 —— 变异测试实测抓到过这个假绿。

**产物级**验证不进默认 pytest（依赖打包产物）：`tests/_t_exe_behavior.py` 把
EXE 复制到临时目录后以 `--headless --ready-file` 跑真进程，断言空主机 URI 400、
控制口顺延撞代理口不再 EADDRINUSE、双开第二个让路。这一层抓到过一个真实
缺陷：CLI 的 `find_free_port` 加了 `exclude`，但 EXE 走的 `weaknet_gui.py`
`pick_ports()` 没加，源码测试全绿而产物仍有端口碰撞；现在两条路径双向对齐，
并由 `_t_mutation.py` 的定点变异体（还原这三处修复 + GUI 顺延）验证会对应用例变红。

`tests/_t_real_client.py` 用系统 `curl.exe` 而非裸 socket 穿代理：常规 GET /
Range / 分块响应 / POST 请求体 / 限速对照都验字节完整，`--browser` 额外跑
Edge headless 取页面（补裸 socket 测不到的真实客户端行为）。

### 界面布局

`tests/test_gui_layout.py` 真的建主窗（放到屏幕外，映射但不可见），量每个控件的
实际几何，再断言那些**不依赖字体度量**的性质：可见控件都在客户区内、同一父容器
下的兄弟控件不互相重叠、子控件不溢出父容器、按钮都有文字且尺寸够点、顶栏在范围卡
上方、左栏在右栏左边、折叠的「连接与本机设置」展开后仍在窗内且不压统计行。

不断言具体像素：换 DPI / 字体后 852px 会变成 1065px，那种基线一换机器就红，
最后只会被改成 `assert True`。要人工看一眼布局：

```bash
py -3 -m pytest tests/test_gui_layout.py -q            # 顺带写 _tmp/gui_layout_snapshot.json
WN_GUI_SHOT=1 py -3 -m pytest tests/test_gui_layout.py -q   # 再存一张 _tmp/gui_layout_shot.png
```

> 布局检查只覆盖「同一父容器内的兄弟」重叠。跨子树的压盖（一个控件盖到表亲身上）
> 不查 —— 那类问题几乎总是先表现为父容器被撑破，由「子控件不溢出父容器」兜住；
> 全量两两比对会在滚动区、覆盖层上产生大量误报，得不偿失。

### 界面回调

布局管「排得对不对」，`tests/test_gui_callbacks.py` 管「点了之后发生了什么」。
它按用户真实操作顺序走一遍：选场景 → 开组合编辑器 → 保存（含三种被拒的情形）→
加段到上限 → 删段 → 删除组合 → 快捷键窗 → 参数说明窗 → 组合说明窗 →
环境共享面板（改名 / 设 PIN / 允许旧版 / 推送失败 / 收件箱三选一）。

181 条用例按「用户在做哪件事」拆成 10 个文件：本文件只剩**探针自身的契约**
（185 步一步不少、没有步骤吞异常、5 段上限是产品定的），其余在
`tests/test_gui_cb_{scenes,combo,notes_share,usb,scope,params,startup,window,defensive}.py`。
探针跑一次 185 步要几十秒，所以 `cb` 夹具放在 `tests/conftest.py`、按 session 共用
一份（实现与理由见 `tests/_cb_probe.py`）；按单文件跑时同样只跑一次。

断言的全是**可观察的后果**，不是像素：组合有没有真的进存档、被拦下来时提示说的是
第几段、窗口标题从「编辑」变没变成「新建」、再点一次「！」窗口收没收起、
「保留本地」之后本地参数有没有被动过。对话框与「另存为」输入框都打了桩，
断言判的是**弹的是哪一句**。

测量同样在子进程里做（`tests/_gui_callbacks_probe.py`），并且接进了覆盖率采集。
每个 Toplevel 建完立刻挪到屏幕外且不泵事件循环，所以测试跑起来不会闪窗。

改这些断言之前先跑负对照：

```bash
py -3 tests/_t_cb_negctl.py          # 149 个「用户能看见的毛病」变异，要求全被抓到
py -3 tests/_t_layout_negctl.py      # 布局的 8 个变异
```

它把探针记录的事实逐项改坏（组合没落盘、上限失效、删除不问、窗口叠了两个、
「保留本地」却改了本地参数……）再喂给真实断言。任何一个变异没被抓到，就说明那条
断言已经失去判别力 —— 这比覆盖率下降危险得多，因为它不会让任何东西变红。

> **性能基线含 `spec_hash` / `version` / `build`**：这三项任一与当前构建不一致时，
> `tests/perf/baseline.py` 的 `compare()` 返回 `stale-baseline`（不判 ok/fail）并提示重刷 ——
> 参数或版本变更后历史中位数已不可比。重刷：`WN_PERF_UPDATE_BASELINE=1 py -3 -m pytest -m perf`；
> 不要手改 `tests/perf/_perf_baseline.json` 里的数字。
> 2026-12-16 已按 v1.1.30（`spec_hash bd88b72a`）在本机重刷仓库基线，`pytest -m perf`
> 不再全部落 `stale-baseline`；换机器 / 换 Python 版本仍按指纹判 `different-machine`（只提示不判定）。
>
> **跑 perf 不会写历史归档（2026-12-12 修正）**：`test_slow_callbacks.py` 原先每次运行都
> 覆盖已跟踪的 `tests/perf/archive/v1.1.16/slow_callbacks_2026-11-13.json`，改掉 date/purpose，
> 并在 Windows 上把换行写成 CRLF —— 跑一次 perf 就让 `check_eol.py` 变红。现在默认只测量、
> 不落盘，需留档时显式 `WN_PERF_ARCHIVE=1`，且所有基线/归档写入都固定 `newline="\n"`。

## 2. 静态检查

```bash
py -3 tools/check_py38.py          # Python 3.8 兼容（语法 + 常用 3.9+ API；README 声明 3.8+）
py -3 -m ruff check .              # E/F：未定义名、未使用导入、语法级问题
py -3 -m bandit -c bandit.yaml -r . -q   # SAST：urlopen 来源 / subprocess / 绑 0.0.0.0
```

`check_py38.py` 用 `ast.parse(feature_version=(3, 8))` 拦住 3.10+ 才合法的语法
（match、括号化上下文管理器等），并额外扫描常用 3.9+ API（`asyncio.to_thread`、
`str.removeprefix`、`functools.cache`、`math.lcm`、`zoneinfo` 等）——这些语法能过
3.8 的 `ast.parse`，但运行时会 `AttributeError`。扫描只覆盖低误报的一小撮，不是
穷举；完整差异仍需真跑 3.8。CI 的 `py38-syntax` job 与本脚本共用同一入口
（2026-12-16 起不再在 workflow 里内联一份语法检查），本地 `local` 层也跑它。

只开 `E`、`F`，不做风格强制。`tests/_*.py` 是探针脚本，排版类规则已豁免；
`F821`（未定义名）在所有文件上仍然生效。

bandit 与 ruff 同一个 CI 步骤，扫的是「用法」而不是语法。2026-12-04 首次全量
扫描的 170 条告警已逐条定级清零（其中 138 条是清理路径上的 `try/except/pass`），
跳过规则与 11 处行内 `nosec` 的理由见 [静态安全扫描](sast.md)。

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

40 套测试类，覆盖令牌桶、延迟队列、乱序注入、丢包分布模型、参数夹取、MTU、
组合计划、控制口 Host 校验、代理目标拦截、共享鉴权、HTTP 行长度上限、
生命周期防假接管与通知权限补偿决策（`_TakeoverGuardTest`）、报告多格式与停止态
草稿（`_ReportExportFormatsTest` / `_DraftStoreTest`）、配置模板与实时 RTT 曲线 SVG
（`_ConfigTplTest` / `_ChartSvgTest`）、真实 `org.json` 桌面桥接与 `ConfigTpl.readUtf8`
（`_ConfigTplIoTest`）等。CI 的 `lint-and-java` job 会先 `python tools/fetch_test_jars.py`
拉取测试专用 jar（`android/_jw/lib/`，不进 APK），再跑同一份脚本；`tools/check_java.py`
在套件之后串联 JaCoCo 覆盖率下限（产品类整体行 25.1% / 分支 30.6%，8 个关键类单列下限）、
`tools/check_cross_lang_parity.py` 黄金样本对拍（18 项；原 2 项 trigger 跨端差异已于 2026-12-30 修复，现 `KNOWN_DIVERGENCES = {}` 零白名单差异）与
`tools/check_java_gate_selfcheck.py` 门禁自证（故意植入越界检查变异必须让测试变红）。

套件清单以 `_jw/run.sh` 的 `for T in ...` 为唯一来源：`tests/_t_release.py` 会
双向核对「清单里写的」与「磁盘上有的」，新增测试文件忘了列入会被它判失败 ——
那种情况下测试永远不跑，而 CI 依然全绿。

### 最低支持版本（minSdk 24 / Android 7）怎么验

本机跑不了 Android 7 模拟器：`HypervisorPlatform`（WHPX）与 `Hyper-V` 两个
Windows 功能都是 Disabled，开启需要管理员权限并重启；而 HAXM 在有 VBS 的机器上
本来就用不了。纯软件模拟（`-accel off`）启动 API 24 镜像要十几分钟，跑一次冒烟
没有可用性。所以 API 24 的兼容性用**静态检查**保证，比跑一次模拟器更持久：

```bash
android/sdk/cmdline-tools/latest/bin/lint.bat \
  --sdk-home android/sdk \
  --check NewApi,ObsoleteSdkInt \
  --sources android/src --resources android/res \
  --classpath android/sdk/platforms/android-34/android.jar \
  --libraries android/sdk/platforms/android-34/android.jar \
  android
```

- `NewApi`：调用了高于 minSdk 的 API 且没有版本分支 → 在 Android 7 上直接
  `NoSuchMethodError`。**这一条正是模拟器才能发现的那类问题**，lint 在编译期就查。
- `ObsoleteSdkInt`：`SDK_INT >= 23` 这类恒真判断（minSdk 已经是 24）。
  2026-12-05 清掉了 4 处（`FloatWindow` / `NetService` / `VpnNetService` / `SettingsSheet`）。

负对照：往 `android/src` 里临时放一个 `new NotificationChannel(...)`，上面这条命令
必须报 `Call requires API level 26 (current min is 24)` —— 确认它不是「什么都没查」。

全量 lint（不加 `--check`）还有 89 条告警，逐类定级后**都不改**：

| 类别 | 条数 | 为什么接受 |
| --- | --- | --- |
| `SetTextI18n` | 多数 | 单语应用，文案硬编码在代码里、与 `spec.json` 的中文真值同源；抽成资源反而多一份要同步的真值 |
| `RtlHardcoded` | 2 | 不做 RTL |
| `IconLauncherShape` / `IconLocation` / `MonochromeLauncherIcon` | 8 | 图标是自绘的圆角方块，不走自适应图标那套 |
| `DefaultLocale` | 28 | 只影响显示（悬浮窗 `1.5MB/s`、日志里的 `%.1f`），**协议路径不用 `String.format`**，JSON 全是手拼的 |
| `QueryAllPackagesPermission`（error） | 1 | 功能必需：要列出全部应用才能选「接管谁」；APK 走 GitHub 分发，不受 Play 的该权限限制 |
| 其余（`StaticFieldLeak` / `ClickableViewAccessibility` / `OldTargetApi` 等） | 各 1~5 | 单 Activity + 长驻 Service 的结构决定，逐条看过不构成实际泄漏 |

真机覆盖仍是 Android 13（API 33），见下一节；两端相差 9 个 API level，
`minSdk 24` 的静态保证 + API 33 的实机验证合起来覆盖「太老崩 / 太新不适配」两头。

## 4. 真机 / 真网络（需要设备或外网）

按用途选一个入口，不要挨个跑：

| 场景 | 入口 |
|---|---|
| 参数采集七相位（限速/时延/MTU/前提/完整性/资源） | `tests/_t_20261116_param.py all --rounds 3` |
| 闭环真实流量跳段（EXE + APK，丢包命中触发提前切段） | `tests/_t_closed_loop_live.py` |
| 时延专项复核（curl 精确计时 + 带截距线性拟合） | `tests/_t_delay_curl_verify.py` |
| APK TUN 数据面（透明转发、限速、丢包） | `tests/_t_apk_tun_real.py` |
| APK 边界（拒连、黑洞、超 int 参数） | `tests/_t_apk_edge.py` |
| Windows 全功能 | `tests/_t_win_full.py` |
| 版本真值一致性 | `tests/_t_version.py` |
| 发布数字真值（README 的字节数 / SHA-256 / 套件数） | `tests/_t_release.py --online` |
| 测试期望来源（防「改实现 → 改期望 → 绿」） | `tests/_t_expect.py` |
| 断言式验收（快照 → PASS/FAIL + CI 退出码） | `tools/weaknet_check.py`（`--url` 实时 / `--snapshot` 离线，`--assert` / `--measure` / `--rules`；0 通过、1 失败、2 输入错误） |
| 轨迹录制 / 回放（P1-6） | `tools/wn_trace.py record/plan/replay` |
| HAR 逐请求瀑布与指标（P2-7） | `tools/wn_har.py report/metrics --har <file>` |
| 轨迹 → SVG 曲线（P2-8） | `tools/wn_plot.py --trace <json> --out <svg>` |
| 跨会话 A/B 对比（P2-10） | `tools/wn_compare.py --a <json> --b <json> [--emit-measures]` |
| 配置模板导入导出（P3-11） | `tools/wn_config.py export/import`（默认只校验，`--apply` 才下发） |
| 长测事件时间线回溯（P3-12） | `tools/wn_timeline.py --log weaknet.log` |
| 术语表覆盖检查 / 翻译 CSV（P3-13） | `tools/wn_i18n.py check/csv` |
| 按目标主机/端口规则与连接级故障（P1-5 / P2-9） | `POST /api/rules`（Windows-only，opt-in 默认空规则；`wn_rules.py` 单测 + `test_integration_rules.py` 真实链路） |
| 变异测试（测试能不能抓住改坏的实现） | `tests/_t_mutation.py`（103 通用 + 52 扩展 + 9 定点 = 164 个变异体，约 8 分钟；`--min-score 85` 做门禁） |

> **定点变异必须随拆分迁移（2026-12-11 踩坑）**：`TARGETED` 里的 `old` 串写死了当时所在的
> 文件与调用形态。引擎拆成 `wn_*.py` 后 9 项里 8 项仍指向 `weaknet.py`，`build_targeted()`
> 的 `assert old in src` 直接让整个脚本**崩溃**（而不是分数下降）——反假绿门禁这样就静默
> 停摆了。迁移时不能只改文件名：`_count_bytes(ctx, "up", len(hdr))` 已重构成
> `write_block(s_writer, hdr, ctx, "up")`，调用形态变了，定点变异要按新形态重建（如删掉
> `write_block` 行换成 `pass`，或把经 `MeteredWriter` 的 `dl.submit` 换成裸 writer 直写以
> 模拟「数据照发但不记账」）。改完必须 `python tests/_t_mutation.py --list` 确认能列出全部
> 变异体，再跑 9 个定点项确认全 KILLED。当前基线 **153/164 = 93.3%**（无效 0，2026-12-29 扩展非引擎模块后实测；2026-12-30 v1.1.33 发布包复跑一致），9 定点全 100% KILLED；11 个幸存者为 8 个历史边界/等价变异 + 3 个默认参数等价变异（`wn_config_tpl.apply_plan` 的 `timeout=5`、`gui.chart.overlay_plan` 的 `pad=6`、`gui.chart.render_svg` 的 `width=640`）。
> 变异脚本内部调 pytest 时已加每次唯一的 `--basetemp`，并把子进程临时目录收进临时树；
> 否则在本机批量删除钩子下基线会卡在 pytest 清理阶段被误判为超时（2026-12-16 修复）。
>
> **写法约定**：`old`/`new` 用相邻字符串字面量分行拼接（每行一个 `\n`，保留源码缩进），
> 不要压成一整行 repr —— review 时需要逐行看出改了哪几行。改完可对照
> `_tmp/targeted_baseline.json` 做 `ast.literal_eval` 逐字比对，确保可读性整理没动语义。
>
> **打桩归属实测（2026-12-11 踩坑）**：`_t_patch_runtime` 的 NOTE「另有求值点未覆盖」
> 不全是良性提示，逐条查后有两条是真假绿：① 时钟夹具只打门面与 W/B/S/P/D，
> 但 `_sleep_step` 的段时长读 `wn_ctrl` 自己的 `import time` —— 把实现改回墙上时间
> 6 个时钟用例仍全过；补 `setattr(C, "time", shim)` 后立刻变红。② `engine` 夹具打
> `W.start_sharing` 无效，`wn_serve.serve()` 实际调 `SH.start_sharing()`，真共享照样
> 绑定 0.0.0.0；已补打 `wn_share.start_sharing`（两处均插桩实测确认）。
> 教训：**NOTE 要按「测试意图是否被实现路径实际走到」判，不能默认都是噪音**；
> 判断方法是定向变异 + 插桩，而不是看门禁 PASS。补打后 NOTE 从 10 条降到 9 条。
>
> **2026-12-12 又一例（can_bind）**：`test_first_start_with_all_three_states_corrupted`
> 只打 `W.can_bind`，但 `release_stale_sysproxy` 已下沉到 `wn_sysproxy`，其裸名
> `can_bind` 查的是 `wn_sysproxy.__dict__` —— 打桩无效，真实 `can_bind(18888)`
> 恰逢本机 adb 占用该端口返回 False，用例稳定失败（被误判成「旧实例还活着」）。
> 补 `setattr(sysproxy, "can_bind", lambda *a: True)` 后转绿。教训同前：**函数搬到
> 哪个模块，打桩就要跟到那个模块；且不要靠真实端口状态做断言前提**（端口被占就 flaky）。
| 崩溃一致性（写注册表途中被 kill） | `tests/_probe_crash.py`（23 个场景，约 30 秒） |
| Windows 浸泡（RSS / 句柄 / 线程斜率） | `tests/perf/soak.py --preset 24h`（1440 分钟，60s 采样）；短跑自检 `--preset short`（1 分钟，5s 采样） |
| 浸泡短跑基线（pytest 入口，perf 档） | `py -3 -m pytest -m perf tests/perf/test_soak_baseline.py`（写 `_tmp/soak_short_baseline.json`） |
| 休眠/唤醒后的恢复（半自动，需人合盖） | `py -3 tests/_t_suspend_resume.py`（`--real` 走真休眠） |
| 产物级行为回归（EXE 内嵌修复，需先打包） | `py -3 tests/_t_exe_behavior.py`（复制 EXE 到临时目录，验空主机 400 / 端口顺延不撞代理口 / 双开让路） |
| 真实客户端穿代理（curl + Edge，需系统 curl.exe） | `py -3 tests/_t_real_client.py`（`--browser` 额外跑 Edge headless） |

pytest 侧的真机用例分两组，都靠 `ANDROID_SERIAL` 门控（没设就整片跳过）：

```bash
set ANDROID_SERIAL=<adb devices 里的序列号>
py -3 -m pytest -m device tests/test_device_api.py -q   # 手机 App 的控制接口
py -3 -m pytest -m device tests/test_device_usb.py -q   # 电脑侧把手机接进代理
```

`test_device_usb.py` 断言的是一条**在任何 ROM 上都成立**的不变量：接管成功或
干净失败二者必居其一，且**不许留半配置状态** —— 失败必须说明卡在哪一阶段、
本次建的 `adb reverse` 必须撤掉、`http_proxy` 必须与接管前逐字段一致。
它不假设 `settings put` 一定能写进去：本机这台 ROM 缺 `WRITE_SECURE_SETTINGS`，
`connect()` 的成功路径根本跑不到，但「失败后手机还能不能上网」照样要验。
接管前想留个后路：`python tools/device_proxy_reset.py --snapshot <文件>`，
出事 `--reset <文件>` 一键还原（写不进去时会如实报告哪几项恢复不了）。

变异探针会把 `WN_TEST_TIMEOUT` 收到 5 秒：被改坏的循环条件经常变成死循环，
默认 30 秒会让一轮变异跑一小时。正常测试不受影响（默认仍是 30 秒）。

约定：
- 真机脚本必须在**VPN 已授权、`tun0` 已建立**后跑，否则流量绕过 TUN，
  限速/时延全部失真（表现是「稳态采样 0 个点、速率等于直连」）。
- 本表核心脚本（`_t_behavior_parity` / `_t_closed_loop_live` / `_t_phone_proxy_e2e` / `_t_apk_tun_real`）均已自建自拆**动态空闲端口** forward/reverse（不再占用固定 18899/18888/9126），其中 `_t_apk_tun_real.py` 会前置检查手机端 `nc` 与 `timeout`（缺失时返回 77 表示环境限制）；`_t_phone_proxy_e2e.py` 与 `_t_apk_tun_real.py` 运行全程守屏（`_device_awake.keep_awake`，防 ColorOS 息屏冻结 App 导致假失败）；早期未改造的 `_t_*.py` 探针若写死 18899 仍需注意端口冲突；
  设备后台冻结时先 `adb shell am start -n com.weaknet.app/.MainActivity` 再跑。
- `tests/_t_apk_stab.py`（并发 / 长稳）依赖 `tests/_svc_all.py` 常驻提供
  9126 下载源；服务没起会**立即以退出码 2 报错**，不再让每个探针挂到
  100s 超时后伪装成数据面故障。启动方式：`python tests/_svc_all.py`。
- `tests/_t_phone_tun_e2e.py` 已自带 9126 / 9130 两个回显服务，
  不需要外部 `_svc_all.py`；端口被占用时直接复用。

## 5. 剩余缺口盘点（2026-12-09 从零复检）

覆盖率 94%（2026-12-25 全量重采：11120 语句 / 597 缺失 / 3514 分支 / 271 部分分支）+ 验证链补强之后，剩余缺口按「能不能自动落地」分三类。
**结论：可自动落地的已经全部落地，剩下两类都不是「没做」而是「做不了」或「需长时」。**

### 已落地（本轮）

- **2026-12-12 补齐「全量编排」漏项**：把 CI 已有、但 `tools/check_all.py` 没编排的 5 类
  门禁写进分层入口 ——
  - `local` 增 Python 3.8 语法兼容（`tools/check_py38.py`，原仅 CI py38-syntax job）、
    崩溃一致性探针 `tests/_probe_crash.py`（原 CI unit-tests 必跑，却被误归到 device 只列不跑）、
    覆盖率门槛 `--cov-fail-under=90`（原仅 CI 带；2026-12-16 补测后提到 94）；
  - 新增 `java` 层（`tools/check_java.py` 包装 `android/_jw/run.sh`；当时文档误写 44 项，实际 30 套，现为 34 套；`WN_JW_OUT` 指向
    `_tmp/` 唯一目录，避开沙箱批量删除拦截；**不做事后清理**，否则删 class 文件会把退出码改成 1）；
  - 新增 `perf` 层（`pytest -m perf`，需基线、受噪声，故意不进 `all`）；
  - `artifact` 增 `_t_exe_smoke.py`（无控制台/GUI/控制口冒烟）。
  这几项此前「CI 在跑、本地全量不跑」，正是「本地全绿、推送后才红」的另一类来源。
- **采集准确性**（4 个记账缺口，见 `docs/verification.md` 采集审计一节）——
  记账统一收敛到 `weaknet._count_bytes`，7 条回归 + 4 个定点变异体。
- **会话增量口径**：一次性探针验过 4 次开关的 seq 单调递增、增量永不超累计、
  重开会话增量从 0 开始、空闲期增量不凭空增长、故障增量按会话重置 —— 7/7 通过，
  结论是现有实现正确，无需改动。
- **跨端对拍**：API parity 12/12、spec parity 25/0、Java 纯 JDK 34 套全过、
  真实客户端 curl 5/5、浸泡短跑无泄漏（RSS 斜率 +0.108 MB/min 在噪声内）。

### 需长时 / 需人工（不是遗漏）

| 项 | 入口（已备好） | 为什么不能自动 |
|---|---|---|
| 24h 浸泡 | `tests/perf/soak.py --preset 24h` | 要跑 1440 分钟；短跑自检已验脚本本身可用 |
| 真休眠唤醒 | `tests/_t_suspend_resume.py --real` | 必须真人合盖；模拟版（连接全死）已自动跑 |
| 多显示器负坐标 / 非管理员 / 真实 DPI 切换 | — | 需要真实桌面环境 |
| 真跨端活体对拍 | — | 需同一 payload 同时打 PC 与手机逐字节比对 |

### 覆盖率上的「假缺口」

按 v1.1.29 实测（覆盖率明细见全量门禁日志）：`usb_phone.py` 84%、`update_check.py` 94%、
`text_layout.py` 97%、`gui/text.py` 99%。前两者剩下的缺口是**外部依赖**（真机 + adb /
联网访问 GitHub API），硬补只会得到「mock 掉 adb 再断言 mock 被调用」这类没有信息量的测试；
后两者剩下的未覆盖行是 Tk 文本测量的**分支组合**而非未测逻辑（双端黄金文件对拍
`_NoteWrapTest` 已覆盖全部规则分支）。

## 6. 历史脚本

`tests/_t_*.py` 共 92 个（`tests/_t_inventory.py` 登记：编排 25 / 复用 12 / 一次性探针 61），包含早期逐项验证与一次性探针。**新增测试请写进
`tests/test_*.py`（pytest 收集）**，不要再加 `_t_` 脚本；旧脚本保留作为历史证据，
不再维护参数兼容性。清理时按前缀成组归档（`dev` / `combo` / `note` / `apk` /
`win` / `share` / `usb`），不要逐个删。

## 7. 可借鉴的测试方法（2026-12-23 调研沉淀）

来源分两条：全网同类项目调研（Toxiproxy / Clumsy / Bean Network Tester /
Chaos Mesh / Trixter / faultcraft / `@playwright-labs/fixture-network`），以及本机
其他项目（Perfara / sitecheck / msclock）。**重要背景**：sitecheck 的
`test_fault_injection.py`、`test_deep_fuzz.py`、`test_property_invariants.py`、
`test_quality_budget.py` 文件头均注明「方法来自本地 weaknet 项目」——本项目的
故障注入、结构化 fuzz、属性测试、测试资产登记已是对外输出的方法，不必反向搬回。

### 7.1 已落地

| 方法 | 来源 | 本项目落地 |
|---|---|---|
| 五步闭环 + 逐连接归因 + 静态/数据面分离 | 全网（Toxiproxy/Chaos Mesh 社区、Tauri TUN 验收） | `_t_gui_takeover_closed_loop_win.py`：真实 `App.toggle_run()` → 系统代理指向 → 遵循系统代理的请求耗时与 `bytes_down` 归因 → 4s 持续持有 → 还原后 2s 保持；带宽区间 0.45~1.6x（口径同 `_t_win_full.py`）；反假绿 3/3 |
| 归因前置校验 | 同上，源自本项目的 `urlopen` 缓存 `_opener` 坑 | 闭环用例发请求前断言 `getproxies()` 指向本实例且 `proxy_bypass` 为假；必须用 `build_opener()` + 清 `http_proxy` 环境变量，否则客户端绕过代理造成静默假绿 |
| 静默异常预算棘轮 | Perfara `empty_catch_budget_test.py` → sitecheck `test_quality_budget.py` | `test_silent_except_budget.py`：AST 统计空 except / `except: pass`，按文件锁定 35 文件 / 168 处，只许减不许增 |
| 测试不得直写真实系统状态 | sitecheck `test_tests_never_write_system_hosts` | `test_no_direct_sysproxy_write.py`：从 `check_all.py` artifact 层动态取白名单，禁止 local 层直写 `Internet Settings`，放行需 `WN_E2E_SYSPROXY` 闸门 + 还原 |

### 7.2 值得借鉴、暂未落地

| 方法 | 来源 | 适用点与触发条件 |
|---|---|---|
| 受限环境批量删除开关（`SITECHECK_PRUNE_QT_DIRS=0`） | sitecheck `build.py` | 套到 pytest basetemp / coverage combine，绕开 safe-delete 守卫假红；属环境适配，非测试方法 |
| 需求—测试追踪矩阵自动校验 | msclock `docs/test_traceability.md` + `tests/test_traceability.py` | README 功能承诺 → 测试入口 + 断言标识；补 `_t_expect.py`「从测试反查来源」的反向视角 |
| 协议 golden fixture 真实响应样本回放 | msclock `tests/fixtures/` | 现有 `tests/fixtures/` 只有 `profiles`；扩展 HTTP 协议解析测试时可加脱敏响应样本契约 |
| 套件间状态隔离 `reset_state.py` | msclock（绕开 ColorOS `pm clear` 卡死） | Android 真机套件目前靠控制口复位，无统一 reset 入口时参考 |
| 确定性种子（Bean Network Tester / Trixter）+ CLI NDJSON + `faultcraft gate` | 全网 | 若引入随机丢包/抖动或让限速本身进 CI，按「种子可复现 + 退出码 + JSON」设计 |
| 多流 BDP 测速（iperf3 `-P 4` + `-O` 跳慢启动） | 全网 | 单流吞吐会被 BDP 与令牌桶突发额度骗；做带宽精度回归时必用多流/稳态取样 |

### 7.3 已闭环后仍存在的已知缺口

1. 引导弹窗答「否」路径缺数据面断言（只测了「限速照常开、不反问」，未断言「本机请求未被限速」）；
2. Windows TUN 整机接管（WinDivert，可管 QUIC/UDP）缺「GUI 起手 → 数据面 → 还原」同口径闭环；
3. 闭环用例目前单流、单请求，未覆盖多流并发、长连接与「已开限速时切场景」的跨层生效。

### 7.4 反假绿要点备忘

- **变异必须打在真实调用点**（`monkeypatch` 归属、`wn_*.py` 定点变异）；外部注入变异同样要选对注入层（如带宽错配须打 `wn_ctrl.set_profile`，打 `default_profile` 会被用例显式赋值覆盖而假存活）。
- **静态守卫也要反假绿**：新守卫写完后注入违规样本，确认会变红，不是恒绿摆设。
- **覆盖率/断言是局部真值，不等于用户路径真值**：94% 覆盖率 + 86.8% 变异 kills 仍可能漏掉「GUI 点击 → 真接管 → 真变慢」的跨层接缝。

