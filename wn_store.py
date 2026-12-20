"""原子持久化与跨进程可重入事务锁；不依赖引擎或 GUI。"""
import contextlib
import functools
import json
import os
from pathlib import Path
import tempfile
import threading
import time

_locks = {}
_guard = threading.Lock()
_local = threading.local()


def atomic_write(path, payload):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=target.name + ".",
                                         suffix=".tmp", delete=False) as out:
            temp = out.name
            out.write(payload)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, target)
    finally:
        if temp is not None and os.path.exists(temp):
            os.unlink(temp)


def atomic_json(path, data, backup=False):
    if backup:
        try:
            previous = Path(path).read_bytes()
            json.loads(previous)
        except (OSError, ValueError):
            pass
        else:
            atomic_write(str(path) + ".bak", previous)
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))


def read_json(path):
    """Recover a damaged or missing primary from the last valid saved version."""
    error = None
    for candidate in (Path(path), Path(str(path) + ".bak")):
        try:
            return json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            error = exc
    raise error


@contextlib.contextmanager
def file_transaction(path, timeout=15):
    """整个读改写事务加锁；锁文件常驻，避免 unlink 导致锁住不同 inode。"""
    key = str(Path(path).resolve())
    with _guard:
        lock = _locks.setdefault(key, threading.RLock())
    if not lock.acquire(timeout=timeout):
        raise TimeoutError("存储事务繁忙")
    held = getattr(_local, "held", None)
    if held is None:
        held = _local.held = set()
    stream = None
    acquired = False
    nested = key in held
    try:
        if not nested:
            deadline = time.monotonic() + timeout
            # Windows 上多进程同时创建/打开同一个锁文件时，open 会偶发
            # PermissionError（共享冲突/安全软件扫描），不能只在加锁循环里重试：
            # 打开失败同样要按 timeout 重试，否则并发事务会随机抛错。
            while True:
                try:
                    Path(key).parent.mkdir(parents=True, exist_ok=True)
                    stream = open(key, "a+b")
                    stream.seek(0, os.SEEK_END)
                    if stream.tell() == 0:
                        stream.write(b"0")
                        stream.flush()
                    break
                except OSError:
                    if stream is not None:
                        try:
                            stream.close()
                        except OSError:
                            pass
                        stream = None
                    if time.monotonic() >= deadline:
                        raise TimeoutError("其他实例正在操作接管记录") from None
                    time.sleep(0.05)
            while True:
                try:
                    stream.seek(0)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("其他实例正在操作接管记录") from None
                    time.sleep(0.05)
            held.add(key)
        yield
    finally:
        try:
            if acquired:
                held.discard(key)
                stream.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        finally:
            try:
                if stream is not None:
                    stream.close()
            finally:
                lock.release()


def serialized(path_fn):
    def decorate(fn):
        @functools.wraps(fn)
        def call(*args, **kwargs):
            try:
                with file_transaction(str(path_fn()) + ".lock"):
                    return fn(*args, **kwargs)
            except (OSError, TimeoutError) as exc:
                return {"ok": False, "stage": "record", "state": "failed", "msg": str(exc)}
        return call
    return decorate
