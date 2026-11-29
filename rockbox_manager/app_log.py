# SPDX-License-Identifier: GPL-2.0-only
"""Private, rotating local diagnostics log and last-resort exception hooks.

The log stays on this computer (nothing is uploaded). It records application
events and unexpected errors so a failure in a packaged GUI build, which has no
console, can still be reported. Credentials are masked before writing.
"""
from __future__ import annotations

import logging
import logging.handlers
import os
import re
import sys
import threading
import traceback
from pathlib import Path
from typing import Callable, Optional

LOGGER_NAME = "rockbox_library_manager"
LOG_FILENAME = "rockbox-library-manager.log"
MAX_BYTES = 1024 * 1024
BACKUP_COUNT = 3
_SECRET = re.compile(r"(?i)((?:api[_-]?key|apikey|token|secret|password|passwd|session|authorization|sk|"
                     r"client[_-]?secret)[\"']?\s*[=:]\s*[\"']?(?:bearer\s+|token\s+)?)([^\s&\"',;]+)")
_lock = threading.Lock()
_handler: Optional[logging.Handler] = None

logger = logging.getLogger(LOGGER_NAME)


def redact(text: str) -> str:
    """Mask values that look like credentials in key=value or header form."""
    return _SECRET.sub(lambda m: m[1] + "•••", str(text))


class _RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


class _PrivateRotatingHandler(logging.handlers.RotatingFileHandler):
    """Owner-only files on POSIX, including rotated generations."""

    def _open(self):
        if os.name == "posix":
            fd = os.open(self.baseFilename, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0),
                         0o600)
            os.fchmod(fd, 0o600)
            return os.fdopen(fd, self.mode.replace("w", "a"), encoding=self.encoding, errors=self.errors)
        return super()._open()


def log_directory(base: Path) -> Path:
    return Path(base) / "logs"


def setup(base: Path) -> Path:
    """Configure the file log once; return its path. Safe to call repeatedly."""
    global _handler
    directory = log_directory(base)
    with _lock:
        path = directory / LOG_FILENAME
        if _handler is not None and Path(getattr(_handler, "baseFilename", "")) == path.absolute():
            return path
        directory.mkdir(parents=True, exist_ok=True)
        if directory.is_symlink() or path.is_symlink():
            raise OSError("The application log location must not be a symlink.")
        if os.name == "posix":
            directory.chmod(0o700)
        handler = _PrivateRotatingHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8",
                                          delay=True)
        handler.setFormatter(_RedactingFormatter("%(asctime)s %(levelname)s %(threadName)s: %(message)s"))
        if _handler is not None:
            logger.removeHandler(_handler)
            _handler.close()
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
        _handler = handler
        return path


def shutdown() -> None:
    global _handler
    with _lock:
        if _handler is not None:
            logger.removeHandler(_handler)
            _handler.close()
            _handler = None


def info(text: str) -> None:
    logger.info(text)


def exception(context: str, exc_type, exc, tb) -> str:
    """Log an unexpected exception with its traceback; return a one-line summary."""
    details = "".join(traceback.format_exception(exc_type, exc, tb))
    logger.error("%s\n%s", context, details.rstrip())
    return redact(f"{exc_type.__name__}: {exc}" if exc_type else str(exc))


def install_hooks(notify: Optional[Callable[[str], None]] = None) -> None:
    """Log uncaught exceptions in the main thread and in worker threads.

    ``notify`` receives a short, redacted summary; it must be thread-safe (the
    GUI passes a function that queues work for the Tk thread).
    """
    previous_sys, previous_thread = sys.excepthook, threading.excepthook

    def sys_hook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            previous_sys(exc_type, exc, tb)
            return
        summary = exception("Uncaught exception", exc_type, exc, tb)
        if notify:
            notify(summary)
        previous_sys(exc_type, exc, tb)

    def thread_hook(args):
        if issubclass(args.exc_type, SystemExit):
            return
        name = args.thread.name if args.thread else "thread"
        summary = exception(f"Uncaught exception in {name}", args.exc_type, args.exc_value, args.exc_traceback)
        if notify:
            notify(summary)
        previous_thread(args)

    sys.excepthook = sys_hook
    threading.excepthook = thread_hook
