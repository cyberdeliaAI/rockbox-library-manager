# Player content: albums, games and e-books

The **Player** page shows the connected PodBox player and, under **Games** and
**E-books**, what PodBox will find on it. **Add to player…** (or dropping files
and folders on the Player page) adds albums, games and e-books after a review.

Lyrics and the **Notes** tab (liner notes and biographies) are described in
[lyrics and liner notes](lyrics-and-notes.md).

## How PodBox finds content

PodBox scans the whole disk after each USB session (when the player is ejected),
up to 12 folders deep. It skips names that start with a dot and a letter, `._*`
files, `__MACOSX`, recycle bins and the top-level `/Artwork` folder. Built-in
games live in `/.rockbox/games`. If a new game or e-book does not appear, run
**Settings → Library → Maintenance → Rebuild File Index** on the player.

The application lists content with the same rules and reads only file headers
and metadata. It never writes PodBox's own files: `games.dat`, `books.dat`,
reading positions, bookmarks and game saves stay as the player keeps them.

## Adding

| Content | Placed at | Checked before copying |
|---|---|---|
| Album (a folder with audio) | `/Music/<Album artist>/<Album>/` | Album artist and album tags (folder names are used when missing, with a note), spoken-word and podcast genres, 4 GiB FAT32 file limit |
| Game (`.pbg`) | `/Games/<Name>.pbg` | Container chunks and CRCs, `PBG1` header, format 1–3 and API 1, name/author/version from `META` |
| E-book (`.epub .fb2 .mobi .azw3 .azw .prc .pdb`) | `/Books/<Author>/<Title>.<ext>` | Locked (DRM) MOBI/AZW3, unsupported compression, zip64 and other EPUB archive limits, probable EPUB DRM, missing title or author |

Disc folders (`CD1`, `Disc 2`) keep their own subfolder under the album, as
PodBox expects. Album companions (`folder.jpg`, other images, `.lrc`/`.lrc8`/`.snc` lyrics,
`.cue`, `.md` notes) travel with their album. Audiobooks and podcasts stay under
`/Music` so the [Rockbox database updater](rockbox-database.md) keeps supporting
them; PodBox files them by genre (every track's genre must say *audiobook*,
*spoken word*, *podcast* and so on).

