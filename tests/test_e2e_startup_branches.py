# -*- coding: utf-8 -*-
"""真进程启动分支补测：只有 `weaknet.py main()` 真正跑起来才会走的那几条。

为什么单独立一个文件
--------------------
`test_e2e_journey.py` 已经覆盖了「默认参数 → 控制口就绪 → 限速 → 退出」的
主旅程，`test_integration_multi_instance.py` 覆盖了端口顺延的三条冲突路径；
`test_engine_entry_coverage.py` 则在**进程内**用 monkeypatch 触发了 main() 的
异常兜底。但下面四条属于「进程外才成立」的路径，前面的文件都没跑到：

  1. `main()` 注册的 SIGINT/SIGTERM handler（`_bye` → `sys.exit(0)` → atexit
     落盘）。进程内 monkeypatch 无法证明 handler 真的被注册、真的能优雅退出；
  2. `--host 0.0.0.0` 的局域网监听分支：serve() 会记「局域网代理已开启」事件，
     `main()` 会把实际监听地址写进 status；
  3. `--proxy-port 0` / `--ctrl-port 0`：main() 把 0 交给系统分配，serve()
     回读 `sockets[0].getsockname()` 后必须把回读值写回 G 与启动横幅，
     否则用户看到的地址是 0、脚本也连不上；
  4. argparse 参数非法：必须在服务启动前退出（退出码 2），不能留下监听口。

这四条都是 A/B 对照可验证的产品行为（信号退出码、日志落盘、status 回读、
端口可连），期望值不抄实现常量。
"""
import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _p in (str(ROOT), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from e2e_proc import LAUNCH, Proc, can_connect  # noqa: E402

pytestmark = pytest.mark.integration

BANNER_PROXY = re.compile(r"代理地址\s*:\s*(\S+?):(\d+)")

# 在共用 launch 脚本里插一段「控制口一就绪就给自己发 SIGINT」的引导代码。
# 用真信号而不是直接调 handler：这样同时验证 signal.signal 注册、handler
# 抛 SystemExit(0)、atexit(flush_logs) 三件事真的串起来了。
# sys.argv[2] 是由 e2e_proc.Proc 传入的临时目录，父进程往里写触发文件。
SIGINT_LAUNCH = LAUNCH.replace(
    "import weaknet as W",
    '''\
import signal

_SIG_TRIGGER = pathlib.Path(sys.argv[2]) / "sigint.trigger"


def _sigint_on_trigger():
    # 由父进程在 wait_ready() 成功后写触发文件，彻底避开「自己探到就绪就退，
    # 父进程还没拿到 status」的时序竞态（全量负载下必现过一次）。
    while not _SIG_TRIGGER.exists():
        time.sleep(0.05)
    signal.raise_signal(signal.SIGINT)


threading.Thread(target=_sigint_on_trigger, daemon=True).start()

import weaknet as W''',
    1,
)


@pytest.fixture
def signal_proc(tmp_path):
    p = Proc(tmp_path, launch_code=SIGINT_LAUNCH)
    try:
        yield p
    finally:
        p.stop()


@pytest.fixture
def wn(tmp_path):
    p = Proc(tmp_path)
    try:
        yield p
    finally:
        p.stop()


def test_sigint_hits_main_handler_exits_zero_and_flushes(tmp_path, signal_proc):
    """真进程收到 SIGINT：走注册的 handler，退出码 0，且 atexit 把日志写下去。"""
    signal_proc.wait_ready()
    (signal_proc.tmp / "sigint.trigger").write_text("go", encoding="ascii")
    rc = signal_proc.wait_exit(timeout=20)
    assert rc == 0, "SIGINT 没走 _bye：rc=%s\n%s" % (rc, signal_proc.stdout()[-2000:])

    # 引导线程在启动横幅后立刻发信号（早于 2s 的定期 flush），
    # 所以这里能证明 atexit 的 flush_logs 真跑了。
    log = tmp_path / "weaknet.log"
    assert log.is_file(), "优雅退出后日志没有落盘"
    text = log.read_text(encoding="utf-8", errors="replace")
    assert "已启动" in text and "控制接口" in text, text[-800:]

    assert not can_connect(signal_proc.ctrl_port), "进程退出后控制口仍可连"
    assert not can_connect(signal_proc.proxy_port), "进程退出后代口仍可连"


def test_cli_host_0_0_0_0_reports_lan_listen(tmp_path):
    """--host 0.0.0.0：status/横幅报实际监听地址，且局域网 IP 真的能连上。"""
    p = Proc(tmp_path, extra=("--host", "0.0.0.0"))
    try:
        st = p.wait_ready()
        assert st["listen"] == {"host": "0.0.0.0", "port": p.proxy_port}, st["listen"]
        assert "代理地址 :  0.0.0.0:%d" % p.proxy_port in p.stdout(), p.stdout()[-2000:]
        assert any("局域网代理已开启" in e.get("msg", "")
                   for e in st["events"]), st["events"][:5]
        lan_ip = st.get("lan_ip")
        assert lan_ip and lan_ip != "0.0.0.0", "没有探测到局域网 IP：%r" % lan_ip
        assert can_connect(p.proxy_port, host=lan_ip, timeout=2.0), \
            "0.0.0.0 监听时 %s:%d 连不上" % (lan_ip, p.proxy_port)
    finally:
        p.stop()


def test_cli_zero_ports_advertise_readback_ports(tmp_path):
    """端口传 0：横幅与 status 必须回读系统分配的实际端口，而不是停在 0。"""
    p = Proc(tmp_path, extra=("--proxy-port", "0", "--ctrl-port", "0"))
    try:
        real_ctrl = p.wait_ctrl_port(timeout=40)
        st = p.wait_ready()
        m = BANNER_PROXY.search(p.stdout())
        assert m, p.stdout()[-2000:]
        assert m.group(1) == "127.0.0.1", m.group(0)
        real_proxy = int(m.group(2))
        assert real_proxy > 0 and real_proxy != real_ctrl, m.group(0)
        assert st["listen"] == {"host": "127.0.0.1", "port": real_proxy}, st["listen"]
        assert can_connect(real_proxy) and can_connect(real_ctrl)
    finally:
        p.stop()


def test_cli_invalid_port_exits_before_serving(tmp_path):
    """argparse 参数非法：退出码 2，usage 有输出，且没有任何服务被拉起来。"""
    p = Proc(tmp_path, extra=("--proxy-port", "not-a-number"))
    try:
        rc = p.wait_exit(timeout=15)
        assert rc == 2, "非法参数应退出 2，实际 rc=%s\n%s" % (rc, p.stdout()[-2000:])
        out = p.stdout()
        assert "usage:" in out.lower() and "已启动" not in out, out[-2000:]
        assert not can_connect(p.ctrl_port), "非法参数却留下了控制口监听"
    finally:
        p.stop()
