# Album details, health checks and updates

## Read-only album details

Select an album in Library and choose **Album details…** in its side panel.
The existing artwork, tag editor and double-click artwork search remain available.
Tracks are read only when opening this window or choosing **Reload details**;
the fast directory index does not parse tags or maintain a new track database.

The track list shows disc and track numbers, title (or filename when missing),
artist, duration, the decoder's format and available bit-depth/sample-rate/channel
information, genre and date. Selecting a row shows its relative filename,
composer and related diagnostic messages. Missing duration is shown as unknown;
the total covers only readable, known durations when the album is incomplete.

Search ignores case and accents and includes available track metadata, format
and filenames. Filters show missing titles, missing genres, possible metadata
duplicates or unreadable tracks. No tag, folder, artwork or Rockbox database is
written. Concurrent indexed operations use the existing operation lock; retry
with Reload details if another operation is busy. Closing cancels pending reads.

## Additional Library Health diagnostics

- **Possible duplicate track:** the same positive track number and normalized
  title occur on the same disc. Comparison ignores case, whitespace and straight/
  curly quotation marks; version text and other punctuation remain significant.
  Missing/ambiguous numbers and titles are not matched. Existing duplicate-number
  warnings remain separate. This does not compare audio, quality or file contents
  and never deletes files.
- **Possibly incomplete album:** numbered positions below the highest known
  track are absent. An intentional selection or partial album can produce this
  diagnostic; it is not proof that files were lost. Ambiguous or missing numbering
  prevents this inference. Differing album names can also split a sequence and
  suppress gap warnings. Health needs a complete, readable listing and skips
  gap checks after directory or metadata read failures.

Enable **Check every track (slower)** for gap checks across larger albums. Albums
small enough to fit entirely in the default sample can also be checked completely.
Explicit disc numbers keep discs separate; without them physical CD folders are
separate scopes. The album-details window uses the same diagnostic rules.
Existing artist identity, genre and direct-database compatibility checks remain.

## Application updates

**Settings → Application updates → Check now** checks the latest stable release
on the project's public GitHub repository. Optional automatic checks run at
startup, at most once per 24 hours; attempts including failures are cached across
restarts in `updates.json` beside the existing GUI settings. Automatic checking
is off by default and is remembered when selected.

Checks run in the background with timeouts, bounded responses and validated
version tags. No music metadata, source-provider keys, credentials, cookies or
account session is sent; only the public release request is made. Errors leave
library tools available and preserve the last successfully checked version.
The release link is constructed for this repository, not accepted from an API
response. When a newer stable version is available, **Update available ↗** in
the sidebar and **View release ↗** in Settings open its release page.
**Release notes…** shows the release's notes as plain text (bounded; nothing is
rendered or turned into a link) with the publication date and when the check ran.

A packaged copy is offered a release only once that release's download for this
system is attached with a SHA-256 digest, so a release that is still being
published is never announced. Installing is always a separate, confirmed step:

| How this copy was installed | Update button | What happens |
|---|---|---|
| Signed Mac app (not Homebrew) | **Download and install…** | Downloads the macOS archive from this repository's fixed release URL (GitHub download hosts only), checks size and SHA-256, extracts it with `ditto`, requires a valid signature from the *same* Developer ID team as the running copy, Gatekeeper approval and the expected version. After you confirm, the app quits; a small helper swaps the bundles (restoring the old one if the swap fails) and reopens it. |
| Homebrew on macOS (the cask's own copy) | **Update with Homebrew…** | After you confirm, the app quits; a helper then runs `brew upgrade --cask rockbox-library-manager` (Homebrew downloads and verifies the update; output goes to `updates/homebrew-update.log`) and reopens the app. |
| Windows / Linux standalone folder | **Download update…** | Saves the verified archive to your Downloads folder and opens it. Extract it and replace the application folder yourself. |
| Source checkout | — | Update with Git or pip; use **View release ↗** for the notes. |

A Mac copy this user cannot replace (not writable, or run from macOS App
Translocation) gets a verified download instead. The helper records whether
the swap or Homebrew upgrade succeeded; the next start reports it, and a failed
swap leaves the previous copy in place. Ad-hoc signed Mac builds (pull-request
artifacts) are never replaced automatically. The app never installs while a library, database or media
operation is running, never runs downloaded code before its checks pass, and
keeps existing settings and backups in their established locations. A failed or
cancelled download leaves nothing behind; details go to the application log.

## Artist and album background

Select an artist or album in the library and choose **Background information…**.
Opening the window makes no online request. Choose **Fetch background** to send
only the displayed artist/album names to TheAudioDB; music files, local paths,
API credentials and library contents are not uploaded. **View source** opens the
validated TheAudioDB page in your browser.

Descriptions are English, read-only plain text. Exact artist/title matching
retains accents, punctuation and edition text; ambiguous results are not picked
silently. An edition title without an exact provider match can have no result.
The separate `background.sqlite3` cache is local to the existing application-data
directory, with owner-only permissions on creation on POSIX. Successful text is
cached for 30 days, misses for one day; cached payloads are bounded to 5,000
entries and 20 MiB. A failed request has a one-minute retry delay. Background
lookup never runs as part of scanning, opening album details or editing tags.
It does not write music files, artwork, folders or the player database.
