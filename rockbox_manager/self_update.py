# SPDX-License-Identifier: GPL-2.0-only
"""Verified update downloads and the supported installation routes.

Design follows Tagcast Lite: a download is accepted only from this repository's
fixed release URL, through GitHub's own download hosts, with the exact size and
the SHA-256 digest GitHub publishes for the asset. Installation is a separate,
explicit step:

* ``macos-app``: a signed app outside Homebrew is replaced after its signature,
  Developer ID team (the same as the running copy) and Gatekeeper assessment are
  verified, then restarted.
* ``homebrew``: ``brew upgrade --cask`` keeps Homebrew's own verification.
* ``manual``: Windows/Linux portable folders receive a verified archive to
  extract; the running folder is not replaced.
* ``source``: source checkouts are updated with Git or pip.
"""
from __future__ import annotations

import hashlib
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Callable, Optional, Sequence
from urllib.parse import urljoin, urlparse

import requests

from . import __version__, updates

ALLOWED_HOSTS = {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
APP_BUNDLE = "Rockbox Library Manager.app"
CASK = "cyberdeliaAI/apps/rockbox-library-manager"
BREW_PREFIXES = ("/opt/homebrew", "/usr/local")
Progress = Callable[[int, int], None]
Runner = Callable[..., subprocess.CompletedProcess]


class UpdateError(RuntimeError):
    pass


def running_app_bundle() -> Optional[Path]:
    if not getattr(sys, "frozen", False) or sys.platform != "darwin":
        return None
    for parent in Path(sys.executable).resolve().parents:
        if parent.suffix == ".app":
            return parent
    return None


def homebrew_cask_dir() -> Optional[Path]:
    for prefix in BREW_PREFIXES:
        path = Path(prefix) / "Caskroom" / "rockbox-library-manager"
        if path.is_dir():
            return path
    return None


def is_homebrew_copy(app: Path) -> bool:
    """The running bundle is the one Homebrew's cask installed, not another copy."""
    if homebrew_cask_dir() is None:
        return False
    targets = {(Path(folder) / APP_BUNDLE).resolve() for folder in ("/Applications", Path.home() / "Applications")}
    return app.resolve() in targets


def swappable(app: Path) -> bool:
    """A translocated or non-writable bundle cannot be replaced by this user."""
    return ("/AppTranslocation/" not in str(app) and os.access(app.parent, os.W_OK)
            and os.access(app, os.W_OK))


def install_route() -> str:
    if not getattr(sys, "frozen", False):
        return "source"
    app = running_app_bundle() if sys.platform == "darwin" else None
    if app is not None:
        if is_homebrew_copy(app):
            return "homebrew"
        return "macos-app" if swappable(app) else "manual"
    return "manual"


STATUS_FILE = "install-status.txt"


def read_install_status(folder: Path) -> Optional[str]:
    """The result a post-exit helper left for this launch, read once."""
    path = Path(folder) / STATUS_FILE
    try:
        text = path.read_text(encoding="utf-8", errors="replace")[:500].strip()
        path.unlink()
    except OSError:
        return None
    return text or None


def download(version: str, asset: dict, folder: Path, *, progress: Progress = lambda *_: None,
             cancel: Optional[threading.Event] = None, session_factory=requests.Session) -> Path:
    """Stream the release asset to ``folder``; keep it only if size and SHA-256 match."""
    if not re.fullmatch(r"[0-9a-f]{64}", str(asset.get("sha256", ""))):
        raise UpdateError("The release does not describe a verifiable download.")
    return fetch_verified(updates.download_url(version, asset["name"]), asset, folder, progress=progress,
                          cancel=cancel, session_factory=session_factory)


def fetch_verified(url: str, asset: dict, folder: Path, *, progress: Progress = lambda *_: None,
                   cancel: Optional[threading.Event] = None, session_factory=requests.Session,
                   max_bytes: int = updates.MAX_DOWNLOAD) -> Path:
    """Download a GitHub release asset from a fixed URL; keep it only if size and SHA-256 match."""
    cancel = cancel or threading.Event()
    name, size, expected = asset["name"], int(asset["size"]), str(asset["sha256"])
    if not 0 < size <= max_bytes or not re.fullmatch(r"[0-9a-f]{64}", expected) or Path(name).name != name:
        raise UpdateError("The release does not describe a verifiable download.")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    final, partial = folder / name, None
    digest, received = hashlib.sha256(), 0
    try:
        with session_factory() as session:
            session.trust_env = False  # No netrc credentials or proxy-injected cookies.
            for _ in range(6):
                parsed = urlparse(url)
                if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS:
                    raise UpdateError("The download was redirected outside GitHub; nothing was kept.")
                response = session.get(url, stream=True, allow_redirects=False, timeout=(5, 30),
                                       headers={"User-Agent": f"Rockbox Library Manager/{__version__}"})
                if response.status_code in (301, 302, 303, 307, 308):
                    url = urljoin(url, response.headers.get("Location", ""))
                    response.close()
                    continue
                break
            else:
                raise UpdateError("Too many redirects while downloading the update.")
            with response:
                if response.status_code != 200:
                    raise UpdateError(f"GitHub returned HTTP {response.status_code} for the download.")
                declared = response.headers.get("Content-Length")
                if declared is not None and declared.isdigit() and int(declared) != size:
                    raise UpdateError("The download size differs from the release.")
                with tempfile.NamedTemporaryFile(dir=folder, prefix=".rlm-", suffix=".part", delete=False) as fp:
                    partial = Path(fp.name)
                    for chunk in response.iter_content(1024 * 1024):
                        if cancel.is_set():
                            raise UpdateError("Download cancelled; nothing was kept.")
                        received += len(chunk)
                        if received > size:
                            raise UpdateError("The download is larger than the release describes.")
                        digest.update(chunk)
                        fp.write(chunk)
                        progress(received, size)
                    fp.flush()
                    os.fsync(fp.fileno())
        if received != size or digest.hexdigest() != expected:
            raise UpdateError("The download did not match the published SHA-256 digest and was deleted.")
        os.replace(partial, final)
        return final
    except requests.RequestException as exc:
        raise UpdateError("The download failed. Check the connection and try again.") from exc
    finally:
        if partial is not None:
            partial.unlink(missing_ok=True)


def _run(args: Sequence[str], run: Runner, *, timeout: float = 120) -> subprocess.CompletedProcess:
    from .frozen_runtime import external_environment
    return run(list(args), capture_output=True, text=True, timeout=timeout, env=external_environment())


def team_identifier(app: Path, run: Runner = subprocess.run) -> Optional[str]:
    result = _run(["codesign", "--display", "--verbose=4", str(app)], run)
    detail = (result.stdout or "") + (result.stderr or "")
    match = re.search(r"^TeamIdentifier=([A-Z0-9]{10})$", detail, re.M)
    if result.returncode or not match or "Authority=Developer ID Application:" not in detail:
        return None
    return match[1]


def stage_macos(archive: Path, stage: Path, version: str, current: Path, run: Runner = subprocess.run) -> Path:
    """Extract and verify the new app next to nothing else in a fresh folder."""
    team = team_identifier(current, run)
    if team is None:
        raise UpdateError("This copy is not signed with a Developer ID. Install the update manually.")
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    if _run(["ditto", "-x", "-k", str(archive), str(stage)], run, timeout=600).returncode:
        raise UpdateError("The update archive could not be extracted.")
    app = stage / APP_BUNDLE
    if app.is_symlink() or not app.is_dir() or sorted(p.name for p in stage.iterdir()) != [APP_BUNDLE]:
        raise UpdateError("The update archive does not contain exactly the application.")
    if _run(["codesign", "--verify", "--deep", "--strict", str(app)], run, timeout=600).returncode:
        raise UpdateError("The new application's signature is not valid.")
    if team_identifier(app, run) != team:
        raise UpdateError("The new application is not signed by the same Developer ID team.")
    if _run(["spctl", "--assess", "--type", "execute", str(app)], run).returncode:
        raise UpdateError("Gatekeeper did not accept the new application.")
    with (app / "Contents/Info.plist").open("rb") as fp:
        bundle_version = plistlib.load(fp).get("CFBundleShortVersionString")
    if bundle_version != version:
        raise UpdateError(f"The application reports version {bundle_version}, not {version}.")
    return app


def _wait(pid: int) -> str:
    return f"#!/bin/sh\nwhile kill -0 {int(pid)} 2>/dev/null; do sleep 0.5; done\n"


def swap_script(current: Path, staged: Path, pid: int, status: Path, version: str = "") -> str:
    """A POSIX shell helper: wait for this process, swap bundles, roll back on failure, report, reopen."""
    c, s, b, f = (shlex.quote(str(p)) for p in (current, staged, current.with_name(current.name + ".previous"),
                                                status))
    ok, failed = (shlex.quote(text) for text in (f"installed {version}".strip(),
                                                 "failed: this copy could not be replaced; nothing was changed"))
    return (_wait(pid) + f"rm -rf {b}\n"
            f"if ! mv {c} {b}; then printf %s {failed} > {f}; open {c}; exit 1; fi\n"
            f"if mv {s} {c}; then rm -rf {b}; printf %s {ok} > {f}; else mv {b} {c}; printf %s {failed} > {f}; fi\n"
            f"open {c}\n")


def homebrew_script(pid: int, brew: str, app: Path, status: Path, log: Path, version: str) -> str:
    """Upgrade through Homebrew only after this process has exited, then reopen and report."""
    b, a, f, lg, cask = (shlex.quote(str(x)) for x in (brew, app, status, log, CASK))
    ok, failed = (shlex.quote(text) for text in (f"homebrew {version}", "failed: brew upgrade did not finish; see the update log"))
    return (_wait(pid) + f"if {b} upgrade --cask {cask} >> {lg} 2>&1; then printf %s {ok} > {f}; "
            f"else printf %s {failed} > {f}; fi\nopen {a}\n")


def launch_after_exit(script: str, folder: Path, popen=subprocess.Popen) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "install-update.sh"
    path.write_text(script, encoding="utf-8")
    path.chmod(0o700)
    popen(["/bin/sh", str(path)], start_new_session=True, stdin=subprocess.DEVNULL,
          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    return path


def brew_executable() -> Optional[str]:
    for prefix in BREW_PREFIXES:
        path = Path(prefix) / "bin/brew"
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def downloads_folder() -> Path:
    folder = Path.home() / "Downloads"
    return folder if folder.is_dir() else Path.home()
