# Library, artwork and tags

The library view lists the artists and albums in your music folder from a local
SQLite index and thumbnail cache. Artist search ignores case and accents.
The fast scan looks for audio files directly inside `Artist/Album` or one
level below it in numbered disc folders such as `CD1`, `Disc 02` or `Disk-2`.
It checks folder and file names without opening tags. A box set appears once
under its album folder, even when some tracks sit alongside the discs.
Other subfolders such as `Extras` do not qualify an album on their own.
Rescan an existing library to include previously missing albums, then run
Health again. Sync still lets you select individual disc folders.
Album details, the extra health checks and background information are described
in [album details, health checks and updates](library-details.md).

## Artwork

Artwork is found online, taken from a cover embedded in the music, or chosen
from your own images. It is saved as a square baseline JPEG that Rockbox can
show, named `folder.jpg` (or `cover.jpg`). The same artwork engine is available
from the [command line](run-from-source.md#command-line).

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

Settings, credentials, the library database and thumbnails are stored in the
existing application-data directory, so replacing the application folder does
not reset them.

## Library Health

**Analyze library** reads three tracks per album (first, middle and last) so a
scan of a slow iPod disk stays short. Tick **Check every track (slower)** to read
them all, which also finds duplicate track numbers and problems in the middle of
an album. The filters group the results:

- **Duplicates**: artist folders that differ only in accents, case or punctuation.
- **Tags**: folder names that don't match the tags, albums whose tracks disagree,
  and missing or unreadable tags.
- **Database**: different values in one tag (for example two different `GENRE` fields) and
  years such as `c. 1982`. Rockbox keeps one value per tag, and
  **Player → Rockbox database…** stops at these files until they are fixed.
- **Genres**: combined text such as `Pop;Rock`, which Rockbox lists as a genre of
  its own, and spellings it lists separately (`Hip Hop` next to `Hip-Hop`; case
  differences are already merged by Rockbox).
- **Missing info**: no year, no genre, or missing or duplicate track numbers.

The result shows how many tracks Health read out of those found in indexed
album folders. Changing the checkbox affects the next analysis. **Incomplete
scan** under **Tags** means that an album could not be fully listed, changed
during analysis or no longer contains supported tracks. Check the folder,
rescan the library and run Health again.

Use **Edit tags…** for album artist, artist, album, date and genre. For
track numbers and titles, inspect **Album details…** and use a separate
tag editor if a correction is needed.

Library Health only reads files during analysis. Folder repairs, artwork saves
and tag edits are explicit actions that can modify the selected music library.

## Editing album tags

The tag editor shows every value a track has. Tick the fields to change; a
saved field gets exactly one value on every track. **Find year and genre**
searches the online sources and lists their years and genres; click one to put
it in the form. MusicBrainz and Discogs give the first-release year, Deezer and
Apple Music the date of their edition (for a remaster, the remaster's date).
Years must be `YYYY`, `YYYY-MM` or `YYYY-MM-DD`.

**Review and save…** lists the changes before anything is written, with identical
changes grouped (for example `Genre: “Pop;Rock” → “Pop” · 12 tracks`). Tracks that
already have the new values are not rewritten. Clearing a tag requires an
explicit choice and confirmation.
If another editor changed a value you were about to replace, that track is
skipped. Other tracks can still be saved. Check the Activity log and reopen
the album for a fresh review. Fields without a change in the review are left alone.

## Duplicate artists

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
