# 控制接口

WeakNet 的 HTTP 控制口给 GUI、脚本和 Android 端共用。它**不是**弱网代理口：

| 端口 | 默认 | 用途 |
|---|---:|---|
| 代理口 | `8888` | 浏览器/手机流量进入，`--proxy-port` 可改，传 `0` 时系统分配并回读 |
| 控制口 | `8899` | 本机 / ADB 反向映射后的 HTTP API，`--ctrl-port` 可改，传 `0` 时同样回读 |

端口传 `0` 时，启动横幅、GUI ready 文件和 `/api/status` 都使用**回读后的实际端口**，不要按命令行的 `0` 去连。

## 访问规则（产品红线）

- 控制口只接受回环 `Host`（`127.0.0.1` / `localhost` / `[::1]`），Android 通过 `adb reverse` 映射后也属于本机访问。
- 非空 `Origin` 会被拒绝；浏览器跨站脚本不能调用，`curl` / `adb shell` 的无 Origin 请求直接可用。
- **没有 token、访问码、配对码或登录步骤**。不要为控制口增加鉴权；这是产品红线，不是遗漏。
- 请求解析限制：头最多 16 KB / 100 行，控制口 body 最多 1 MB，不支持 `chunked`；超限返回 431 / 413 / 400。

```bash
curl http://127.0.0.1:8899/api/status

adb reverse tcp:8899 tcp:8899
# 设备侧用可用的 HTTP 客户端访问 http://127.0.0.1:8899/api/status
```

## 响应约定

成功与失败都返回 JSON（`Content-Type: application/json; charset=utf-8`）。常见状态码：

| 码 | 含义 |
|---:|---|
| 200 | 成功，`ok: true` 或查询数据 |
| 400 | 请求体/字段非法 |
| 403 | 来源/Host 校验不通过 |
| 404 | 未注册的 `/api/*` 路径 |
| 405 | 方法不允许，带 `Allow` 头 |
| 408 / 413 / 431 | 超时 / body 过大 / 头过大 |
| 409 / 501 | 状态冲突 / 平台不支持 |

布尔字段必须传真正的 JSON `true` / `false`；`"false"` 和 `1` 会被判为非法，避免把「停止」误执行成「开启」。

## 端点

路由真源：Windows 是 `wn_ctrl_api.py` 的 `_CTRL_ROUTES`，Android 是 `android/src/com/weaknet/app/CtrlServer.java`。`*` 表示不限方法。双端公共子集由 `tests/_t_api_parity.py` 校验；Android-only 项需连接设备后加 `--android`。

### 查询

| 方法 | 路径 | 说明 |
|---|---|---|
| `*` | `/api/status` | 当前参数、开关、会话与统计快照（与 GUI 同源）；含结构化 `closed_loop_events`（最多 50 条，字段 `t` / `mono` / `session_id` / `metric` / `op` / `threshold` / `value` / `action` / `samples`） |
| `*` | `/api/params` | `spec.json` 派生参数规格与 `spec_hash` |
| `*` | `/api/presets` | 内置场景列表（取 `key` 给 `/api/preset`） |
| `*` | `/api/upresets` | 用户自定义场景 |
| `*` | `/api/combos` | 时间轴组合列表（每项含 `steps` 与可选 `trigger`；`summary` 末尾带 `｜闭环：<规则>` 说明，与桌面同格式） |
| GET | `/api/config/template` | Android-only：导出 schema=1 配置模板（自定义场景与组合，含 `spec_hash` / `version` / `exported_at`），与 Windows `wn_config_tpl.py` 互通 |
| `*` | `/api/share/status` | 局域网共享状态（只读；共享端口 8900 的 `POST /api/share` 是提交推送，两者同名不同义） |
| `*` | `/api/share/pin` | 局域网分享 PIN 状态（用于共享，不是控制口鉴权） |
| `*` | `/api/peers` | 已发现的对端 |
| `*` | `/api/inbox` | 收件箱（条目 `kind` 为 `preset` / `combo`；`rules` 仅 Windows 端会出现，Android 不支持按域名规则） |
| `*` | `/api/me` | 本机身份名 |
| `*` | `/api/targets` | 当前接管范围 |
| `*` | `/api/scope` | GET 查询范围，POST 更新 |
| `*` | `/api/run` | GET 查询限速开关；POST `{"enable": true/false}` 切换 |
| `*` | `/api/rules` | Windows-only：GET 查询按目标主机/端口的规则；POST `{"rules":[...]}` 整批替换（opt-in，默认空规则） |

