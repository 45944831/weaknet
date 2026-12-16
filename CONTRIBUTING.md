# 参与贡献

感谢你愿意改 WeakNet。这个仓库的目标是「让弱网测试开箱可用」，所以贡献的第一原则是：**不要为了工程上的方便给用户增加使用门槛**。

## 产品红线（先读这一条）

- 弱网开启、停止、场景切换和控制接口**不引入访问码、token、配对码或任何鉴权步骤**。`curl` / `adb shell` 的无 Origin 请求必须直接可用。
- 浏览器跨站攻击只能在「不要求用户多做一步」的前提下拦截（当前做法：控制口只接受回环 Host，并拒绝非空 `Origin`）。
- 局域网共享的旧版降级、PIN 广播等既有便利机制是产品取舍，不因一般安全建议而移除或加码。
- 如果某个安全问题只能通过增加用户步骤解决：保留现状，并在 PR 中写明风险，由维护者决定，不要私自加门槛。

## 本地环境

- Python 3.8+（GUI 需要 tkinter），测试依赖见 `requirements-dev.txt`。
- Android 构建需要 JDK、Android SDK（platform + build-tools）；版本号真值在 `version.py`。
- Windows EXE 构建使用 `packaging/WeakNet.spec`；构建步骤见 [docs/build.md](docs/build.md)。

```bash
python -m pip install -r requirements-dev.txt
python -m pytest --cov --cov-report=term-missing
python -m ruff check .
python -m bandit -c bandit.yaml -r . -q
python tools/check_eol.py
```

有 `make` 的环境可用 `make check` 一次跑完上述确定性门禁（见 `Makefile`）；
没有 `make` 时按下面的命令逐条跑，效果相同。

## 真源与边界

改代码前先确认你改的是真源，而不是副本：

| 内容 | 真源 |
|---|---|
| 场景/参数数据规格 | `spec/spec.json`（`spec_hash` 由它派生） |
| API 路由与状态码 | 两端控制层 + `tests/_t_api_parity.py` |
| Windows 版本 | `version.py`，由 `tools/gen_exe_version.py` 同步版本资源 |
| 引擎模块/职责块边界 | `tests/_engine_modules.py` + [docs/architecture.md](docs/architecture.md) |
| 测试期望来源 | `tests/_t_expect.py` 的 `SOURCES` |
| 控制接口说明 | [docs/api.md](docs/api.md) |
| 构建清单 | `product_manifest.py` + `tools/build_manifest.py` |

生产代码 `.py` 不要 `import weaknet` 形成反向依赖；跨模块引用用 `import wn_x as X` + 限定属性访问，这样打桩才能打到调用点所在模块。

## 「全量」是分层的，不是一句 pytest

`pytest` 默认套件**只是全量的一部分**。它收集 `test_*.py`，但收集不到
`tests/_t_*.py` 契约门禁，也覆盖不到产物、线上、真机这几层 —— 过去多次
「pytest 全绿、推送后才在产物/线上发现问题」就是把这个口径搞混了。
统一的**可执行清单**是 `tools/check_all.py`，用它而不是口头约定：

```bash
py -3 tools/check_all.py --list                       # 打印全部分层与命令
py -3 tools/check_all.py                              # 默认 = local（本地确定性全门禁）
py -3 tools/check_all.py --layer local,artifact       # 多层组合
py -3 tools/check_all.py --layer all --skip-mutation  # 全部可自动层，跳过慢的变异
py -3 tools/check_all.py --layer perf               # 性能门禁（需基线，单独跑）
```

