# SPDX-License-Identifier: GPL-2.0-only
"""Read-only track diagnostics. Matching metadata never establishes audio identity."""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path


def position(value: str) -> int:
    head = str(value or "").split("/", 1)[0].strip()
    return int(head) if len(head) <= 9 and head.isdecimal() else 0


def disc_scope(path: Path, values: dict[str, list[str]]) -> tuple[str, int | str] | None:
    disc = values.get("discnumber", [])
    if not disc:
        return "folder", str(path.parent)
    number = position(disc[0]) if len(disc) == 1 else 0
    return ("disc", number) if number else None


def title_key(value: str) -> str:
    # Keep version text and punctuation apart from straight/curly quotation marks.
    return " ".join(re.sub("['\"‘’“”]", "", value.casefold()).split())


def inspect_tracks(read: dict[Path, dict[str, list[str]]], *, complete: bool) -> list[dict]:
    """Find same-disc numbered title matches and possible gaps in a complete listing.

    Missing disc tags use the physical parent as their scope, so CD1/CD2 folders
    do not manufacture duplicates. Ambiguous multi-value tags are not guessed.
    """
    groups = defaultdict(list)
    disc_states = defaultdict(set)
    for path, values in read.items():
        scope, album = disc_scope(path, values), values.get("album", [])
        if scope is None or len(album) > 1:
            complete = False
            continue
        disc_states[path.parent].add(scope[0])
        groups[(tuple(album), scope)].append((path, values))
    # A missing or inconsistent album tag can split a complete sequence into apparent gaps.
    if len({album for album, _scope in groups}) > 1:
        complete = False
    issues = []
    for (_album, scope), rows in groups.items():
        matched = defaultdict(list)
        numbers = set()
        all_numbered = True
        for path, values in rows:
            tracks, titles = values.get("tracknumber", []), values.get("title", [])
            number = position(tracks[0]) if len(tracks) == 1 else 0
            all_numbered &= bool(number)
            if number:
                numbers.add(number)
            key = title_key(titles[0]) if len(titles) == 1 else ""
            if number and key:
                matched[(number, key)].append(path)
        for (number, _title), paths in matched.items():
            if len(paths) > 1:
                issues.append({"type": "duplicate_track", "paths": paths,
                               "details": f"Track {number} has the same title at the same disc position: "
                                          + ", ".join(p.name for p in paths[:6])
                                          + ". Metadata matches only; audio was not compared."})
        mixed_disc_tags = any(len(disc_states[path.parent]) > 1 for path, _ in rows)
        if complete and all_numbered and numbers and not mixed_disc_tags:
            previous, missing, ranges = 0, 0, []
            for number in sorted(numbers):
                start, end = previous + 1, number - 1
                if start <= end:
                    missing += end - start + 1
                    if len(ranges) < 6:
                        ranges.append(str(start) if start == end else f"{start}–{end}")
                previous = number
            if missing:
                label = f"disc {scope[1]}" if scope[0] == "disc" else Path(scope[1]).name
                issues.append({"type": "track_gaps", "paths": [p for p, _ in rows],
                               "details": f"Possibly incomplete ({label}): {missing} missing numbered position(s) "
                                          f"below the highest track: {', '.join(ranges)}. "
                                          "This may be an intentional selection; no files were changed."})
    return issues
