## 改了什么

<!-- 一句话说清用户可见变化；纯工程改动说明动机。 -->

## 为什么这样改

<!-- 写清取舍，特别是与既有真源、双端一致性、产品红线有关的地方。 -->

## 验证

- [ ] `python -m pytest --cov --cov-report=term-missing`
- [ ] `python -m ruff check .`
- [ ] `python -m bandit -c bandit.yaml -r . -q`
- [ ] `python tests/_t_expect.py --list`
- [ ] `python tests/_t_version.py` / `_t_spec_parity.py` / `_t_api_parity.py`
- [ ] `python tools/check_eol.py`
- [ ] 涉及引擎拆分时：`python tests/_t_split_ready.py` 与 `--self`
- [ ] 涉及产物时：重打 EXE / APK，跑 `_t_exe_behavior.py` 与 `_t_version.py --require-artifacts`
- [ ] 没跑的项目在下面写明原因

## 红线自检

- [ ] 弱网开启/控制没有新增访问码、token、配对码或任何用户步骤
- [ ] 没有提交密钥、签名口令、设备序列号、完整内网 IP 或用户预设
- [ ] 新增测试已登记期望来源（`tests/_t_expect.py`）
- [ ] 用户可见变化已同步 `README.md` / `docs/` / `CHANGELOG.md`

## 未覆盖与风险

<!-- 没跑的真机项、已知限制、需要维护者决定的安全取舍，写在这里。 -->
