# Changelog

## Unreleased

- Windows: double-clicking the command-line `rockbox-library-manager.exe` now
  opens the application without leaving a console window open behind it; from
  Command Prompt or PowerShell it is still the command line. Only
  `Rockbox Library Manager.exe` carries the app icon, so the application is the
  obvious one to open.
- Add **Player** to the sidebar with access to PodBox preparation, Rockbox
  database updates, media preparation, EQ, listening history and integrity checks.
- Add read-only player inspection for firmware, PodBox layout, database masters,
  artwork-cache location, sound-index record count and interrupted installations.
- Show a sidebar link to the release page when a newer stable version is available.
- Accept PodBox databases with audiobook series numbers, which PodBox stores in
  the upper half of each entry's flag word; the Rockbox database updater and
  PodBox preparation preserve them verbatim and still refuse unknown flag bits.
- Read PodBox's typed EQ presets (`eq filter N: cutoff, q, gain, TYPE`) in EQ
  Refit, fit each band with its own filter type and export in the source format.
- Import PodBox's default `playback.log` (and rotated `playback_NNNN.log`) into
  listening history with an explicit UTC offset, reading each logged track's tags
  on the player the way PodBox fills `.scrobbler.log`, so both logs deduplicate.
- Build the PodBox preparation engines and host codecs from PodBox
  `a438f3a`, adding full Unicode names, series numbers and current soundscan flags.
- Keep a private, rotating application log (1 MiB × 3, owner-only on POSIX, with
  credentials masked) for errors in the packaged app, which has no console.
  Unexpected interface and worker errors are logged with their traceback and
  reported once; **Settings → Local data → Open log folder** opens the logs.
- Save settings atomically with a `config_version`, and keep an unreadable
  settings file for recovery instead of overwriting it.
- Verify every attached release download against its SHA-256 digest and support
  draft-first publication; pin workflow actions to commit SHAs with Dependabot
  updates and add a single aggregated **Verified** test check.
- Show release notes and the time of the last check in **Settings → Application
  updates**, and offer a release only once this system's download is attached
  with a SHA-256 digest. Install verified updates in the app: signed Mac apps
  (same Developer ID team, Gatekeeper, version) are swapped and restarted,
  Homebrew copies use `brew upgrade --cask`, and Windows/Linux receive a
  verified download to extract. Automatic checks remain optional and off.
- Turn **Player** into the central place for the connected player: name, model,
  firmware, storage bar, layout, database and sound-index files, the last local
  library backup and interrupted installations, read from fixed paths only.
- Keep only settings in **Settings**; open tools from **Player** or the new
  **Player** menu. Add **Help** with a welcome guide (shown once on a first start
  without a music folder), keyboard shortcuts, the user guide, issue reporting
  and the log folder.
- Add **Add to player…** for albums, PodBox games and e-books: reviewed placement
  in `/Music/<Album artist>/<Album>`, `/Games` and `/Books/<Author>`, FAT-safe
  names and path lengths, case-insensitive collision checks (never overwriting),
  free-space checks, hidden verified copies with a recovery journal, and game
  updates by save id with a backup of the previous cart.
- List games (with logos, save-id and compatibility checks) and e-books (DRM and
  format checks) on the player; back up game saves; remove games and e-books
  into verified local backups; fetch SHA-256-verified games from
  cyberdeliaAI/podbox-games for review.
- Add **Sync with player**: choose artists, albums and playlists from a library on
  this computer, review additions, updates, optional removals and kept files with
  a size check, and sync through verified hidden copies. A manifest and an
  append-only log on the player record what was copied; files the app did not
  copy, copies changed on the player and copies whose source is gone are kept,
  and nothing is removed when the library looks unavailable.
- Read `.m3u`/`.m3u8` playlists from this computer in **Add to player** (tracks to
  their album folders, the playlist to `/Playlists` as `.m3u8`), and list
  `/Playlists` on the player with missing-track checks and backed-up removal.
- Add **People pictures…**: list featured artists, shared album artists and
  authors PodBox shows a picture for, matched with PodBox's name rules, and
  fetch missing ones into `/Artwork/People` through the existing artist-artwork
  sources without replacing existing pictures.
- Add **Lyrics…** for an album, an artist or the whole player: check each track
  the way PodBox's Lyrics screen finds lyrics (`.lrc`/`.lrc8`/`.snc` by track
  name or title up the folders, MP3 SYLT), flag files it can't show (UTF-16,
  untimed), save timed lyrics kept in tags as `.lrc`, and look up missing ones on
  LRCLIB on request for review. New `.lrc` files are UTF-8 with a byte-order mark,
  verified, and never replace a file; lookups LRCLIB couldn't answer are cached
  privately. Lyrics now go with playlist tracks in **Add to player** and **Sync**.
