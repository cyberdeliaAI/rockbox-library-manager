# Rockbox Library Manager

**A desktop companion tool for [Rockbox](https://www.rockbox.org/) and [PodBox](https://github.com/anthonyfletcher/podbox).**
Browse your music library, manage artist and album artwork, check library health,
and edit album tags to prepare your library for use with Rockbox or PodBox.

## Screenshots

Screenshots from version 1.1.0-beta.1 on Windows.

**Browse your music library** — explore artists and albums with their artwork.

![Artist library with artwork, search and library health tools](docs/screenshots/artist-library.png)

**Find artwork** — search online and choose an image for an artist or album.

![Artwork search showing image choices for a-ha](docs/screenshots/find-artwork.png)

## Features

- Browse artists and albums with a local SQLite index and thumbnail cache.
- Find artwork online, extract embedded covers, or choose your own images.
  Cover Art Archive, Deezer, Apple Music and TheAudioDB work without a key;
  Last.fm, fanart.tv and Discogs add more with a key.
- Write Rockbox-compatible baseline JPEG artwork as `folder.jpg`.
- Search artist names without worrying about case or accents.
- Check for duplicate artists, folder/tag mismatches, inconsistent album tags,
  and missing or unreadable tags.
- Resolve duplicate artists by merging their library entries, consolidating
  their folders, or keeping them separate.
- Check for tags that block the Rockbox database update (several values in one
  tag, unreadable years), combined genre text such as `Pop;Rock`, genre spellings
  Rockbox lists separately (`Hip Hop` / `Hip-Hop`), and missing years, genres and
  track numbers.
- Edit selected album tags with online suggestions for the year and genre, and
  review every change before it is saved. Clearing a tag requires an explicit
  choice and confirmation.
- Scan FLAC headers and artwork dimensions with a local cache, then convert
  selected hi-res FLAC to 16-bit / up to 44.1 kHz, resize large artwork, or
  rewrite progressive JPEG artwork (which Rockbox can't show) as baseline JPEG.
- Replace artwork smaller than the configured size with a larger online source,
  or open the artwork search to choose one; small images are never upscaled.
- Use the same artwork engine from the command line.
- Open **Album details…** on a selected album for a read-only track list with
  duration, format, genres, dates and composer information. Search tracks or
  filter missing titles/genres, possible duplicates and unreadable tracks.
- Find possible gaps and same-disc numbered title matches in Library Health.
  Gaps require a complete album read; use **Check every track** for larger albums.
- Open **Background information…** for an artist biography or album background
  from TheAudioDB. Fetching is explicit, uses exact identities and caches English
  text locally; it never changes music, artwork or tags.
- Check for newer stable versions through **Settings → Application updates**.
  Automatic startup checks are optional and off by default; **Check now** works
  independently. **Update available ↗** in the sidebar opens the release page.
  **Release notes…** shows what changed. Signed Mac apps install a verified
  update and restart, Homebrew copies use `brew upgrade`, and Windows/Linux get
  a SHA-256-verified download; installing is always a separate, confirmed step.
- Open **Player** in the sidebar to see the connected player (firmware, storage,
  database files, last backup) and open PodBox preparation, Rockbox database
  updates, media preparation, EQ presets, listening history and audio integrity.
  Choose **PodBox preparation… → Inspect player** to see the firmware target,
  library layout, presence of database and artwork-cache files, and sound-index record count.
- Use **Player → Add to player…** (or drop files on the Player page) to add
  albums, PodBox games (`.pbg`) and e-books after a review: FAT-safe names,
  no overwrites, free-space check and verified copies. **Games** shows every
  cart with its logo, backs up saves and fetches verified games from
  cyberdeliaAI/podbox-games; **E-books** flags DRM-locked books. See
  [player content](docs/player-content.md).
- Use **Player → Sync…** to keep selected artists, albums and playlists from a
  library on this computer on the player: review additions, updates and
  (optional) removals first; files the app did not copy are never touched.
  **Add to player** also takes `.m3u`/`.m3u8` playlists, and the **Playlists**
  tab checks `/Playlists` for missing tracks.
- Use **Player → People pictures…** to find featured artists, shared album
  artists and authors without a picture and fetch them into `/Artwork/People`.
- Open **Lyrics…** on an album, an artist or the whole player to see which
  tracks have timed lyrics PodBox shows (checked the way the player looks for
  them), turn timed lyrics kept in tags into `.lrc` files, and look up missing
  ones on LRCLIB for review. New files never replace existing ones.
- Write liner notes and biographies for PodBox's notes pages: **Liner notes…**
  edits an album's `notes.md` (it goes to the player with the album), and the
  **Notes** tab on the Player page lists, writes, edits and removes pages in
  `/Notes`, with a section per track from the tags and checks for PodBox's limits.
  **From Wikipedia…** fills pages for albums and artists without one from the
  opening of their Wikipedia article (found through MusicBrainz), with the
  licence's source line, after a review. LRCLIB word timing is kept in `.lrc`
  files. See [lyrics and liner notes](docs/lyrics-and-notes.md).
- Use **Player → Book covers…** (or **Find covers…** on the E-books tab) to find
  missing covers for e-books, audiobooks and podcasts and pictures of their
  authors, as PodBox's `fetch_pb art` does: checked the way the player looks,
  looked up only on request, reviewed with a preview and saved as new files in
  `/Artwork/Covers` and `/Artwork/People`.
- Use **Player → Known artists…** to keep names such as *Earth, Wind & Fire*
  whole in PodBox's guest credits (`known_artists.txt`), with suggestions from
  the player's tags.
- **Sync** merges playlists edited on both the player and this computer (after a
  backup of the player's version) and can convert hi-res FLAC to 16-bit / 44.1 kHz
  on the way. **Listening history → On the player** reads and exports the play
  counts and ratings the player keeps.
- Use **Player → PodBox preparation…** to build/update or rebuild an
  initialized PodBox database, prepare its native artwork cache or run soundscan.
  Preview locally, review the actual output, then install with a verified complete
  library backup. The existing Rockbox database tag updater remains separate.
- Use **Player → EQ Refit…** to compare response curves and export a new preset
  with fewer active bands. Originals and precut remain unchanged.
- Filter **Album details… → Guest credits** for read-only suggestions inferred
  from title/artist text. Unknown band names can be split incorrectly; review them.

See [Rockbox preparation tools](docs/podbox-tools.md) for supported firmware,
codecs, FAT timestamps, source builds, backups and recovery. These new player
writers target initialized PodBox layout 5 on iPod Video/Classic; general
Rockbox artwork, health and tagging workflows retain their existing support.

## Working with PodBox's fetch_pb

PodBox has its own command-line tool, [`fetch_pb`](https://github.com/anthonyfletcher/podbox/blob/master/tools/fetch/README.md)
([announcement](https://github.com/anthonyfletcher/podbox/discussions/79),
[download](https://github.com/anthonyfletcher/podbox/releases/tag/Tools)), with three
commands: `art` (pictures of artists and authors, covers for albums, audiobooks,
podcasts and e-books), `lyrics` (timed lyrics from LRCLIB) and `notes` (liner notes
and biographies from Wikipedia and MusicBrainz). You can use it next to this
application on the same player:

- **Neither overwrites the other.** `fetch_pb` rewrites or removes (`--undo`) only
  files in its own manifest that nobody changed. This application never replaces
  a lyrics file, a notes page or a person's picture. Files this application wrote
  count as yours for `fetch_pb`, so it leaves them alone.
- **You can see what `fetch_pb` wrote.** The **Lyrics** window, **People pictures**
  and the **Notes** tab mark its files `fetch_pb`, or `fetch_pb (edited)` once
  they have been changed (`fetch_pb` then treats them as yours). The application
  reads `fetch_pb`'s manifest (`/.rockbox/fetch/fetch-manifest.json` on a player,
  `fetch-manifest.json` at the top of a music folder) and never writes it.
- **They look for lyrics and pages the same way**: the same file names, folders
  and name matching as the player, and the same Wikipedia source line.
- **Which to use.** `fetch_pb` runs over a whole library without asking: its notes
  add personnel credits, background sections and pages for producers and band
  members. This application shows every change for review first, works on the
  albums you choose, and copies lyrics and `notes.md` with **Add to player** and
  **Sync**.

## Install and run

The **1.6.0 beta** additionally offers **Player → Listening history…** (reviewed log import, local statistics, CSV/JSON export and optional
manual Last.fm/ListenBrainz scrobbling) and **Player → Audio integrity…**
(read-only full audio decoding with external FFmpeg). Opening these tools never
submits listening data. See [listening history and integrity](docs/listening-and-integrity.md)
for timezone review, account setup, uncertain submissions and scan limitations.
These beta features are available from the beta release downloads; Homebrew
continues to install the latest stable version.

### Standalone downloads (no Python installation)

Download the package for your system from
[Releases](https://github.com/cyberdeliaAI/rockbox-library-manager/releases):

| System | Package ending | Start |
|---|---|---|
| Windows, 64-bit | `windows-x64.zip` | Extract the whole folder and open `Rockbox Library Manager.exe`. |
| macOS, Apple Silicon | `macos-arm64.zip` | Extract and move `Rockbox Library Manager.app` to Applications. |
| macOS, Intel | `macos-x64.zip` | Extract and move `Rockbox Library Manager.app` to Applications. |
| Linux, x86-64 | `linux-x64.tar.gz` | Extract and run `./"Rockbox Library Manager"` inside the extracted folder. |

Keep the Windows/Linux executable and its `_internal` folder together.
Python, Tk, required libraries and drag-and-drop support are bundled.
The PodBox native engines, nine matching host codecs and their corresponding
adapted source are also bundled. Soundscan does not require FFmpeg.
Existing settings and credentials keep their current locations.
FFmpeg remains optional and separate: install it and select its executable in
Settings for audio conversion. Scanning and artwork preparation work without it.
See the [native build guide](docs/native-builds.md) for CLI usage, checksums,
platform coverage and signing status.

### Homebrew on macOS

Install the same standalone app through the
[Cyberdelia Homebrew tap](https://github.com/cyberdeliaAI/homebrew-apps):

```sh
brew install --cask cyberdeliaAI/apps/rockbox-library-manager
```

Homebrew selects the Apple Silicon or Intel download, verifies its checksum and
installs **Rockbox Library Manager.app** in Applications. The included
`rockbox-library-manager` CLI is also available in your terminal. Python is
bundled; FFmpeg remains optional and separate for audio conversion.

If you installed the app manually, quit it and move the existing
`/Applications/Rockbox Library Manager.app` aside before installing with
Homebrew. Your separate settings and library index stay in place. The first
launch follows the same macOS security checks as the direct download; see the
[native build guide](docs/native-builds.md).

For updates, quit the app, then run:

```sh
brew update
brew upgrade --cask cyberdeliaAI/apps/rockbox-library-manager
```

After successful stable release builds, a workflow verifies both macOS downloads,
tests their Homebrew installation and updates the tap's version and checksums automatically.
See the [tap guide](https://github.com/cyberdeliaAI/homebrew-apps#readme) for removal
and maintenance.

### Run from source

Download `rockbox-library-manager-vVERSION.zip` from Releases and extract it,
or clone this repository. Open a terminal in the extracted folder.
Python 3.10 or later, including Tk, is required.

### Windows

Install Python 3.13 with Tcl/Tk support, then run:

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe rockbox_library_manager.py
```

After installation, double-click `start_rockbox_library_manager.bat` to launch.

### macOS and Linux

Use a Python installation with Tk support. You can check it with
`python3 -m tkinter`; this should open a small test window. Some package managers
provide Tk as a separate package that must match your Python version.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python rockbox_library_manager.py
```

After installation, macOS users can double-click
`start_rockbox_library_manager.command`; Linux users can run
`./start_rockbox_library_manager.sh`. Both launchers use `.venv` when present.
If executable permissions were lost during extraction, run:

```sh
chmod +x start_rockbox_library_manager.command start_rockbox_library_manager.sh
```

The macOS/Linux launchers also accept `PYTHON_BIN` to select another interpreter.

### Optional drag and drop

Install `tkinterdnd2` with the same virtual environment's Python:

```sh
.venv/bin/python -m pip install tkinterdnd2
```

On Windows, use `.venv\Scripts\python.exe` instead.

## First use

1. Start the application and choose your music folder.
2. Scan the library to build the local index.
3. Browse artists and albums, then fetch missing artwork or select it manually.
4. Run Library Health when you want to inspect tags and artist identities.

Provider API keys can be configured in the application. Settings, credentials,
the library database and thumbnails are stored in the existing application-data
directory, so replacing the application folder does not reset them.

### Online sources and keys

| Source | Used for | Key |
|---|---|---|
| MusicBrainz + Cover Art Archive | Covers, first-release year, genres | None |
| Deezer | Covers (1000 px), artist pictures, year and genres | None |
| Apple Music (iTunes Search) | Covers (1200 px), year and genre | None |
| TheAudioDB | Covers, artist pictures, year and genres | None (public key) |
| Last.fm | Covers, artist pictures, listener tags as genres | API key: [last.fm/api/account/create](https://www.last.fm/api/account/create) |
| fanart.tv | Artist pictures | Personal API key: [fanart.tv/get-an-api-key](https://fanart.tv/get-an-api-key/) |
| Discogs | Covers, artist pictures, original year and styles | Personal token: Discogs → Settings → Developers |

Enter keys in **Settings → Online sources**. They are stored in
`artist_art_credentials.json` in the application-data directory (on macOS and
Linux readable by your account only). The Last.fm shared secret is not needed; an older saved
secret is removed the next time settings are saved.

Searches leave out edition text such as `(2018 Remaster)` or `- Deluxe Edition`
and ignore case, accents and a leading "The". Automatic fetches only use a cover
from Cover Art Archive, Deezer, Apple Music or Discogs when artist and album
match closely (85%); **Search online** also shows nearer misses so you can
choose. Requests are spaced per source (MusicBrainz once
a second, Apple Music every 3 seconds) across the whole application.

### Library Health

**Analyze library** reads three tracks per album (first, middle and last) so a
scan of a slow iPod disk stays short. Tick **Check every track (slower)** to read
them all, which also finds duplicate track numbers and problems in the middle of
an album. The filters group the results:

- **Duplicates**: artist folders that differ only in accents, case or punctuation.
- **Tags**: folder names that don't match the tags, albums whose tracks disagree,
  and missing or unreadable tags.
- **Database**: several values in one tag (for example two `GENRE` fields) and
  years such as `c. 1982`. Rockbox keeps one value per tag, and
  **Player → Rockbox database…** stops at these files until they are fixed.
- **Genres**: combined text such as `Pop;Rock`, which Rockbox lists as a genre of
  its own, and spellings it lists separately (`Hip Hop` next to `Hip-Hop`; case
  differences are already merged by Rockbox).
- **Missing info**: no year, no genre, or missing or duplicate track numbers.

Select an album issue and choose **Edit tags…** to fix it.

### Editing album tags

The tag editor shows every value a track has. Tick the fields to change; a
saved field gets exactly one value on every track. **Find year and genre**
searches the online sources and lists their years and genres; click one to put
it in the form. MusicBrainz and Discogs give the first-release year, Deezer and
Apple Music the date of their edition (for a remaster, the remaster's date).
Years must be `YYYY`, `YYYY-MM` or `YYYY-MM-DD`.

**Review and save…** lists the changes before anything is written, with identical
changes grouped (for example `Genre: “Pop;Rock” → “Pop” · 12 tracks`). Tracks that
already have the new values are not rewritten.

### Duplicate artists

Library Health offers three choices for names such as `Ali Farka Toure` and
`Ali Farka Touré`:

- **Merge in library** keeps both folders and shows one artist. Health remembers
  the decision.
- **Fix folders on disk** moves albums into the selected artist folder after
  confirmation. A conflict check prevents overwriting existing albums or files.
  Different artist images are retained under alternate filenames.
- **Keep separate** treats the names as different artists and remembers that
  choice.

Changing `ALBUMARTIST` during a folder merge is optional and off by default.
When a virtually merged artist has artwork in only one folder, Fetch Missing
first tries copying that artwork to its sibling folder.

Library Health only reads files during analysis. Folder repairs, artwork saves
and tag edits are explicit actions that can modify the selected music library.

## Command line

With your virtual environment activated:

```sh
python rockbox_library_manager.py --version
python -m rockbox_manager --help
python rockbox_library_manager.py artwork --help
python rockbox_library_manager.py artwork both "/path/to/Music"
```

Installing the folder as a package (`python -m pip install -e .`) also provides a
`rockbox-library-manager` command with the same options.

On Windows, a music path might be `"E:\Music"`; on macOS, it might be
`"/Volumes/iPod/Music"`. The short form `both "/path/to/Music"` is also supported.

## Tests

The tests use temporary music folders, settings and databases, and exercise the
real Tk dialogs. Online sources are tested with recorded answers, so no network
is needed. The silent FLAC fixture is test data. No personal music library is
needed.

With your virtual environment activated and a working Tk display:

```sh
python -m unittest discover -s tests -v
```

On headless Linux with Xvfb installed:

```sh
xvfb-run -a -s "-screen 0 1920x1200x24" python -m unittest discover -s tests -v
```

Checks cover dialog controls, scaling, font roles, remembered identity choices,
merge confirmation, preservation of files and artwork, album-name conflicts,
online-source parsing and matching, the tag editor's review and single-value
writes, and every Library Health check.
Media tests also exercise cached scans, actual FFmpeg conversion, metadata and
cover preservation, backup choices, cancellation, stale previews and damaged
input. Install FFmpeg on PATH to run the audio integration tests; those tests
are skipped when it is absent. Windows CI installs FFmpeg and runs them.

Lint with [ruff](https://docs.astral.sh/ruff/) (`pip install ruff`):

```sh
ruff check rockbox_manager tests
```

The GitHub workflow runs the tests on Windows, macOS and Linux with Python 3.10
and 3.13; FFmpeg is installed on Windows and Linux for the conversion tests.

## Project layout

- `rockbox_library_manager.py`: application entry point.
- `rockbox_manager/launcher.py`: GUI and command-line dispatch.
- `rockbox_manager/gui.py`: main window, library browser, settings and activity log.
- `rockbox_manager/library.py`: SQLite library index and the fast folder scanner.
- `rockbox_manager/health.py`: Library Health checks.
- `rockbox_manager/tags.py`: reading, planning and writing tags (no UI).
- `rockbox_manager/tag_editor.py`: album tag editor with online suggestions and review.
- `rockbox_manager/picker.py`: online artwork picker.
- `rockbox_manager/folders.py`: consolidating duplicate artist folders on disk.
- `rockbox_manager/artwork_engine.py`: artwork lookup, scoring and image processing.
- `rockbox_manager/sources.py`: online metadata sources (adapted from Tagcast).
- `rockbox_manager/media_tools.py`: cached inspection and verified media replacement.
- `rockbox_manager/media_dialog.py`: media selection, conversion and resizing UI.
- `rockbox_manager/rockbox_database.py`: Rockbox database (TCH v16) updates and backups.
- `rockbox_manager/database_dialog.py`: database preview, backup and restore UI.
- `rockbox_manager/common.py`, `ui_theme.py`, `widgets.py`: shared helpers, theme and widgets.
- `tests/`: unit and dialog tests.

## Versions

**Version 1.0.0** is the first public release.

**Version 1.1.0** includes a fix for PodBox's `/<HDD0>/Music/...` database
paths, including on Windows. It provides **Player → Rockbox database…** for previewing tag
updates to an existing iPod index, making verified local backups and restoring
them. This is experimental until tested on the player; see the
[database update and recovery guide](docs/rockbox-database.md).

**Version 1.2.0** adds **Settings → Prepare media for PodBox → Scan and
prepare…**: convert hi-res FLAC, resize oversized or progressive artwork, and
replace undersized artwork with a larger online source, with original-media
backups enabled by default (FLAC conversion requires FFmpeg). Artwork search now
also uses Deezer, Apple Music and Cover Art Archive release groups without a key,
and Discogs with a token. The tag editor suggests years and genres and shows a
review before saving, and Library Health finds the tag problems that stop the
Rockbox database update or split Rockbox's genre list. See the
[media preparation guide](docs/media-preparation.md) and [CHANGELOG](CHANGELOG.md).

**Version 1.2.1** fixes duplicate-folder conflicts, interrupted-merge reporting,
incomplete scans, artwork saves after a music-folder change, separator-only
genre checks, selected-artwork caching, and online fallback after rejected
embedded covers. Provider errors redact credentials, and additional regression
tests cover these paths. See [CHANGELOG](CHANGELOG.md).

**Version 1.2.2** adds standalone PyInstaller downloads for Windows, Linux and
macOS (Apple Silicon and Intel), including drag and drop and the existing CLI.
GitHub Actions builds and checks the extracted packages before attaching them
to a release. See the [native build guide](docs/native-builds.md).

**Version 1.3.0** adds on-demand album details, track search/filtering within an
album, possible duplicate-track and incomplete-album health checks, and optional
GitHub update notifications. Existing scanning, tag editing and artwork behavior
are retained. See [album details, health and updates](docs/library-details.md).

**Version 1.4.0** retains the Tk interface and adds explicit artist/album
background information. Official macOS downloads use Developer ID signing and
Apple notarization, verified after extraction. See the
[signing guide](docs/code-signing.md) and [CHANGELOG](CHANGELOG.md).

**Version 1.5.0-beta.1** is a test release adding reviewed PodBox database/artwork/sound preparation,
new-file EQ refitting and read-only guest-credit suggestions. See the
[preparation guide](docs/podbox-tools.md) for format and platform requirements.

**Version 1.5.0-beta.2** renames the preparation UI to Rockbox tools and clarifies
that installation reuses the prepared output. Input checks, complete backups and
installation verification remain in place; supported player formats are unchanged.

**Version 1.5.0** is the stable release of these five extensions, including the
Rockbox tools naming and preview/install explanation from beta 2. Application
behavior is unchanged from beta 2. Native downloads and the Homebrew cask use
the stable version; the existing Tk interface and other workflows are preserved.

**Version 1.6.0-beta.1** adds local listening history/statistics, opt-in scrobbling
and a separate audio-integrity scan. See the [workflow guide](docs/listening-and-integrity.md).

## Credits and origins

Full credit for **PodBox and the original Rockbox Music Artwork Fetcher** goes to
[Anthony Fletcher (@anthonyfletcher)](https://github.com/anthonyfletcher).
This application grew out of his
[artwork tool](https://github.com/anthonyfletcher/podbox/tree/master/tools/art_fetch),
and its artwork engine is adapted from his
[`art_fetch.py`](https://github.com/anthonyfletcher/podbox/blob/master/tools/art_fetch/art_fetch.py).
His work is the foundation of this project.

## License

This project is distributed under the **GNU General Public License, version 2
(GPL-2.0)**, following the license of the original PodBox source.
The full license is included in [LICENSE](LICENSE). See also
[PodBox's license declaration](https://github.com/anthonyfletcher/podbox#licence).
