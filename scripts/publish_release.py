# SPDX-License-Identifier: GPL-2.0-only
"""Attach verified downloads to a release, then (optionally) publish its draft.

The release's assets are compared with the local files by name, size and the
SHA-256 digest GitHub reports. A draft is published only after every download is
present and verified, so `releases/latest` never points at a release whose
downloads are missing or different. Uses the authenticated `gh` CLI.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Callable, Sequence

Runner = Callable[[Sequence[str]], str]


class PublishError(RuntimeError):
    pass


def gh(args: Sequence[str]) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fp:
        for block in iter(lambda: fp.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def find_release(repo: str, tag: str, run: Runner = gh) -> dict:
    """Drafts are not reachable through /releases/tags/{tag}; list releases instead."""
    pages = json.loads(run(["api", "--paginate", "--slurp", f"repos/{repo}/releases?per_page=100"]) or "[]")
    matches = [r for page in pages for r in page if r.get("tag_name") == tag]
    if len(matches) != 1:
        raise PublishError(f"Expected exactly one release for {tag}, found {len(matches)}.")
    return matches[0]


def local_assets(folder: Path) -> dict[str, tuple[int, str]]:
    files = sorted(p for p in Path(folder).iterdir() if p.is_file() and not p.is_symlink())
    if not files:
        raise PublishError("No release downloads were found to publish.")
    return {p.name: (p.stat().st_size, sha256(p)) for p in files}


def verify(release: dict, expected: dict[str, tuple[int, str]]) -> list[str]:
    """Return problems; an empty list means every local download is attached unchanged."""
    remote = {a["name"]: a for a in release.get("assets", [])}
    problems = []
    for name, (size, digest) in expected.items():
        asset = remote.get(name)
        if asset is None:
            problems.append(f"missing {name}")
        elif asset.get("state", "uploaded") != "uploaded" or asset.get("size") != size:
            problems.append(f"incomplete {name}")
        elif asset.get("digest") not in (None, f"sha256:{digest}"):
            problems.append(f"digest mismatch {name}")
        elif asset.get("digest") is None:
            problems.append(f"no digest reported for {name}")
    return problems


def publish(repo: str, tag: str, folder: Path, *, publish_draft: bool = False, run: Runner = gh) -> dict:
    expected = local_assets(folder)
    release = find_release(repo, tag, run)
    if publish_draft and not release.get("draft"):
        raise PublishError(f"{tag} is already public; only a draft can be published by this step.")
    # Same filenames are replaced, as documented for retries of an existing release.
    run(["release", "upload", tag, *(str(Path(folder) / name) for name in expected), "--clobber", "--repo", repo])
    release = find_release(repo, tag, run)
    problems = verify(release, expected)
    if problems:
        raise PublishError("Release downloads were not verified: " + "; ".join(problems))
    if publish_draft:
        run(["release", "edit", tag, "--draft=false", "--repo", repo])
        release = find_release(repo, tag, run)
        if release.get("draft") or verify(release, expected):
            raise PublishError(f"{tag} was not published with its verified downloads.")
    return release


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--publish-draft", action="store_true",
                        help="Publish the draft release after every download is verified")
    args = parser.parse_args(argv)
    try:
        release = publish(args.repo, args.tag, args.assets, publish_draft=args.publish_draft)
    except (PublishError, subprocess.CalledProcessError, OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    state = "draft" if release.get("draft") else "prerelease" if release.get("prerelease") else "public"
    print(f"Verified {len(release.get('assets', []))} downloads on {args.tag} ({state}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