- Add liner notes and biographies: a **Notes** tab on the Player page lists PodBox
  pages in `/Notes` and beside the music (which one the player uses, pages from
  `fetch_pb`, whether liner notes are on) and writes, edits and removes them;
  **Liner notes…** edits an album's `notes.md`. The editor inserts a section per
  track from the tags, PodBox's pieces and, on request, TheAudioDB text with its
  source, and checks PodBox's limits. New pages never replace a file; edits are
  saved only if the page is unchanged since it was opened, after a verified backup.
- Keep LRCLIB's word timing in new `.lrc` files (enhanced LRC, read by PodBox's
  Highlight Sung Words), falling back to line timing when it can't be read.
- Add **From Wikipedia…** to the Notes tab and the page editor: the opening of an
  album's or artist's Wikipedia article, found through MusicBrainz and Wikidata,
  only on request, with Wikipedia's CC BY-SA source line; pages are reviewed and
  saved as new files only.
- Add **Known artists…**: edit `/.rockbox/library/user/known_artists.txt` with
  suggestions for guest credits PodBox splits into several names, saved after a
  review with a verified backup.
- Sync merges a playlist edited on both the player and this computer, keeping the
  player's additions and removals in later syncs too, after a verified backup of
  the player's version; it can also convert hi-res FLAC to 16-bit / 44.1 kHz on
  the way with the verified media conversion.
- Read and export the play counts, ratings and play time kept by the player's
  database in **Listening history → On the player**.
- Add **Book covers…**: covers for the player's e-books, audiobooks and podcasts
  and pictures of their authors, adapted from PodBox's `fetch_pb art`. Pictures the
  player already shows are detected its way; candidates from Audnexus, Apple, Open
  Library and podcast feeds are looked up on request, matched by ISBN or title and
  author, previewed for review and saved whole as new baseline JPEG files.
- Mark files PodBox's `fetch_pb` saved in the Lyrics window and People pictures,
  as the Notes tab already did, from its manifest (read only), and describe using
  both tools on one player in [docs/fetch_pb.md](docs/fetch_pb.md).
- Shorten the README to an overview, download and getting started with a list of
  guides; the source installation, tests, library and artwork details moved to
  `docs/run-from-source.md` and `docs/library-and-artwork.md`. Release history
  stays in this changelog.

## 1.6.0-beta.1

- Add separate local listening history, reviewed `.scrobbler.log` import, literal
  search, pagination, statistics and exclusive CSV/JSON export. Unknown log
  timezones require an explicit historical offset; source logs remain unchanged.
- Add manual, opt-in Last.fm and ListenBrainz scrobbling with separate private
  credentials, account-scoped receipts, per-track Last.fm acceptance checks and
  explicit review/confirmation. Ambiguous requests are held without automatic
  retries; accepted receipts cannot be cleared by the retry action.
- Add an explicit read-only audio integrity scan with external FFmpeg, complete
  audio decoding, cancellation, bounded errors, changed-file detection and report
  export. Keep normal scans and the existing metadata health checks unchanged.
- Extend real Tk/unit and extracted-package checks for offline history and full
  audio decoding. The stable release and Homebrew remain on 1.5.0 during testing.

## 1.5.0

Stable release of the features evaluated in 1.5.0-beta.1 and 1.5.0-beta.2.
Application behavior is unchanged from beta 2; this release updates the version
and release documentation.

- Include Rockbox preparation tools for database update/build/rebuild, native
  artwork-cache preparation and soundscan, with reviewed local output, verified
  complete-library backups and journaled installation/recovery.
- Include EQ Refit with new-file preset export and read-only guest-credit
  suggestions in Album details. Preserve the existing Tk interface and workflows.
- Keep the explicit PodBox layout-5 and iPod Video/Classic requirements for player
  preparation. Keep the conservative Rockbox database tag updater separate.
- Publish Windows x64, Linux x64 and Apple-signed/notarized macOS Apple Silicon
  and Intel downloads, with checksums and the automatic stable Homebrew update.

## 1.5.0-beta.2

Second test release. The stable release and Homebrew channel remain on 1.4.0.

- Rename the preparation tools to Rockbox in Settings and the dialog, retaining
  the explicit PodBox layout-5 compatibility requirements.
- Clarify that installation reuses the preview's prepared files without rerunning
  the native engine; input checks, verified backups and installation checks remain.
- Verify reuse of prepared database, artwork and soundscan output in the native
  tests, including rebuilds, without rerunning the engines during installation.

## 1.5.0-beta.1

First test release of the five PodBox extensions. The stable Homebrew channel
remains on 1.4.0 while this prerelease is evaluated.