### 配置与动作

| 方法 | 路径 | 请求体 |
|---|---|---|
| POST | `/api/preset` | `{"key": "<内置场景 key 或 c:<组合 id>>"}`；只选中，不替用户偷偷开启限速 |
| POST | `/api/profile` | 自定义参数 JSON；按规格夹上限、忽略未知键，返回 `{"ok":true}` |
| POST | `/api/combo` | `{"name","loop","steps":[{"key","minutes","seconds"}],"trigger?":{"metric":"rtt_ms|loss_hits|fault_count|jitter_ms|throughput_kbps","op":">=|<=","threshold":300,"action":"next|stop","window_sec":10,"min_samples":3,"cooldown_sec":5}}`；后三项为可选高级参数（窗口秒数 1–3600 / 最少样本 1–100 / 冷却秒数 0–600；窗口与冷却缺省取 spec 值，`min_samples` 缺省在 `op=">="` 时取 `min(spec.min_samples, max(1, ceil(threshold)))`，避免小阈值被默认 3 样本推迟触发），GUI 编辑会原样保留。引用不存在的 `u:<id>` 场景会 400（双端一致；Android 编辑器保存走同一校验）。省略 `trigger`（或传 `null`）保留该组合已有规则；显式传入 `{}` 或非法值则清空规则（不报错），与双端编辑器「取消勾选即清空」一致 |
| POST | `/api/combo/delete` | `{"id":"..."}`；删当前组合会一起停播并回直连 |
| POST | `/api/upreset` | `{"name","profile","id?"}`；带 id 为更新，否则新建 |
| POST | `/api/upreset/del` | `{"id":"..."}` |
| POST | `/api/config/template` | Android-only：导入 schema=1 配置模板；`spec_hash` 不一致、未知参数、越界值、非法组合或悬空 `u:` 引用一律 400 并附 `error`（零写入）。合法模板按「模板副本」语义为本机新建场景与组合（不按模板 id 覆盖已有项），并把组合步骤里的 `u:<模板预设id>` 重写到新 id；全成功返回 `{"ok":true,"applied":N,"total":N}`，中途失败返回 `{"ok":false,"applied":M,"total":N,"error":"已导入前 M 项，第 K 项…"}` |
| POST | `/api/stop` | 无 body 也可；停止限速、恢复直连、保留选中场景 |
| POST | `/api/sysproxy` | `{"enable": true/false}`；Windows 接管系统代理 |
| GET | `/api/tun` | Windows-only：查询整机接管状态（`ok` / `active` / `available` / `reason` / `backend` / `filter` / `stats` / `scope_note`） |
| POST | `/api/tun` | Windows-only：`{"enable": true/false}` 开关整机接管（WinDivert 按 IP 包接管 IPv4 TCP/UDP/ICMP）。非管理员 / 缺驱动时回 `200 + ok=false` 与可执行原因，代理模式不受影响；无需任何令牌 |
| POST | `/api/listen` | 共享监听开关参数（字段以当前端实现为准） |
| POST | `/api/push` | 向对端推送共享载荷：`{"peer","ids","combo_ids","include_rules?"}`；`include_rules: true` 仅 Windows 发送端支持（Android `/api/push` 忽略该字段），发往 Windows 时规则**永远只进对方收件箱**（`kind="rules"`，须确认覆盖才生效），允许不选环境/组合只推非空规则包；发往已知 Android 对端时纯规则推送直接返回 `ok:false` 且说明 Android 不支持规则，混合推送则照常推环境/组合并在 `dropped` 注明规则未送达（返回 `rules` 为实际送达条数） |
| POST | `/api/inbox/resolve` | 处理收件箱条目：`{"id","action":"overwrite|keep|rename","name?"}`；`kind="rules"` 只允许 `overwrite` / `keep`，`rename` 返回 `{"ok":false,"error":...}` |
| POST | `/api/share/name` | Android-only：修改共享身份名 |
| POST | `/api/rules` | Windows-only：`{"rules":[{"match":"api.example.com","port":443,"profile":{"down_kbps":200},"faults":{"status":503,"rst":10,"half_open":{"pct":5,"hang_ms":60000},"slow_body":{"ms":800,"pct":50}}}]}`；任一条非法整批 400。`faults` 为连接级故障（状态码 / RST / 半开 / 慢响应体），`profile` 以全零参数为基底覆盖。代理模式规则只影响新建连接；整机接管（TUN）模式按侦听 DNS 响应得到的 IP→域名匹配，包层参数与拒连/黑洞/断连/DNS 故障生效，HTTP 级故障仍只在代理模式生效 |

