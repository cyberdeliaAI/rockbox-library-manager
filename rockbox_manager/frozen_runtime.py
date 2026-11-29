# SPDX-License-Identifier: GPL-2.0-only
"""Frozen-build runtime details: system programs keep their own libraries on Linux, and a
double-clicked Windows command-line executable opens the windowed application instead."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Callable

# The windowed executable next to the command-line one in a Windows package (rockbox-library-manager.spec).
WINDOWED_APP = "Rockbox Library Manager.exe"


def external_environment() -> dict[str, str] | None:
    if not getattr(sys, "frozen", False) or sys.platform != "linux":
        return None
    env = os.environ.copy()
    original = env.get("LD_LIBRARY_PATH_ORIG")
    if original:
        env["LD_LIBRARY_PATH"] = original
    else:
        env.pop("LD_LIBRARY_PATH", None)
    return env


def console_process_count() -> int:
    """How many processes share this console: 1 when Windows opened the console for this program alone.

    A terminal (Command Prompt, PowerShell) shares its console with the programs it starts; a
    double-click in Explorer gives a console program a new console of its own. 0 means no console
    or no answer.
    """
    try:
        import ctypes
        processes = (ctypes.c_ulong * 4)()
        return int(ctypes.windll.kernel32.GetConsoleProcessList(processes, len(processes)))
    except (AttributeError, ImportError, OSError):
        return 0


def open_windowed_app(executable: str | None = None, console_processes: Callable[[], int] = console_process_count,
                      popen: Callable[..., object] = subprocess.Popen) -> bool:
    """Start the windowed application when the Windows command-line executable was double-clicked.

    Without this, the command-line executable opens the application but keeps its own console
    window open behind it. Started from a terminal it stays the command line. Returns True when
    the windowed application was started and this process can end.
    """
    if not getattr(sys, "frozen", False) or sys.platform != "win32":
        return False
    current = Path(executable or sys.executable)
    app = current.with_name(WINDOWED_APP)
    if current.name.casefold() == app.name.casefold() or not app.is_file():
        return False
    if console_processes() != 1:
        return False
    env = os.environ.copy()
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"  # A separate application, not a child of this one.
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        popen([str(app)], cwd=str(app.parent), env=env, creationflags=flags, close_fds=True,
              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return False  # Open the application here, as before.
    return True