- Add separate PodBox preparation tools using pinned player engines: build/update
  or rebuild the layout-5 database, prepare format-8 artwork caches and run
  soundscan with matching host codecs. Keep the existing Rockbox tag updater.
- Run native previews in a local library overlay. The C filesystem adapter denies
  all source/player mutations. Review the resulting files before installation;
  verify local backups, unchanged inputs, output formats and retained runtime data.
- Stage complete library installations, journal the directory swap, recover
  interrupted swaps and restore verified backups. Music files are never changed.
- Freeze the FAT mount offset for previews. Verify the Mac adapter against raw
  winter/summer FAT directory timestamps; Linux database/artwork writes require
  an explicit FAT mount timezone. Soundscan records unknown mtime as zero.
- Add EQ Refit with curve/error/precut review and exclusive export to a new preset,
  preserving originals, comments, unrelated settings and line endings. Add NumPy.
- Add read-only guest-credit suggestions and an Album details filter, porting
  PodBox's known-artist parser and its 56 fixed reference cases.
- Bundle native engines/codecs and corresponding adapted source; exercise them
  after extraction alongside existing GUI/CLI/signing/Homebrew verification.

## 1.4.0

- Keep the existing Tk interface and add explicit, read-only artist biographies and
  album background from TheAudioDB. Opening the view makes no request; exact
  identities, bounded local text caching and a separate source link are used.
- Sign official macOS Apple Silicon and Intel builds with Developer ID and the
  hardened runtime, notarize with Apple and staple the accepted ticket. Verify
  the extracted GUI, CLI, signatures and Gatekeeper before writing checksums.
- Require archive-bound signing/runtime evidence for both Mac downloads before
  release attachment. Preserve ordinary ad-hoc PR builds and older tag recipes.
- Preserve existing artwork rules, tag review, database recovery, CLI commands,
  optional update checks, external FFmpeg and automatic Homebrew publishing.

## 1.3.0

- Add Settings > Application updates: manual stable-release checks and optional
  automatic checks at startup, limited to once per day including failed attempts.
  Use GitHub's public API without source keys or credentials; open release pages
  in the browser instead of installing updates automatically. Existing users
  keep automatic checking off until they enable it.
- Add a read-only Album details window with on-demand track metadata, disc/track
  order, duration, format information, genres, year, composer and file details.
  Search across tracks and filter missing titles/genres, possible duplicates and
  unreadable tracks. Preserve the fast folder index and existing tag/artwork tools.
- Add Library Health diagnostics for same-disc numbered title matches and
  possible numbering gaps. Preserve existing duplicate-number warnings. Never
  infer gaps from sampled or incomplete reads, or compare separate untagged disc
  folders as one disc. Matching metadata does not establish identical audio.
- Exercise the new dialogs, failure/cancellation paths, update caching and
  temporary-library read-only behavior in regression and frozen package checks.

## 1.2.2

- Add native PyInstaller GUI/CLI downloads for Windows x64, Linux x64, and
  macOS Apple Silicon and Intel. Bundle Python, Tk, runtime libraries and
  drag-and-drop support; keep source installations and external FFmpeg support.
- Build and test extracted archives on GitHub Actions before attaching them,
  checksums and the existing source ZIP to a release. Include project and
  dependency license notices, and reuse the existing application icon.
- Verify the frozen GUI, native drag and drop, SQLite, metadata, JPEG processing,
  backups, CLI dispatch and real FFmpeg conversion against temporary data.
- Restore the system library search path for external FFmpeg and the file manager
  in frozen Linux builds. Source runs keep their existing environment behavior.

## 1.2.1

- Check duplicate-folder destinations across all source folders before moving
  anything, and refuse destinations that appear during the merge. Preserve
  identical-file deduplication and alternate artist artwork.
- Report interrupted folder merges accurately, retain completed entry moves for
  Rockbox database updates, and rescan partially changed libraries.
- Keep the previous library index and indexed root after directory read errors
  or cancellation. Publish successful scans in one SQLite transaction; report
  incomplete scans instead of showing them as complete.
- Keep scan markers unique when the system clock does not advance between
  scans, so deleted folders are still removed from the index on Windows.
- Tie indexed operations and pending artwork to the scanned music root. Refuse
  stale-root saves, serialize manual saves with other operations, and avoid
  applying late save results to a different library index.
- Handle separator-only genre tags without aborting Library Health.
- Cache the artwork candidate actually selected, including interactive retries
  and multiple images from the same provider.
- Fall back to online album artwork when embedded artwork is rejected, while
  retaining embedded-first selection and existing cache controls.
- Redact API keys and tokens from artwork-provider error messages.
- Restore four media regression tests that were outside their test class, and
  add regression coverage for the corrected folder, scan, artwork and UI paths.
