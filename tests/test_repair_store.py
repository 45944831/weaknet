"""Atomic replacement and process-wide read/modify/write exclusion."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit

import wn_store as store
import usb_journal


def test_replace_failure_preserves_original_and_removes_own_temp(tmp_path, monkeypatch):
    target = tmp_path / "data.json"
    target.write_text('{"old": 1}', encoding="utf-8")
    def fail(src, dst):
        raise OSError("replace denied")
    monkeypatch.setattr(store.os, "replace", fail)
    with pytest.raises(OSError):
        store.atomic_json(target, {"new": 2})
    assert json.loads(target.read_text()) == {"old": 1}
    assert list(tmp_path.glob("*.tmp")) == []


def test_nested_transactions_and_exception_release(tmp_path):
    path = tmp_path / "record.lock"
    with pytest.raises(ValueError):
        with store.file_transaction(path):
            with store.file_transaction(path):
                raise ValueError("rollback")
    with store.file_transaction(path, timeout=0.5):
        pass


def test_corrupt_primary_recovers_last_valid_backup(tmp_path):
    target = tmp_path / "owner.json"
    old = {"version": 1, "devices": {"phone": {"port": 8888}}}
    store.atomic_json(target, old, backup=True)
    store.atomic_json(target, {"version": 1, "devices": {}}, backup=True)
    target.write_text("{corrupt", encoding="utf-8")
    assert store.read_json(target) == old
    assert usb_journal.load(target, 1) == old


def test_concurrent_process_transactions_do_not_lose_updates(tmp_path):
    target = tmp_path / "counter.json"
    store.atomic_json(target, {"n": 0})
    code = """
import json, sys
from pathlib import Path
from wn_store import atomic_json, file_transaction
p = Path(sys.argv[1])
for _ in range(15):
    with file_transaction(str(p) + '.lock'):
        value = json.loads(p.read_text())
        value['n'] += 1
        atomic_json(p, value)
"""
    children = [subprocess.Popen([sys.executable, "-c", code, str(target)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                for _ in range(4)]
    try:
        for child in children:
            out, err = child.communicate(timeout=25)
            assert child.returncode == 0, (out, err)
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait()
    assert json.loads(target.read_text())["n"] == 60


def test_file_transaction_retries_transient_open_error(tmp_path, monkeypatch):
    """Windows 并发打开锁文件会瞬时 PermissionError，必须重试而不是直接抛"""
    path = tmp_path / "retry.lock"
    real_open = open
    calls = {"n": 0}

    def flaky(file, *args, **kwargs):
        if Path(str(file)).resolve() == path.resolve() and calls["n"] == 0:
            calls["n"] += 1
            raise PermissionError("transient share violation")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr("builtins.open", flaky)
    with store.file_transaction(path, timeout=2.0):
        pass
    assert calls["n"] == 1
    assert path.exists()
