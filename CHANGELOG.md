# 更新记录

这里只列当前版本与最近几个发行版的**用户可见变化**。逐轮实测数字、产物指纹和缺陷明细见 [docs/verification.md](docs/verification.md)，完整历史见 [GitHub Releases](https://github.com/45944831/weaknet/releases)。

## v1.1.28（2026-12-12）

本次是**工程化与测试可信度**版本，产品行为不变（弱网开启 / 控制仍无访问码、无 token、无鉴权）。

- 新增分层「全量」门禁入口 `tools/check_all.py`：local / java / artifact / mutation / perf / release / device 七层，
  每层写明外部条件与跳过语义；`--list` 是唯一可执行清单，避免再把 pytest 默认套件当全量。
- 补齐原先「CI 在跑、本地全量不跑」的 5 类门禁：Python 3.8 语法兼容、崩溃一致性探针、
  覆盖率门槛（`--cov-fail-under=90`）、Java 纯 JDK 44 项、性能门禁（`pytest -m perf`）。
- 修复 perf 测试污染仓库：慢回调用例不再每次重写已跟踪归档，需显式 `WN_PERF_ARCHIVE=1` 才留档；
  基线/归档写入固定 LF，跑完不再让行尾门禁变红。
- 修复本机沙箱下 pytest 清理临时目录触发批量删除、把退出码改成 1 的问题（自动唯一 `--basetemp`）。
- 补齐开源协作入口：`CONTRIBUTING.md`、issue / PR 模板、`CODEOWNERS`、`CHANGELOG.md`、`docs/api.md`、`Makefile`。
- 统一行尾为 LF 并加入 CI 检查；修正文档中拆分后的过期行数、块数、版本索引与覆盖率口径。
- 发布资产：EXE / APK 按 build 138 重打，README 与验证记录同步指纹。

## v1.1.27（2026-12-12）

- 引擎拆分收尾：`weaknet.py` 门面降到 429 行，业务分散到 26 个 `wn_*.py` 模块；GUI 拆为 `gui/` 包。
- 补测只有真进程启动才会走到的分支：SIGINT 优雅退出、`--host 0.0.0.0` 局域网监听、端口传 0 的回读、argparse 非法参数早退。
- 修复真实缺陷：端口传 `0` 时 CLI 横幅与 GUI ready 文件仍报 `0`，脚本按端口连不上；现在两端都回读系统分配的实际端口。
- 发布资产：EXE / APK 按 build 137 重打，README 与验证记录同步指纹。
- 产品红线不变：弱网开启 / 控制无访问码、无 token、无鉴权。

## v1.1.26（2026-12-09）

- 修复采集记账：统一会话字节计数，修正场景履历、故障计数与报告增量口径。
- 解开 `weaknet.py ↔ wn_*.py` 循环依赖，GUI 视图层开始包化。
- CI 兼容低分辨率 runner，避免小窗口下日志被挤成 1px。

## v1.1.25（2026-12-09）

- 测试体系与验证链全量补强：属性测试、历史存档兼容、并发/资源耗尽、协议边界、故障注入、端口顺延、Manifest 与 Host/Origin 矩阵。
- 新增浸泡脚本、SAST 分级与端到端用户旅程测试。

## v1.1.24（2026-12-02）

- 从零安全审计修复：控制口来源校验、报告脱敏、URL 白名单、故障计数与暂停状态机等。