- Reserve space for media results at high display scaling, including 200% on
  Linux, while keeping the dialog within the screen size.
- Add the approved AGENTS.md repository instructions for future development.

## 1.2.0

Releases the media preparation from 1.2.0-beta.1 together with:

- Find artwork in more places without a key: Cover Art Archive release groups
  (1200 px), Deezer covers and artist pictures, and Apple Music covers. Discogs
  covers and artist pictures with a personal token. The sources are adapted from
  Tagcast and share one paced client, so MusicBrainz still gets one request a
  second.
- Search without edition text such as "(2018 Remaster)" and match names without
  regard to accents. Automatic fetches only accept close artist/album matches.
- Add online year and genre suggestions to the tag editor, and a review of all
  changes (grouped before → after) before tags are saved. Unchanged tracks are
  no longer rewritten.
- Show every value of a tag in the editor and always save one value per field;
  refuse years the Rockbox database update can't read.
- Add Library Health checks for several values in one tag, unreadable years,
  combined genres, genre spellings Rockbox lists separately, and missing years,
  genres and track numbers, with an option to check every track.
- Point database-update errors caused by tags to the Health check that lists them.
- Media preparation: rewrite progressive JPEG artwork as baseline, replace small
  artwork with a larger online source (with backups), keep the scan cache valid
  after reconnecting the player, and report leftover temporary files. The
  results list uses the dark list style (its rows were white with light text),
  and one **Select rows** menu replaces the selection buttons so the dialog fits
  at 200 % scaling on Linux.
- Store a Discogs token; drop the unused Last.fm shared secret. Credentials are
  written atomically and readable by the owner only. Downloaded images are
  limited to 25 MB.
- Split the desktop code into modules (library index, Health, tag editor, picker,
  folders, theme and widgets), add `pyproject.toml` and ruff, and run the tests
  on Windows, macOS and Linux.

## 1.2.0-beta.1

- Add Settings → Prepare media for PodBox with a separate, cancellable scan
  of FLAC headers and existing `folder.jpg` / `cover.jpg` dimensions.
- Choose a specific folder (including subfolders), even outside the library,
  to prepare just those files without scanning the full music collection.
- Cache unchanged file information locally; changing the artwork size
  reevaluates cached dimensions without decoding images again.
- Convert selected mono/stereo hi-res FLAC to 16-bit / up to 44.1 kHz using
  an optional FFmpeg installation. Preserve tags and embedded covers, verify
  output format, duration and decoding, then replace each original atomically.
- Resize large artwork to the configured square JPEG size, with centre cropping
  for non-square images. Flag small artwork for replacement using online search;
  never automatically upscale it.
- Add configurable local original-media backups, enabled by default, with
  checksum verification and a recovery manifest. Users with their own backups
  can disable them in Settings; the apply confirmation shows that choice.
- Refuse stale previews, damaged conversions, linked paths, multichannel audio
  and FLAC with cuesheet/application metadata that cannot safely be preserved.
- Keep the current file unchanged after cancellation or verification failure;
  report completed files and individual errors. Add Windows FFmpeg integration tests.
- Recheck actual tags before database writes so edits with unchanged file size
  and timestamps cannot silently reuse an outdated database preview.

This beta has not yet been validated on a physical iPod. High-resolution FLAC
is a conversion candidate, not a definitive playback-failure diagnosis.

## 1.1.0

- Release the Rockbox database dialog with tag-change previews, mandatory
  verified local backups, manual backups, and recovery controls.

- Fix database previews for PodBox paths such as `/<HDD0>/Music/...`, mapping
  the internal volume to the connected iPod on Windows, macOS and Linux.
- Preserve the original database path and its volume prefix, including after
  recorded folder moves. Refuse other volumes, ambiguous aliases and paths
  that could escape the device or access a Windows alternate data stream.
- Include prominent credits to Anthony Fletcher and PodBox, the original
  artwork source references, and the full GNU GPL v2 license.

Direct database updates remain experimental until validated on the actual player.

## 1.1.0-beta.1

- Preview updates to existing Rockbox database records after editing music tags.
- Save mandatory, verified, timestamped database backups on the computer before
  updates and restores, with manual backup and recovery controls.
- Retain runtime data and track identities; update recorded folder-move paths.
- Block unsupported or inconsistent databases and stale previews; roll back
  write errors and retain recovery information after interrupted updates.
- Serialize tag saves with database operations to avoid concurrent edits.

Direct database updates are experimental pending validation on the actual iPod.

## 1.0.0

First public release of Rockbox Library Manager, including the desktop library
browser, artwork engine, Library Health, duplicate-artist resolution and album
tag editor.

The application and command line share one version number. Platform launchers
support a local `.venv` installation.
