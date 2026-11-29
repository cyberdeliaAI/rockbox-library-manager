# Repository instructions

## Project and change scope

Rockbox Library Manager is a Python desktop companion for PodBox/Rockbox.
It manages artist/album artwork, library health, album tags, media preparation,
and updates to an existing Rockbox database.

- Read the relevant implementation, callers, tests, and documentation before
  changing behavior.
- Do not remove existing functionality or substantially change its behavior
  or architecture without explicit user permission.
- Preserve existing English identifiers and naming conventions. Do not
  translate comments or documentation solely to change their language.
- Distinguish reproduced bugs from theoretical risks and intentional
  limitations. Check existing safeguards before proposing replacements.
- Preserve GPL-2.0-only licensing and upstream attribution in LICENSE,
  CREDITS.md, and adapted source files.

## Architecture

- `rockbox_library_manager.py`, `rockbox_manager/__main__.py`, and
  `launcher.py`: application entry points and GUI/CLI dispatch. Preserve the
  documented legacy artwork command syntax.
- `gui.py`: Tk application, gallery, settings, activity log, worker coordination,
  and thumbnail cache.
- `library.py`: SQLite physical-folder index, virtual artist identities, and
  fast directory scanner.
- `health.py`: library diagnostics; `tags.py`: metadata reading, edit planning,
  and writing; `tag_editor.py`: review and save UI.
- `album_details.py` / `album_dialog.py`: on-demand, read-only track details;
  `track_checks.py`: shared disc-scoped metadata matches and complete-list gaps.
- `online_info.py` / `info_dialog.py`: explicit, read-only TheAudioDB background
  text, exact identities and bounded private local cache; never fetch on opening.
- `updates.py`: optional public stable-release checks and a daily attempt cache;
  GUI integration uses background workers and the UI queue.
- `artwork_engine.py`: folder/tag matching, artwork retrieval, candidate
  validation/scoring, output, and fetch caches.
- `sources.py`: online providers and shared HTTP caching/rate limiting;
  `picker.py`: interactive artwork selection.
- `folders.py`: explicit consolidation of duplicate physical artist folders.
- `media_tools.py` / `media_dialog.py`: media inspection, verified conversion
  and artwork replacement, backups, and UI.
- `rockbox_database.py` / `database_dialog.py`: binary database parsing,
  preview, backup, update, recovery, and UI.
- `podbox_tools.py` / `podbox_dialog.py`: separate layout-5 PodBox preparation,
  native local previews, complete-library backups, journaled installation/recovery.
  `scripts/build_podbox.py` and `scripts/native/podbox_overlay.c` build pinned
  engines and matching host codecs. Native engines may write only to the local
  overlay. Preserve the original conservative database updater separately.
- `_eq_refit.py` / `eq_tools.py` / `eq_dialog.py`: PodBox numerical fitter,
  reviewed curves/errors and new-file preset export; preserve source presets.
  `guest_credits.py`: read-only prose heuristics in Album details, never tag writes.
- `common.py`, `ui_theme.py`, and `widgets.py`: shared utilities and UI components.
- `listening.py`: reviewed portable-player logs, separate private SQLite history,
  exact-event deduplication, local statistics and export. `scrobbling.py`: explicit
  account authorization, reviewed submissions and per-account service receipts.
  `integrity.py`: read-only full FFmpeg decoding; `activity_dialog.py`: Tk tools.
- `player_content.py` / `content_dialog.py`: PodBox games and e-books on the
  player, reviewed additions (albums, `.pbg`, e-books) with hidden verified copies
  and a recovery journal, backed-up removals, game-save backups and the verified
  cyberdeliaAI/podbox-games catalogue. `pbg.py` / `ebooks.py`: bounded, read-only
  cart and e-book parsers following PodBox's loaders. Never write `.rockbox/library`.
