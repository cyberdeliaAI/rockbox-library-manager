# Rockbox Library Manager — independent review

**Reviewed baseline** `a30e157` on `feature/windows-app-start`, before the changes prepared for `1.6.0-beta.2`.

**Release assessment.** All three high-priority recommendations are implemented and covered by
regression tests. The local macOS arm64 build passed its extracted-package checks. The full suite
passed with one Windows-only skip. I recommend testing beta 2 on removable media
before stable release. The Windows startup change still needs verification on Windows.

## Product and development context

The [1.5 preparation research](docs/podbox-desktop-tools-research.md) and
[artwork study](docs/podbox-art-cache-research.md) describe earlier design choices. The
[current preparation guide](docs/podbox-tools.md) and native fixtures show which parts shipped. The
[history and integrity work](https://github.com/cyberdeliaAI/rockbox-library-manager/pull/10) and the
[six-phase PodBox plan](https://github.com/cyberdeliaAI/rockbox-library-manager/pull/11) are already
represented in the tree. The
[Windows startup change](https://github.com/cyberdeliaAI/rockbox-library-manager/pull/15) was the branch
tip at the start of the review.

At review time the package still identified itself as `1.6.0-beta.1`. The diff from that tag to the
reviewed commit covered 76 files and 14,877 insertions, including tests and guides. The
[beta 2 release notes](CHANGELOG.md#160-beta2) cover updates, player content, sync, lyrics, notes
and covers. The new version distinguishes the builds in user reports. A packaged upgrade from
beta 1 still needs verification.

## Findings and changes, in impact order

I reproduced the main failures using temporary folders, synthetic player layouts and copied fixtures.
Preventive changes based on code inspection are identified separately.

### High — protect the reviewed selection and the user's edits

**Sync treated an unreadable selection as a deselection.** After a successful sync, increasing a selected
playlist beyond its 4 MiB read limit put both the playlist and its one exclusive track on the removal
list. The missing-source guard also exempted collections under ten files.

`sync.py` stops a review on directory traversal errors and suppresses removals for incomplete selections.
The documented majority-missing guard applies to small collections too. Tests cover a missing list, an
oversized list, a directory error and a small disconnected collection.

**A reviewed plan could become stale.** Editing a local playlist after review still applied its old
bytes. Editing a player cover while its replacement was being copied lost the edit. The dialog also left
the plan active after a typed library-path change.

Sync checks local playlists before removals, rechecks copy sources after staging, and compares the player
file with its recorded SHA-256 before deletion or replacement. Merges check the reviewed player version
and require a backup outside the player. A changed target is kept and reported. The real Tk test checks
that editing the path invalidates the plan and that options are locked during work.

**Tag review did not constrain the write.** An external genre edit was replaced after review. A track
needing a date edit also received every other ticked field, including fields absent from its change list.

`tag_editor.py` submits only each track's reviewed differences. `tags.write_edits` checks the current
values before saving, skips a conflicting track and preserves unrelated edits. The Tk regression covers
all three outcomes in one album. Optional folder-merge retagging reuses the writer and skips unchanged
album artists.

**Health could refer to the wrong library.** Two old findings survived a successful scan of an empty
second root. Health actions used the current folder even when its index belonged to another root.

`LibraryDB.commit_scan` retires the previous report in the same transaction as a successful root switch.
Health actions check that the chosen folder matches the index before opening files or resolving artists.
Failed scans retain the prior index and report. Explicit artist identities remain intact.

### High — all three follow-up recommendations implemented

1. **Inspect every planned change and distinguish sync outcomes.** The old dialog stopped at 5,000
   rows while applying the full plan. The [Sync dialog](rockbox_manager/content_dialog.py) now
   displays 250 rows per page with a separate **Show removals only** filter and a selectable full
   path and note. Changing the view leaves the plan and removal permission untouched. The full
   totals and confirmation cover every page. **Export full plan…** writes a new local JSON file
   with all actions, generated playlists, choices, selection, paths and warnings. Exports contain
   private library data. Existing files and destinations on the player are refused.

   [Tk tests](tests/test_content_dialog.py) navigate a synthetic plan with 5,001 removals and one
   addition, inspect the last path, export all 5,002 actions while filtered and decline the full
   confirmation. No files are deleted in that test. Measuring the window revealed that the tables
   could hide the summary and messages. Both now have reserved space at 860 × 600 and 1120 × 760.

   [Sync](rockbox_manager/sync.py) previously advanced `last_sync` during cleanup even on error.
   It now advances only on completion without skipped operations. The optional `last_attempt`
   records the time and outcome of a completed, partial, cancelled or failed run. The dialog shows
   the last completion and any subsequent incomplete attempt. Preflight refusals leave the manifest
   alone. A disconnect can prevent a status write. Older timestamps cannot be reclassified reliably.
   The journal and log still recover completed files independently of these display fields.

2. **Resolve repeated tracks explicitly.** For previous computer list `A A B`, player `A B` and
   computer `A A B C`, the old set merge silently restored the second `A`. Matching each normalized
   path by occurrence now suggests `A B C`. The suggestion keeps computer order and places player
   additions after their nearest surviving predecessor, or at the start. Identical additions at the
   same occurrence count once. This rule cannot recover intent when identical tracks were reordered.

   The review offers numbered previews of the proposed merge and both originals. An unresolved
   choice blocks the entire sync, including direct calls to `apply_sync`. Keeping the player version
   preserves its bytes and records the computer list for future comparisons. Replacements recheck the
   player version and require a verified local backup. Selecting a list leaves the music selection
   intact. A regression test caught a second-sync removal of a track still referenced by a retained
   player list. When removals are possible, Sync checks the selected lists again and protects their
   referenced copies. [Tests](tests/test_sync.py) cover all three choices, a previous merge, changed
   player bytes, cancellation, a simulated disk failure and skipped conversions.

3. **Discover albums containing only numbered disc folders.** The original fast scan returned zero
   artists and albums for `Artist/Album/CD1` and `CD2`. The [scanner](rockbox_manager/library.py)
   now checks one additional level using the player's existing CD, Disc and Disk naming rule. It
   records one physical album at the parent, with artwork there. Mixed layouts also yield one row.
   Ordinary discovery still reads directory entries without parsing tags. Sync retains per-disc
   selection and paths. Existing libraries need a rescan followed by Health to include these albums.

   [Scan tests](tests/test_scan_safety.py) cover aliases, **Keep separate**, non-disc names, deeper
   nesting, linked folders, cancellation and read errors. Failed and cancelled scans preserve the
   previous index. A [real FLAC test](tests/test_tags_health.py) checked all four tracks across two
   discs without false duplicate-number findings.

**Cost and boundary.** Sync now reads files about to be replaced or removed to verify their contents.
This can add time on a mechanical player. Ordinary comparisons still use size and time first. A local
source edit that preserves both can evade detection. Independent writers have no shared lock across the
final filesystem operation. Tag editing remains an in-place, per-track operation. Other tracks can
succeed when one fails.

### Medium — make reports truthful and transfers recoverable

- **Health and Album details.** A superscript `²` passed the digit test but failed integer conversion.
  Both views aborted. They now use bounded decimal positions. Number warnings use the same normalized
  disc or physical folder as title-based matches. Conflicting album tags suppress artificial gap reports.
  Two identical `GENRE` values no longer trigger a database-blocker warning when the actual database
  reader accepts them.
- **Coverage.** A vanished indexed album could silently contribute zero findings. Health now reports an
  incomplete listing, records readable versus discovered tracks with the results, checks for cancellation
  inside albums and keeps prior results on cancellation. The count survives a change of the next scan's
  checkbox. It covers indexed albums only. Matching metadata cannot establish audio identity, and a
  successful full decode cannot establish provenance.
- **Copy estimates and partial success.** Sync previously counted only net growth for replacements even
  though a full temporary copy must fit beside the old file. The estimate now follows the copy order and
  checks current space again at apply time. A failed new FLAC conversion used to leave a generated
  playlist pointing to an absent track. The list now omits that addition and the next successful sync
  restores it. Existing player additions still participate in the three-way merge.
- **Temporary files and player state.** A mocked HTTP 404 deleted a pre-existing update partial before
  the request had written any bytes. Updates and game downloads now use an exclusive temporary file per
  transfer. Preventive changes give the copy journal and sync manifest their own exclusive temporary
  files, reject linked state files and restrict sync destinations to `/Music` and `/Playlists`. Invalid
  saved selections cannot turn a string such as `"false"` into removal consent. These checks do not
  authenticate a player's manifest.
- **Discoverability.** The interface now points from tag edits to **Player → Rockbox database…**. The
  guides distinguish editable fields, sampled checks and full decoding, and explain when external FFmpeg
  is needed. The [Sync guide](docs/player-content.md) explains the display filter, export, backup
  and repeated-track choices. The [library guide](docs/library-and-artwork.md) explains disc recognition.

### Performance measurements

The first review measured five consecutive runs per checkout on the same Mac. The table shows medians
in milliseconds before the three follow-up changes. USB, network and GUI rendering time are excluded.

| Operation | Baseline | Revised |
| --- | ---: | ---: |
| Fast directory index | 3.61 | 3.44 |
| Default sampled Health | 16.16 | 17.23 |
| Thorough Health | 73.91 | 51.61 |
| Playlist merge with 2,000 paths and changed labels | 280.72 | 3.81 |

The scan fixture used 50 album folders with 12 copies of a tagged silence FLAC each, reusing a temporary
SQLite index. The sampled scan pays a small cost for explicit traversal checks. Resolving each parent
once and checking individual links avoids repeated full path resolution. Thorough scans still re-list the
album before inferring gaps.

The merge test called `sync._merge` with the same ordered paths in the base, player and computer lists,
and a different recorded payload digest. The old counter for removed entries rebuilt the entire set of
player keys for every base entry. The first revision removed that repeated work.

The follow-up compared the first revision with the final code in the same process, again using five
runs and reporting medians. Grouping additions by predecessor removed repeated searches and list
insertions. The extra occurrence matching costs some time on label-only updates.

| Local playlist case | First revision (ms) | Final (ms) |
| --- | ---: | ---: |
| `merge_entries` with 2,000 player-only additions to empty lists | 220.53 | 0.50 |
| `_merge` with 2,000 unchanged paths and a different label digest | 4.97 | 6.56 |

For lists without repeats the old and new ordering agreed in 4,096 comparisons, covering every
combination of ordered subsets of three distinct tracks across the three lists.

## Remaining priorities and proposals

These are recommendations for review before changing behavior or architecture.

### Medium — make the product easier to trust

4. **Explain what the player will see.** A read-only “Why is this missing?” action could follow one track
   from its library path through its proposed player path, database membership, artwork choice, lyrics
   and notes precedence. Give a plain-language next step and expandable evidence with exact paths and
   matching rules. Start with one missing cover and one track absent from the database. Keep network
   access and repairs explicit. This would connect the app's strongest existing capabilities for
   first-time owners and experienced maintainers.
5. **Keep slow reads off Tk.** `SyncDialog.__init__` calls `remembered_state` synchronously. An interrupted log
   can lead to hashing a large player copy before the window opens. Load that state via the existing
   worker queue, discard stale results and measure time to first usable interaction with a delayed
   device. Separately profile `_existing`, which lists every ancestor for each path. Any directory cache
   should last only for one review and never replace the final write checks.
6. **Bound remaining inputs.** `sources.Http.json` limits cache entries and paces requests, but buffers
   the full response before parsing. Sync also loads the complete manifest and log. Define byte limits
   from representative libraries, stream log records and test oversized or truncated data. Preserve
   recovery evidence when a limit is exceeded. This is a resource-use risk identified by inspection. No
   service compromise or memory failure was observed.

### Lower — simplify maintenance without a rewrite

The separation between the fast physical index, virtual artist identities, on-demand tag reads, private
history and service receipts is worth keeping. Preserve the two database workflows. Updating known TCH
rows and building a layout-5 PodBox library have different recovery and compatibility requirements.
Retain the native write-denial probe, unknown-outcome scrobble receipts, fixed update hosts, digest
checks and signed Mac staging checks.

`gui.py` is roughly 4,450 lines and coordinates unrelated tools. Extract one controller at a time when
those screens next change, starting with player refresh and stale-result handling. Keep Tk updates on the
UI thread and test close, cancellation and lock release for each extraction. A framework or database
rewrite has no demonstrated payoff here.

The README still shows 1.1-era screenshots. Replace them with a short local-library and player
walkthrough. For technical users, add a capability table showing which formats the index, Sync, Health
and Audio integrity actually examine. Their extension sets differ. For example, Sync includes `.m4b` and
the standard index does not.

## Verification

- Tested on macOS arm64 with Python 3.14.10, Tk 9.0.4, FFmpeg 9.1 and Ruff 0.17.8. The final temporary
  environment used `requirements-build.txt`, including runtime dependencies, tkinterdnd2 and PyInstaller.
  The baseline suite ran 383 tests with 12 skips before building the optional native tools. The first
  review finished with 407 passes and one skip.
- `python -m ruff check rockbox_manager tests` and `git diff --check` passed. Checked
  `python -m rockbox_manager --version` and compared `artwork --help` with the legacy `both --help`
  output.
- Built the [pinned PodBox engines](docs/podbox-tools.md) at `a438f3a` with nine host codecs. All 15
  tests in `test_podbox_tools.py` passed with `RLM_TEST_OVERLAY_PROBE=1`, including native sound
  decoding, overlay denial, stale input and recovery tests. Built the
  [Rockbox host database tool](docs/rockbox-database.md) at `44e7c00` in a separate disposable checkout
  using the documented macOS compiler adjustments. The native build, Python update and native rebuild
  test passed.
- The final `python -m unittest discover -s tests -v` run used both native tools through
  `RLM_PODBOX_TOOLS` and `ROCKBOX_DATABASE_TOOL`, with the overlay probe enabled.
  **421 tests in 74.271 seconds. 420 passed, 1 skipped, 0 failures or errors.** The one skip requires
  a real Windows console. The separate 15-test native run is included in this total.
- Both Python entry points and the built wheel report `1.6.0-beta.2`. The wheel filename and
  macOS bundle version use the equivalent `1.6.0b2`.
- Built an ad-hoc macOS arm64 package in a temporary copy with
  `python scripts/build_app.py --release-tag v1.6.0-beta.2`.
  The extracted app passed strict signature verification, both GUI and CLI smoke checks and the
  standalone CLI commands. The ZIP matched its SHA-256 file. macOS printed two
  `sandbox_extension_issue_file_to_process` permission warnings for the extracted bundle. Both
  smoke reports returned `ok` and the build exited successfully. This was a disposable test build.
- The suite uses real Tk windows, local FLAC copies, FFmpeg, temporary databases and simulated failures.
  Online services and account submissions were not exercised live. No physical player, Windows Explorer
  launch, Linux mount, Developer ID signing, notarization or signed update installation was tested.
  Publication and signing are separate release steps.