Names are made FAT-safe (`: < > * ? / | " \` and control characters become `_`,
no trailing dots or spaces, no leading dot) and the player path must stay under
259 bytes. Destinations are compared case-insensitively, like FAT.

* A **different file** at the destination blocks that item: nothing is
  overwritten.
* Two items that would write **different** files to the same player path are
  blocked; byte-identical duplicates within one review are copied once.
* An **identical file** is reported as *Already on the player*.
* A **game with the same save id** as one on the player is an update of that
  file. The previous cart is copied to a local backup first; saved games and
  scores stay, because PodBox files them by save id. A built-in game's id cannot
  be reused.

The summary line shows what will be copied, the total size and whether it fits
in the free space (with a 64 MiB margin). **Copy to player** stays disabled
otherwise.

Copying holds the application's operation lock. Each file is written under a
hidden `.rlm-….part` name (which PodBox skips), flushed, verified by re-reading,
renamed into place and verified again. Sources that changed after the review
stop the copy. **Stop after this file** keeps the completed files and removes
empty folders created for the rest. A journal in `.rockbox` lists hidden partial
files; after an interruption, **Clean up interrupted copy** removes them (complete
files stay). Eject the player afterwards; optionally run
[PodBox preparation](podbox-tools.md) to build the database on the computer.

## Games

The **Games** tab lists every cart with its logo, author, version, location and
status. It warns when carts share a save id (they share saves and scores), when a
cart needs a newer PodBox, and when there are more than 64 carts (the Arcade menu
shows at most 64).

* **Get games…** reads the latest release of
  [cyberdeliaAI/podbox-games](https://github.com/cyberdeliaAI/podbox-games) (MIT)
  without credentials. Selected `.pbg` files are downloaded only from that
  release's fixed URL through GitHub's download hosts, must match the SHA-256
  digest GitHub publishes and must parse as valid carts. They then open in **Add to
  player** for review; nothing is copied automatically.
* **Back up saves…** copies `saves/<id>.sav`, `scores/<id>.sco`,
  `options/<id>.opt` and `data/<id>/` for the selected games (or all games) from
  `/.rockbox/games` into a local folder with a manifest. One-time resume snapshots
  (`.sus`) are not copied: they only work with the same firmware build.
* **Remove…** first copies each selected cart to a verified local backup, then
  deletes it from the player. Built-in games cannot be removed. Saves stay on
  the player.

## E-books

The **E-books** tab lists title, author(s), series, format, whether PodBox can
open the book and its location. **Remove…** works like removing games. Reading
positions are keyed by path on the player: moving or renaming a book there
resets its place.

Local backups of replaced and removed files are kept in the application's data
folder under `player-content-backups`; downloaded games under `game-downloads`.
Backups are never deleted automatically.

## Playlists

PodBox keeps saved playlists in `/Playlists`. Its reader treats `#` lines as
comments, keeps absolute paths, maps a Windows drive letter to the player and
resolves relative paths from the playlist's folder; `.m3u8` (or a UTF-8 BOM)
means UTF-8.

**Add to player** accepts `.m3u` and `.m3u8` files from this computer. Relative
paths, absolute paths, `file://` URLs and legacy Windows (cp1252) `.m3u` files are
read; streams and missing files are listed and left out. Only the listed tracks
are copied, into their album folders, and the playlist is written as
`/Playlists/<Name>.m3u8` with absolute `/Music/…` paths and `#EXTINF` lines.

The **Playlists** tab lists `/Playlists` with the number of tracks, any entries
that do not exist on the player (checked the way PodBox resolves them) and
whether Sync keeps the playlist up to date. **Remove…** moves a playlist to a
verified local backup; its tracks stay.

## Sync with player

**Player → Sync…** keeps a selection from a music library on this computer on
the player:

1. Choose the library folder (it must not be on the player) and tick artists,
   albums and playlists, or **Sync all music in the library**. The selection and
   library are remembered on the player.
2. **Review changes** lists what will be added, updated and removed, what is
   kept and why, the total size and whether it fits. **Sync now** stays disabled
   until a review fits.
3. Sync copies through hidden verified files, removes first (so freed space
   counts), then copies tracks, then playlists.

Rules that keep your player safe:

* A manifest in `/.rockbox/rockbox-library-manager-sync.json` records each file
  Sync copied, with its source and the player file's size and time afterwards.
  Files that Sync did not copy are never changed or removed; when such a file is
  in the way, it is kept and reported.
* A copied file is **updated** only when its source changed and the player copy
  is unchanged. If both changed, the player copy is kept, except for playlists:
* A playlist edited on the player is **merged** when it also changed on this
  computer: the new list, without the entries removed on the player and with the
  entries added there (placed after their neighbours), with this computer's order
  otherwise. The player's version is first copied to a verified local backup.
  Entries added on the player stay in later syncs too, because each merge starts
  from this computer's list at the previous sync. When the player already has a
  changed list, the review shows **Record**: nothing is written except that list
  in the manifest, so later merges start from it.
* **Removing** is off by default. When on, it removes only unchanged copies whose
  source still exists on this computer (deselected). A copy whose source was
  deleted on this computer stays on the player. If more than half of the copied
  files are missing from the library, it is treated as unavailable and nothing
  is removed.
* Names are compared the way FAT does (ignoring case) and in one Unicode form,
  so `Sigur Rós` written by macOS (decomposed) and by tags (precomposed) is the
  same name; a file already at a destination is checked again right before a
  copy is renamed into place.
* "Unchanged on the player" means the recorded size and time; when only the
  time differs (FAT stores local time, which Windows shifts at daylight-saving
  changes) the recorded SHA-256 decides, and the new time is recorded.
* Before each copy is renamed into place, its SHA-256 is appended to a sync log
  on the player, and the result after renaming; an interrupted sync adopts a
  copy only when its bytes match. **Stop after this file** keeps completed work.
* Removals are checked again at sync time: a copy whose source disappeared after
  the review is kept. Playlists are written last and list only tracks that are
  this library's copies on the player. Album folders are cached by their file names, sizes and times,
  so later reviews do not read every tag again.

Sync places albums like **Add to player** (`/Music/<Album artist>/<Album>`, disc
folders kept) and writes generated playlists to `/Playlists`.

**Convert hi-res FLAC to 16-bit / 44.1 kHz** converts FLAC with more than 16 bits
or 44.1 kHz on the way, using FFmpeg (set in Settings) and the same verified
conversion as **Prepare media…**: tags and pictures are kept, and the duration,
format and a full decode are checked. The conversion happens in a local
temporary folder; the library's files are never changed. Files with more than two
channels, an embedded cuesheet or application data are copied as they are. The
review counts the converted size generously (dither noise hardly compresses), so
"fits" stays true. A file whose conversion fails is not copied and is reported;
the rest of the sync goes on. The
review shows each conversion; turning the option off later copies the originals
again. Play counts kept by the player can be read and exported in **Listening
history → On the player**.

## People pictures

PodBox shows a picture for featured (guest) artists, for each artist of a shared
album artist (`Madonna; Charli XCX`) and for authors, from
`/Artwork/People/<Name>.jpg`. **Player → People pictures…** reads every track's
artist, album artist and title on the player (nothing is written), finds guests
with PodBox's credit rules (`feat.`, `ft.`, `featuring`, `duet with`, `w/`, `f/`;
library artists and `known_artists.txt` keep names such as *Earth, Wind & Fire*
whole) and lists who has a picture, marking pictures PodBox's `fetch_pb art` saved. Names match as PodBox matches them (adapted
from its `art_name.c`): case, accents, punctuation and spaces are ignored, `&`
equals "and", a leading "The" and a trailing ", The" are ignored, and
"Pratchett, Terry" also matches "Terry Pratchett".