- `playlists.py` / `sync.py`: playlists on this computer and the player (PodBox path
  rules, `/Playlists/*.m3u8`) and the reviewed one-way sync with an on-player
  manifest and append-only log. Never change files the app did not copy; removal
  is opt-in, keeps changed copies and copies without a source, and stops when the
  library looks unavailable. Playlists changed on both sides are three-way merged
  (base: this computer's list at the last sync) after a backup; optional hi-res
  FLAC conversion uses `media_tools.convert_flac` and never touches the library.
- `lyrics.py` / `lyrics_dialog.py`: timed lyrics as PodBox finds them (files up the
  folders, MP3 SYLT), tag-to-.lrc and reviewed LRCLIB lookups; new .lrc files only.
  `notes.py` / `notes_dialog.py`: PodBox liner-notes pages (/Notes, notes.md, bio.md),
  which page wins, checks, new pages and backed-up edits. Never write music files.
  `wiki_notes.py`: explicit MusicBrainz→Wikidata→Wikipedia openings with the CC BY-SA
  source line; never fetch on opening, never replace a page.
- `book_covers.py`: covers for e-books, audiobooks and podcasts and their authors
  (adapted from fetch_pb's art_books.py): the player's own picture rules, explicit
  lookups, reviewed new files in `/Artwork/Covers` and `/Artwork/People` only.
- `people_art.py`: who PodBox shows a picture for (split album artists, guests,
  authors), PodBox's name matching, and verified writes to `/Artwork/People`.
  It also edits `/.rockbox/library/user/known_artists.txt` (reviewed, stale-checked,
  backed up): the only `.rockbox/library` file the app writes.
- `app_log.py`: private rotating diagnostics log and exception hooks.
  `self_update.py`: verified update downloads and install routes (signed Mac app,
  Homebrew, manual portable download); installing is always explicit.
- `tests/`: unit and real Tk dialog tests, with a FLAC fixture.
- `README.md`: a short overview (what it does, download, getting started, guides).
  Workflows, limitations and recovery behavior are documented in `docs/`
  (for example `docs/media-preparation.md` and `docs/rockbox-database.md`).

Keep Tk updates on the UI thread. Follow the existing worker/queue callback
pattern and operation-lock coordination when modifying background operations.

## Runtime and coding conventions

- Support Python 3.10 and later on Windows, macOS, and Linux.
- Required packages: `mutagen>=1.48`, `Pillow>=12.0`, `requests>=2.33`.
  EQ fitting additionally requires `numpy>=1.26` (included in requirements).
  Tkinter must be available; `tkinterdnd2` is optional.
- FFmpeg is an external dependency for FLAC conversion. Artwork processing
  and scanning must remain usable without FFmpeg.
- Packaging uses Hatchling. The version comes from
  `rockbox_manager/__init__.py`.
- Standalone downloads use `rockbox-library-manager.spec`, `scripts/build_app.py`
  and `requirements-build.txt`. Keep GUI and CLI dispatch compatible with source
  runs. Native builds bundle tkinterdnd2; source installations keep it optional.
- Follow existing module boundaries and local code style. Ruff targets Python
  3.10, configures 120-column lines, and checks `E9` and `F`.
  Avoid unrelated reformatting of the adapted artwork engine.

## Existing design and compatibility

- SQLite retains physical artist/album rows. Virtual artist merging changes
  presentation; it does not itself move folders or edit music tags.
  Preserve explicit aliases and "Keep separate" decisions.
- The normal index scan avoids tag parsing. Health checks sample first,
  middle, and last tracks by default; thorough mode checks every track.
  Never infer numbering gaps from sampled/incomplete data or treat metadata
  matches as audio identity. Album details do not write music files.
- Automatic update checks are opt-in and off by default. Preserve credential-free
  requests, timeouts, bounded responses, version validation and fixed release URLs.
- Tag edits require a before/after review and modify selected fields only.
  Existing unchanged values should not trigger unnecessary file rewrites.
- Artwork output is square baseline JPEG, using `folder.jpg` or `cover.jpg`.
  Preserve existing artwork filenames, matching thresholds, candidate scoring,
  provider pacing, and the distinction between automatic and manual selection.
- Configuration retains the existing `RockboxArtistArt` /
  `rockbox-artist-art` locations. Fetch caches live in the music root; the
  SQLite index and thumbnails are local. Preserve existing persisted formats
  or provide a compatible migration.
- Credentials use private atomic writes, with owner-only permissions on POSIX.
- Media preparation backs up originals by default, verifies output before
  replacement, and checks for changed source files. It preserves supported
  tags and embedded pictures. Small artwork is not automatically upscaled.
  Preserve refusal of unsupported multichannel or opaque FLAC metadata.
- Direct database updates support TCH v16 in either byte order and existing
  indexed tracks. Preserve supported `/Music/...` and `/<HDD0>/Music/...` paths,
  row identities, runtime data, and unrelated fields.
- Database updates/restores require verified local backups. Preserve staging,
  stale-preview checks, dirty-master/journal recovery, and path validation.
  Do not broaden format support or guess missing track mappings implicitly.
- Database restore does not undo music tag edits or folder moves. Backups are
  retained without automatic deletion.
- PodBox preparation supports initialized layout 5, iPod Video/Classic, TCH v16,
  artwork format 8 and sound index v3/64-byte records. Preserve player paths,
  reviewed output, unchanged inputs and retained-path runtime verification.
  Never guess Linux's implicit FAT timezone; require explicit mount options.
  Soundscan uses partial audio, dBFS and unknown mtime zero, without music writes.
- Listening import never changes or archives player logs. Unknown timezones need
  an explicit historical offset. Keep receipts separate from statistics and scope
  them by service/account; unknown network outcomes must not be auto-retried.
  Scrobbling is manual and off when its window opens. Keep credentials separate
  from the existing artwork keys and check Last.fm per-track ignored receipts.
- Integrity checks are explicit full reads with external FFmpeg, cancellation,
  bounded diagnostics and source-change detection. They do not repair music,
  normalize audio or establish its original lossless/mastering quality.

## Verification

Install dependencies from `requirements.txt`; development linting uses
`ruff>=0.11,<1`.

Run from the repository root:

    python -m ruff check rockbox_manager tests
    python -m unittest discover -s tests -v

- Use temporary libraries, settings, databases, and copied fixtures for tests.
  Do not test destructive operations against the user's actual player.
- Tk dialog tests require a desktop display. Linux CI uses:

      xvfb-run -a -s "-screen 0 1920x1200x24" \
        python -m unittest discover -s tests -v

- FFmpeg-dependent tests need FFmpeg. Native database interoperability tests
  additionally require `ROCKBOX_DATABASE_TOOL`.
- CI covers Windows, macOS, and Linux on Python 3.10 and 3.13.
- Native builds additionally check Windows x64, Linux x64 and both Mac
  architectures on Python 3.13. Run `python scripts/build_app.py` with the build
  dependencies installed to build and verify an extracted package. Preserve
  archive symlinks, signing integrity, license notices and version/tag checks;
  see `docs/native-builds.md` and `.github/workflows/builds.yml`.
- Build the pinned engines before freezing; see `docs/podbox-tools.md`. Run
  `RLM_TEST_OVERLAY_PROBE=1 python -m unittest discover -s tests -p test_podbox_tools.py -v`
  against temporary fixtures. Preserve the actual C overlay denial probe and
  extracted native decoder checks, and ship the adapted corresponding source.
- Report tests actually executed, skips, and missing prerequisites. Do not
  equate lint success or mocked checks with full player compatibility.

- Homebrew releases use `.github/workflows/homebrew.yml` and
  `scripts/update_homebrew.py`. Preserve stable-only updates, actual archive and
  companion/asset digest verification, both Mac installation checks, read-only
  validation jobs, the dedicated tap deploy key in the publishing job, and
  concurrent-edit/downgrade safeguards. Manual retries must not create releases
  or modify unrelated casks. See `docs/native-builds.md` for credential rotation.

- `scripts/macos_signing.py` signs official Mac builds through a temporary
  keychain and Apple notarization. Keep credentials out of installation/freezing
  and runtime children. Release signing is mandatory for the new recipe; ordinary
  PR builds remain ad-hoc. Preserve extracted app/CLI/team/hardened-runtime,
  stapled-ticket and Gatekeeper checks plus archive-bound publication evidence.