### 平台差异

| 路径 | Windows | Android |
|---|---|---|
| `/api/vpn` | 501（桌面端用 `/api/tun` 控制 WinDivert 整机接管） | POST 控制 VPN 接管 |
| `/api/tun` | GET/POST 整机接管（需管理员 + WinDivert 驱动） | 无此路由（404），Android 的 TUN 走 `/api/vpn` |
| `/api/float`、`/api/float/show` | 501 | 悬浮窗状态 / 显示 |
| `/api/sysproxy` | 接管系统代理 | 兼容入口，具体行为以设备实现为准 |
| `/api/rules` | 按目标主机/端口规则与连接级故障 | 无此路由（404）；同样不支持在 `POST /api/share` 接收规则：纯规则载荷回 `{"ok":false,"error":"Android 不支持按域名规则（仅 Windows 支持）"}`，混合载荷照常处理环境/组合并在 `dropped` 写入该原因，绝不静默丢弃 |
| `/api/config/template` | 无此路由（404）；桌面端配置模板走 `wn_config_tpl.py` / `tools/wn_config.py` 与 GUI「📦 配置模板」 | GET 导出 / POST 导入 schema=1 模板 |
| `/api/share`、`/api/share/push`、`/api/share/inbox` | 控制口 404（共享端口 8900 的 `POST /api/share` 另算） | 控制口 404（旧别名已下线，统一用 `/api/share/status`、`/api/push`、`/api/inbox`） |
| `/`、`/index.html` | 返回纯文本说明（网页控制台已下线） | 无此路径 |

推送回执与收件箱重试约定（双端一致）：
- 共享端口 `POST /api/share` 的接收回执对合法载荷返回 `ok:true` 并附 `accepted` / `pending` / `dropped`；组合部分段不可用时存活段入库、`accepted` 含该组合，同时 `dropped` 追加 `{"name","reason":"部分段未采用：第N段（…）"}`。
- 推送方（Windows `push_to_peer` / Android `/api/push`）若收到 `accepted` 与 `pending` 均空且 `dropped` 非空（一件都没送达），返回 **`ok:false`** 并在 `error` / `msg` 写明收不下原因（`dropped` 仍原样带出；Android `/api/push` 的 `dropped` 为带原因的字符串数组）；部分送达时仍 `ok:true`，由界面同时展示已送达与收不下明细。
- 收件箱 `/api/inbox/resolve` 只在写库成功（或 `keep` / 规则 `overwrite` 成功）后才删除条目；保存抛异常、归一化后无可用段、引擎拒收或 `action` 非法时返回 `ok:false` 且**保留原条目供重试**。Android 控制口 `/api/push` 响应含 `ok` / `msg` / `accepted` / `pending` / `dropped`。

控制口是「本机管理面」，不是公网服务。把端口映射到局域网或公网不会自动加上鉴权，反而会绕过 Host 校验的语义；不要这样做。

配置模板导入语义（Windows `wn_config_tpl.py` 与 Android `ConfigTpl` / `ConfigTplIo` 双端一致）：
- 导出侧只写规格参数白名单，外层 `name` 承担显示名，模板 `profile` 中**不含 `name`**；导入侧兼容旧模板里多出的 `name` 并规范化剥离，其它未知参数仍拒绝。
- 模板里的预设/组合 id 只用于模板内引用，导入语义是「模板副本」：两端都让本机分配新 id，**绝不因模板 id 碰巧撞上本机已有条目而覆盖无关配置**；同名条目由本机去重规则自动改名。
- 组合步骤中的 `u:<模板预设id>` 在落盘阶段按「模板原 id → 本机实际新 id」重写；内置场景 key（非 `u:`）原样保留。
- 悬空 `u:` 引用（指向模板 presets 里没有的 id）在写入任何一项之前整体拒绝；中途失败明确报告「已导入前 N 项，第 M 项失败」，不谎报成功。
- 仅 Windows 的「按域名规则」是特例：勾选导入规则时整批覆盖本机规则，GUI 提示中已明确区分。
