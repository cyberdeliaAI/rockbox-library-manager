# Player content: albums, games and e-books

The **Player** page shows the connected PodBox player and, under **Games** and
**E-books**, what PodBox will find on it. **Add to player…** (or dropping files
and folders on the Player page) adds albums, games and e-books after a review.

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

## People pictures

PodBox shows a picture for featured (guest) artists, for each artist of a shared
album artist (`Madonna; Charli XCX`) and for authors, from
`/Artwork/People/<Name>.jpg`. **Player → People pictures…** reads every track's
artist, album artist and title on the player (nothing is written), finds guests
with PodBox's credit rules (`feat.`, `ft.`, `featuring`, `duet with`, `w/`, `f/`;
library artists and `known_artists.txt` keep names such as *Earth, Wind & Fire*
whole) and lists who has a picture. Names match as PodBox matches them (adapted
from its `art_name.c`): case, accents, punctuation and spaces are ignored, `&`
equals "and", a leading "The" and a trailing ", The" are ignored, and
"Pratchett, Terry" also matches "Terry Pratchett".

**Fetch missing pictures** asks first, then uses the same online sources,
candidate scoring and provider pacing as automatic artist artwork. Each picture
is prepared locally as a square baseline JPEG at the configured size, copied
under a hidden name and renamed. Existing pictures are never replaced. Afterwards
run **Settings → Library → Maintenance → Update Art Cache** on the player, or
**PodBox preparation… → Prepare artwork cache**.

## Limits

* Format checks follow PodBox's source at the pinned revision; they do not
  prove that every game runs or every book renders on the device.
* DRM in EPUB files is reported as *probably DRM-protected* from
  `META-INF/encryption.xml`/`rights.xml`; PodBox itself does not check it.
* Lossy conversion while copying is not offered; use **Prepare media…** for
  hi-res FLAC first.
