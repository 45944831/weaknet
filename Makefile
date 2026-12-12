# 本地确定性门禁的快捷入口；CI 的权威定义在 .github/workflows/perf.yml。
# 「全量」是分层的，统一清单与命令见 tools/check_all.py（--list 打印全部分层）。
#   make check          本地确定性全门禁（= local 层，CI 必过）
#   make all-gates      local + java + artifact + mutation + release（需先重打 EXE）
#   make test           只跑 pytest（只是 local 层的一部分，不等于全量）
#   make java-check     Java 纯 JDK 单测 44 项（需 JDK + android.jar）
#   make perf-check     性能门禁（需基线，受噪声，单独跑）
#   make release-check  产物门禁
#   make online-check   线上发布真值（需 GITHUB_TOKEN + 网络）
#   make device-check   列出真机/长时/人工门禁命令（不执行）
PYTHON ?= python

.PHONY: check all-gates test lint security eol gates-core release-check online-check device-check mutation java java-check perf-check

check:
	$(PYTHON) tools/check_all.py --layer local

all-gates:
	$(PYTHON) tools/check_all.py --layer all

eol:
	$(PYTHON) tools/check_eol.py

lint:
	$(PYTHON) -m ruff check .

security:
	$(PYTHON) -m bandit -c bandit.yaml -r . -q

gates-core:
	$(PYTHON) tools/check_py38.py
	$(PYTHON) tests/_t_expect.py --list
	$(PYTHON) tests/_t_version.py
	$(PYTHON) tests/_t_spec_parity.py
	$(PYTHON) tests/_t_api_parity.py
	$(PYTHON) tests/_t_split_ready.py
	$(PYTHON) tests/_t_split_ready.py --self
	$(PYTHON) tests/_t_patch_runtime.py
	$(PYTHON) tests/_probe_crash.py

test:
	$(PYTHON) -m pytest --cov --cov-report=term-missing --cov-fail-under=90

mutation:
	$(PYTHON) tests/_t_mutation.py --min-score 85

perf-check:
	$(PYTHON) tools/check_all.py --layer perf

release-check:
	$(PYTHON) tools/check_all.py --layer artifact

online-check:
	$(PYTHON) tools/check_all.py --layer release --online --strict

device-check:
	$(PYTHON) tools/check_all.py --layer device --list

java-check:
	$(PYTHON) tools/check_java.py

java:
	cd android && bash _jw/run.sh
