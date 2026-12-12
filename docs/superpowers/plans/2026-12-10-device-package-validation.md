# APK / EXE 本地实物拉通验证

用户授权：重新打包、安装连接真机、运行功能与压力测试、修复问题；禁止提交、推送、发布。

- [x] 1. 环境与恢复基线：记录设备、包指纹、代理/VPN/转发；只回收本轮资源。APK 应用配置因未能进入应用无法核验。
- [ ] 2. 构建部分完成：EXE/APK 已生成、签名与内容指纹已核验；APK 安装启动被自动审批阻断，未校验已安装字节。
- [x] 3. 独立探针：tests/live/DeviceProbe.java 使用设备单调时钟及 SHA-256；本机源站记录实收字节；真机直连 5/5，不代表 APK。
- [x] 4. EXE：独立临时目录和端口；HTTP/CONNECT、双向传输、半关闭、限速/时延、场景切换、停止、组合、自定义场景、报告、并发、重启恢复。
- [ ] 5. APK：API 契约、原生 UI、代理、真实 IPv4 TUN TCP/UDP、MTU、限速至少三轮、时延、拒连/超时、范围、生命周期、报告。
- [ ] 6. 部分完成：EXE → EXE 推送/冲突收件箱/重命名/强退恢复通过，真机 USB 5/5；EXE ↔ APK 分享受应用前提阻断。
- [x] 7. 强度：EXE 16 并发 181 秒、258 MiB、零失败；源码五分钟浸泡；记录资源，不称为 24h 验证。APK 压力尚缺证据。
- [x] 8. 修复：采样、GUI 探针隔离、短档误判及异常吞没已修复并回归。本轮没有新增产品修改，无须为测试文件重打包。
- [x] 9. 可执行门禁：pytest 1409 passed；性能 6 passed；JVM 30 入口；ruff、指纹、实际 EXE、系统代理 E2E 均通过；手机代理/转发恢复基线。APK 验收仍受阻。
- [x] 10. docs/history/device-validation-20261210.md 记录逐项覆盖、问题、证据路径、最终包和不能完成的前提。

待继续的必要前提：用户手动安装本轮 android/WeakNet.apk 并打开项目应用。工具安装/启动自动审批返回 blocked by policy，已询问用户，尚未收到完成回复；不得绕过。

执行入口：D:/python/python.exe tests/live/package_validation.py；原始结果放 _tmp/e2e_20261210/。
基线：OPPO PEYM00 / Android API 33 / serial 45EU65AQIR49PFD6；手机 172.16.3.4，PC 192.168.1.49。
初始代理 http_proxy=null，always_on_vpn_app=null，ADB 转发为空；快照见 phone_before.json。
现有旧脚本缺 curl，不得将缺依赖、错误正文或测试服务未启动误计为产品故障。
