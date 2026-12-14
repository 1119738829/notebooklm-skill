#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""台账写入锁 + 合并写: 防止定时看门狗与人工全量重排互相覆盖.

实测踩坑: 看门狗(每 5 分钟)在 --all 运行期间用旧台账副本回写, 丢掉了
15/16 两个新目录条目, 并把 24/25 的哈希退回旧值, 导致字形审计误报 FAIL。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path


class Locked:
    def __init__(self, path: Path, timeout: float = 30.0, poll: float = 0.2):
        self.path = Path(path)
        self.lock = self.path.with_suffix(self.path.suffix + ".lock")
        self.timeout = timeout
        self.poll = poll
        self._fd = None

    def __enter__(self):
        deadline = time.time() + self.timeout
        while True:
            try:
                fd = os.open(str(self.lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                self._fd = fd
                return self
            except FileExistsError:
                # 持锁进程已消失 -> 抢占过期锁
                try:
                    pid = int(self.lock.read_text() or "0")
                    alive = any(p.pid == pid for p in _iter_pids())
                except (OSError, ValueError):
                    alive = False
                if not alive and time.time() < deadline:
                    try:
                        self.lock.unlink()
                    except OSError:
                        pass
                if time.time() >= deadline:
                    raise TimeoutError(f"等待台账锁超时: {self.lock}")
                time.sleep(self.poll)

    def __exit__(self, *exc):
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
        try:
            self.lock.unlink()
        except OSError:
            pass
        return False


def _iter_pids():
    import ctypes

    class Entry(ctypes.Structure):
        _fields_ = [("dwPID", ctypes.c_uint), ("lpExeName", ctypes.c_wchar_p)]

    kernel32 = ctypes.windll.kernel32
    snapshot = kernel32.CreateToolhelp32Snapshot(2, 0)
    if snapshot == -1:
        return
    entry = Entry()
    entry.lpExeName = ctypes.c_wchar_p(0)
    try:
        if kernel32.Process32First(snapshot, ctypes.byref(entry)):
            while True:
                yield type("P", (), {"pid": int(entry.dwPID)})()
                if not kernel32.Process32Next(snapshot, ctypes.byref(entry)):
                    break
    finally:
        kernel32.CloseHandle(snapshot)


def merge_write(path: Path, updates: dict) -> dict:
    """加锁读取现有台账, 合并 updates 后原子回写, 返回合并结果。"""
    path = Path(path)
    with Locked(path):
        current = {}
        if path.exists():
            try:
                current = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                current = {}
        current.update(updates)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(current, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    return current