| 层 | 内容 | 外部条件 | 跳过算不算失败 |
|---|---|---|---|
| `local` | EOL + Python 3.8 语法 + ruff + bandit + 期望来源 + 版本/规格/API 契约 + 测试资产登记 + 职责块/运行时打桩 + `_probe_crash` 崩溃一致性（23 场景）+ keepalive + 关窗收尾 + 全量 pytest（覆盖率门槛 94） | 无 | 必跑，CI 必过 |
| `java` | Java 纯 JDK 单测 31 套（`tools/check_java.py` 包装 `android/_jw/run.sh`） | JDK + android.jar | 缺 jar 则 SKIP 并说明（环境限制） |
| `artifact` | `_t_version --require-artifacts` + `_t_exe_behavior` + `_t_exe_fresh` + `_t_exe_smoke` | **先按 [docs/build.md](docs/build.md) 重打 EXE** | 缺产物则 SKIP 并提示 |
| `mutation` | `_t_mutation --min-score 85`（112 变异体，约 6~7 分钟） | 无，但慢 | 可用 `--skip-mutation` 跳过 |
| `perf` | `pytest -m perf`（相对 runner 基线的带宽/时延判定） | 基线文件 + 同机指纹 | 受噪声影响，CI 都不做 PR 阻断；不进 all |
| `release` | `_t_release` 离线 R+L；加 `--online` 跑联网 A，加 `--strict` 跑发布强校验 | GITHUB_TOKEN + 网络 + 已发版 | 联网/strict 默认 SKIP |
| `device` | APK TUN / 手机代理 / 控制接口 / USB / 七相位 / 浸泡 24h / 真休眠 | ANDROID_SERIAL + adb + 人工合盖 | 只列命令，不假装跑过 |

> **`--layer all` 不含 perf 与 device**：perf 需基线且受机器噪声影响（CI 都不做 PR 阻断），
> device 需真机人工；两者要显式 `--layer perf/device` 单独跑。

有 `make` 的环境：`make check` = local，`make all-gates` = `--layer all`（local + java + artifact + mutation + release），`make java` = Java 单测，`make release-check` = artifact、`make online-check` = release 联网、`make device-check` = 列出真机命令。没有就按上面命令逐条跑。

## 变更影响矩阵（改了什么 → 必须补跑什么）

| 你改了 | 至少补跑 | 为什么 |
|---|---|---|
| 产品 `.py` 任意逻辑 | `local` 全层 | 契约 + 回归一起守，单跑 pytest 会漏静态契约 |
| 测试里的字符串 / 函数位置 | mutation + `_t_mutation.py --list` | 定点变异写死目标串与位置，重构后不改会让门禁**崩溃**而非变红 |
| README / 版本号 / `docs/verification.md` | `_t_release`（离线）→ 发版后 `--strict` | 发布数字真值在 README，错一个字节也算发布事故 |
| 引擎模块边界 / 打桩符号 | `_t_split_ready` + `--self` + `_t_patch_runtime` | 符号搬家后 `setattr(W,…)` 会静默失效，测试假绿 |
| `spec/spec.json` / 生成物 | `_t_spec_parity` + `check_eol` | CRLF 会让 `spec_hash` 漂移、生成物误判过期 |
| Android 端代码 / 文案 | `java` 层 + `_t_api_parity --android` | 纯 JDK 单测验语法与纯逻辑，真机端另验（CI 必跑 java 层） |
| EXE / APK 重新打包 | `artifact` 全层 | 源码对了不等于产物对，必须验产物本身 |
| 控制接口路由 / 状态码 | `_t_api_parity` + 真机 `--android` | 双端契约靠 parity 钉，Android-only 项 CI 不覆盖 |
| 性能敏感改动（限速/转发热路径） | `perf` 层（需基线） | 功能测试不测速度；这项受噪声影响，单列不进 all |

> 「本地全绿」只覆盖 local（+java）层。产物、变异、性能、线上、真机五层要么需重打、
> 要么需 token/基线、要么需设备人工 —— 它们不在 pytest 里，发布前要按上表逐层确认，
> 别把 local 当全部。

CI 的完整门禁在 `.github/workflows/perf.yml` 与 `.github/workflows/release-truth.yml`。

## Pull Request

- 一个 PR 做一件事；标题用 `模块: 简述`，例如 `wn_http: 修正 chunked 响应尾块记账`。
- 描述里写清「用户可见变化」「复现方式」「跑过哪些门禁」「没有跑什么、为什么」。
- 用户可见行为变化要同步 `README.md` / `docs/` / `CHANGELOG.md`；只改测试或文档不用重打产物。
- 不要提交 EXE / APK、`weaknet_settings.json`、用户预设、签名口令、设备序列号或完整内网 IP。
- 发布、tag、Release 资产上传由维护者在授权后执行；贡献者只提 PR，不自行发版。

## 报告问题

用 issue 模板，并附上版本/build、平台、复现步骤、相关日志路径。日志与报告可能含 PIN、设备序列号或内网地址，请先脱敏；不要把签名口令或访问凭据贴进 issue。