**Fetch missing pictures** asks first, then uses the same online sources,
candidate scoring and provider pacing as automatic artist artwork. Each picture
is prepared locally as a square baseline JPEG at the configured size, copied
under a hidden name and renamed. Existing pictures are never replaced. Afterwards
run **Settings → Library → Maintenance → Update Art Cache** on the player, or
**PodBox preparation… → Prepare artwork cache**.

## Known artists

PodBox cuts a guest credit such as `feat. Earth, Wind & Fire` at commas, `&` and
"and", unless the name is an artist with albums on the player or is listed in
`/.rockbox/library/user/known_artists.txt`. **Player → Known artists…** edits that
file: **Find split credits** reads every track's tags (nothing is written) and
lists credits PodBox reads as several people with how often they occur; select
the ones that are one name and add them. **Save list** shows the names added and
removed, creates the file or replaces it only if it hasn't changed since it was
opened, after a verified local backup. It is read the way the player reads it (a
byte-order mark and `#` lines ignored) and is the one file in `/.rockbox/library`
the application writes, because PodBox's guide asks owners to keep it. The list
applies after the next boot, or after switching Featured Artists off and on.

## Limits

* Format checks follow PodBox's source at the pinned revision; they do not
  prove that every game runs or every book renders on the device.
* DRM in EPUB files is reported as *probably DRM-protected* from
  `META-INF/encryption.xml`/`rights.xml`; PodBox itself does not check it.
* Lossy conversion while copying is not offered; Sync converts only hi-res FLAC
  to 16-bit FLAC, when asked.
