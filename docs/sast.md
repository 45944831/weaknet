# 静态安全扫描（SAST）

用 [bandit](https://github.com/PyCQA/bandit) 扫 Python 生产代码，配置在仓库根的
`bandit.yaml`。它是 ruff 的补充：ruff 的 `E`/`F` 只看语法与未定义名，bandit 看
**用法**——`urlopen` 的来源、`subprocess` 有没有走 shell、谁绑了 `0.0.0.0`。

## 怎么跑

```bash
py -3 -m pip install -r requirements-dev.txt
py -3 -m bandit -c bandit.yaml -r . -q      # 有告警时退出码 1
```

CI 里挂在 `perf.yml` 的 `lint-and-java` job（和 ruff 同一步，纯静态、无设备、秒级）。
**新增告警会让 PR 变红**——这是它唯一的价值：不让新的「打开一个 URL / 绑一个地址」
悄悄进来。

扫描范围由 `bandit.yaml` 的 `exclude_dirs` 定义：只扫生产模块（`weaknet.py`、
`gui_*.py`、`report_gen.py`、`usb_phone.py`、`update_check.py` 等），排除
`tests/`、`tools/`、`android/`、构建与归档目录。

## 首次扫描结论（2026-12-04）

bandit 1.9.4 / Python 3.10.11：**18 个文件、10189 行、170 条告警**
（0 高危 / 11 中危 / 159 低危）。逐条定级后 **0 条需要改代码**。

| 规则 | 条数 | 级别 | 定级 | 处置 |
| --- | --- | --- | --- | --- |
| B110 `try/except/pass` | 130 | 低 | 设计如此 | 全局跳过 |
| B311 非密码学随机 | 18 | 低 | 误报 | 全局跳过 |
| B104 绑 `0.0.0.0` | 8 | 中 | 5 处功能本身 / 3 处误报 | 逐处行内 `nosec` |
| B112 `try/except/continue` | 8 | 低 | 设计如此 | 全局跳过 |
| B310 `urlopen` | 3 | 中 | 来源受控 | 逐处行内 `nosec` |
| B404 导入 `subprocess` | 1 | 低 | 误报 | 全局跳过 |
| B603 `subprocess` 调用 | 1 | 低 | 误报 | 全局跳过 |
| B606 无 shell 起进程 | 1 | 低 | 误报（这是好事） | 全局跳过 |

> 为什么「0 条要改」不是偷懒：这个代码库已经过六轮六维审查 + 一次从零安全审计，
> bandit 能查的几类（`eval` / `pickle` / `yaml.load` / SQL 拼接 / 弱哈希 /
> `shell=True` / 硬编码口令）本来就一条都没有。剩下的是**结构性噪音**，
> 全项目每一处命中都成立、且都不指向可利用的缺陷。

## 全局跳过的 6 条规则

写进 `bandit.yaml` 的 `skips`，理由同时留在文件注释里，避免下一个人以为是随手关的。

- **B110 / B112（138 条）**：全部落在清理路径上——关 socket、`transport.abort()`、
  销毁已经消失的 Tk 控件、`CloseHandle` / `CloseKey`、清临时文件。这些地方再抛一次
  只会盖掉真正的错误。系统代理回滚那两处（`wn_sysproxy.py` 的系统代理写入循环）
  虽然吞了异常，但失败已经 `log()` + `log_event("error")` 报给用户并返回 `False`。
- **B311（18 条）**：丢包/抖动模拟（`random.random()` / `uniform`）与短 id 生成
  （`"%08x" % getrandbits(32)`）。这两类都不需要抗预测性。**PIN 不走 `random`**：
  `new_share_pin()` 用的是 `secrets.randbelow(10000)`（`wn_identity.py`）。
- **B404 / B603 / B606（3 条）**：只有 `usb_phone.py` 调 adb。参数是列表、
  无 `shell=True`、adb 路径先过 `os.path.isfile`。B606 的原文是
  "Starting a process without a shell"，本项目正是这么做的。

## 逐处 `nosec` 的 11 个点

刻意**不**跳过 B104 / B310：这两条在本项目有真实意义——控制口必须只绑回环，
每个新增的 `urlopen` 都该交代来源。已知安全的点逐处标注，新的才能浮出来。

| 位置 | 规则 | 为什么安全 |
| --- | --- | --- |
| `gui/state.py` `header_view` | B104 | 只是 `proxy_host == "0.0.0.0"` 的比较，不绑定 |
| `gui/actionbar.py` `toggle_lan`（2 处） | B104 | 用户在弹窗里确认后才执行；下一行是回读比较 |
| `wn_share.py` `_bind_discover` | B104 | 局域网发现要收全网段广播，功能本身 |
| `wn_share.py` `start_sharing`（3 处） | B104 | 环境共享对同网段开放，用户显式开启 |
| `wn_ctrl_api.py` `_LISTEN_HOSTS` | B104 | 白名单常量，`/api/listen` 只允许这两个值 |
| `wn_netutil.py` `is_weaknet_running` | B310 | URL 由本函数写死成 `127.0.0.1:{port}` |
| `wn_share.py` `_post_share` | B310 | scheme 写死 `http://`，ip 见下方「残留风险」 |
| `update_check.py` `_open` | B310 | 地址只来自 `API_LATEST` 或开发者自设的 `WEAKNET_UPDATE_API` |

`_LISTEN_HOSTS` 那一行用的是**不带 ID 的 `# nosec`**：同一语句里还有
`"127.0.0.1"` 这个字符串，写 `# nosec B104` 会让 bandit 对它报一句
`nosec encountered (B104), but no failed test` 的噪音（B104 的 `linerange`
覆盖整条语句）。这一行只有字符串字面量，无条件跳过不会藏住别的东西。

## 已知残留风险（有意接受，不改）

1. **`_post_share` 的 `ip` 未强校验**（`wn_share.py`）。URL 是
   `http://%s:%d/api/share`，`ip` 若含 `@` 就能把请求引到别的主机。但 `ip` 只有两个
   来源：发现广播的**源地址** `addr[0]`（不是广播报文里的字段，对端改不了），
   或本机控制口的显式调用。能调控制口的进程本来就能自己发这个 POST，
   加校验只会挡住「用主机名代替 IP」这种正当用法，所以只记录不加码。
2. **`WEAKNET_UPDATE_API` 可指向任意 scheme**。这是给本地假服务器用的开发者开关
   （`tests/test_unit_update.py` 就靠它），不是用户输入。即便指向 `file://`，
   响应里的 `html_url` 仍要过 `safe_page_url` 白名单才会被 `webbrowser.open`。

## 复核节奏

- 每次改引擎模块（`weaknet.py` / `wn_*.py`）/ `gui/` / `update_check.py` 的 IO 相关代码，CI 自动扫。
- 每季度（或 bandit 大版本升级后）重跑一次全量、不看 `skips` 的扫描，确认
  `skips` 里的六条规则仍然只命中老地方：
  ```bash
  py -3 -m bandit -r . -q -s "" -f json -o _tmp/bandit-all.json
  ```
  若 B110 的条数明显上涨，说明新代码在吞异常，值得逐条看一遍。
