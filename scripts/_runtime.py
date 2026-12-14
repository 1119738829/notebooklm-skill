#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Runtime discovery, Python bridge, and proxy-aware environment helpers for NotebookLM skill."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
ASSETS_D3_DIR = SKILL_DIR / "assets" / "d3"

DEFAULT_PY314 = Path(r"D:\ai\apps\Python314\python.exe")
DEFAULT_UV_NLM_PY = Path(r"D:\ai\apps\uv-tools\notebooklm-py\Scripts\python.exe")
DEFAULT_NLM_EXE = Path(r"D:\ai\apps\tools\notebooklm.exe")
DEFAULT_NLM_MCP_EXE = Path(r"D:\ai\apps\tools\notebooklm-mcp.exe")


def configure_stdio() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


def ensure_scripts_on_path() -> None:
    sdir = str(SCRIPTS_DIR)
    if sdir not in sys.path:
        sys.path.insert(0, sdir)


def find_py314() -> str:
    if DEFAULT_PY314.exists():
        return str(DEFAULT_PY314)
    found = shutil.which("python")
    return found or sys.executable


def find_notebooklm_python() -> str | None:
    if DEFAULT_UV_NLM_PY.exists():
        return str(DEFAULT_UV_NLM_PY)
    roaming = Path.home() / "AppData" / "Roaming" / "uv" / "tools" / "notebooklm-py" / "Scripts" / "python.exe"
    if roaming.exists():
        return str(roaming)
    return None


def find_notebooklm_exe() -> str:
    if DEFAULT_NLM_EXE.exists():
        return str(DEFAULT_NLM_EXE)
    found = shutil.which("notebooklm")
    if found:
        return found
    local_bin = Path.home() / ".local" / "bin" / "notebooklm.exe"
    if local_bin.exists():
        return str(local_bin)
    raise FileNotFoundError("notebooklm CLI executable not found in D:\\ai\\apps\\tools or PATH")


def _port_open(host: str, port: int, timeout: float = 0.6) -> bool:
    sock = socket.socket()
    sock.settimeout(timeout)
    try:
        sock.connect((host, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def _wininet_proxy() -> str | None:
    if os.name != "nt":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as k:
            enabled, _ = winreg.QueryValueEx(k, "ProxyEnable")
            if not enabled:
                return None
            server, _ = winreg.QueryValueEx(k, "ProxyServer")
            if isinstance(server, str) and server.strip():
                val = server.strip()
                if "=" in val:
                    for part in val.split(";"):
                        if part.lower().startswith("https="):
                            val = part.split("=", 1)[1]
                            break
                if not val.startswith(("http://", "https://", "socks")):
                    val = "http://" + val
                return val
    except OSError:
        return None
    return None


def build_notebooklm_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault("PYTHONUTF8", "1")
    has_proxy = any(env.get(k) for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"))
    if not has_proxy:
        proxy = _wininet_proxy()
        if not proxy and _port_open("127.0.0.1", 7897):
            proxy = "http://127.0.0.1:7897"
        if proxy:
            env["HTTP_PROXY"] = proxy
            env["HTTPS_PROXY"] = proxy
    if extra:
        env.update(extra)
    return env


def ensure_proxy_env_in_process() -> None:
    env = build_notebooklm_env()
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "PYTHONUTF8"):
        if k in env and k not in os.environ:
            os.environ[k] = env[k]


def reexec_with_notebooklm_if_needed(script_file: str, argv: list[str]) -> None:
    try:
        import notebooklm  # noqa: F401
        ensure_proxy_env_in_process()
        return
    except ImportError:
        target_py = find_notebooklm_python()
        if not target_py or Path(target_py).resolve() == Path(sys.executable).resolve():
            raise SystemExit(
                "ERROR: notebooklm Python package not available in current interpreter and uv-tool venv not found."
            )
        env = build_notebooklm_env()
        proc = subprocess.run([target_py, script_file, *argv], env=env)
        raise SystemExit(proc.returncode)


def reexec_with_py314_if_needed(
    script_file: str,
    argv: list[str],
    required_modules: tuple[str, ...] = (),
) -> None:
    missing = []
    for mod in required_modules:
        try:
            __import__(mod)
        except ImportError:
            missing.append(mod)
    if not missing:
        return
    target_py = find_py314()
    if not target_py or Path(target_py).resolve() == Path(sys.executable).resolve():
        raise SystemExit(f"ERROR: missing Python modules ({', '.join(missing)}) and D:\\ai\\apps\\Python314\\python.exe not found.")
    env = dict(os.environ)
    env.setdefault("PYTHONUTF8", "1")
    proc = subprocess.run([target_py, script_file, *argv], env=env)
    raise SystemExit(proc.returncode)


def run_cli_json(args: list[str], *, profile: str | None = None, timeout: int = 120) -> tuple[int, Any, str]:
    exe = find_notebooklm_exe()
    cmd = [exe]
    if profile:
        cmd += ["--profile", profile]
    cmd += args
    env = build_notebooklm_env()
    proc = subprocess.run(
        cmd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    raw = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    parsed = None
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = raw
    return proc.returncode, parsed, err
