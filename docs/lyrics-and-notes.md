# Lyrics and liner notes

PodBox shows timed lyrics on its Lyrics screen and has a page for every artist
and album, with liner notes and biographies written in Markdown. The application
shows what the player will find, and writes new lyrics files and pages after a
review. It never changes music files, and it never replaces a lyrics file.

## Lyrics

Open **Lyrics…** on a selected album or artist in the library, from
**Album details…**, or for the whole player from **Player → Lyrics…**.

The window checks each track the way PodBox's Lyrics screen looks for lyrics
(adapted from its `lyrics.c`):

1. A `.lrc`, `.lrc8` or `.snc` file named after the track, or after its title
   with `* / : < > ? \ |` replaced by `_` and `"` by `'`, in the track's folder,
   then each folder above it, up to the player's root or the music folder.
   `.lrc` is tried before `.lrc8` and `.snc`; names match without regard to case.
2. Otherwise, an ID3v2 SYLT frame in an MP3 (MP1/MP2/MP3 only).

The first file found is the one PodBox uses, so a file it can't show hides any
other. The window marks such files:

| State | Meaning |
| --- | --- |
| Timed lyrics file / in the MP3 | PodBox shows them |
| Lyrics file PodBox can't show | UTF-16, no `[mm:ss.xx]` times (or `.snc` time markers); fix or remove that file yourself |
| Lyrics file in a folder above | Music on this computer only: **Add to player** and **Sync** copy album folders, so the player won't get it. New lyrics can be saved beside the track, which comes first |
| Timed lyrics in tags only | Timed text in a lyrics tag (`LYRICS`, `UNSYNCEDLYRICS`, `©lyr`, `USLT`, …). PodBox doesn't read tags; **Save** writes them as a `.lrc` file |
| Plain lyrics in tags only | Untimed lyrics; PodBox needs timing |
| Audiobook or podcast | Skipped like the player skips spoken word |

A `.lrc` without a byte-order mark is read in the player's default codepage, so
the window notes non-ASCII UTF-8 files without one. Lyrics files PodBox's
`fetch_pb lyrics` saved are marked `fetch_pb` (or `fetch_pb (edited)`), read from
its manifest.

**Look up missing on LRCLIB** asks [LRCLIB](https://lrclib.net) about tracks
without lyrics PodBox shows (only when you press it), with the track's artist,
title, album and length. It takes LRCLIB's exact match, or a search result whose
length is within two seconds and whose title and artist match closely, as
PodBox's own `fetch_pb lyrics` does. Requests are paced, no contact details are
sent, and lookups stop after five failures in a row. Tracks LRCLIB has nothing
for are remembered privately on this computer and asked about again after 30
days, or at once with **Ask again about tracks LRCLIB didn't have**.

Every result is listed for review: select a track to read the lyrics and the
match, and untick wrong ones. **Save selected** writes `<track>.lrc` beside each
track as UTF-8 with a byte-order mark, with `[ti:]`, `[ar:]`, `[al:]` and `[by:]`
lines. Where LRCLIB has word timing, each word keeps its time
(`[00:01.00]<00:01.00>Here <00:01.20>we…`), which PodBox's **Highlight Sung Words**
shows; an empty timed line marks a gap of 1.5 seconds or more, as `fetch_pb` does.
Word timing that can't be read safely falls back to the line timing. Each file is written under a hidden name, verified and renamed. A track
that changed, or gained a lyrics file, since it was checked is skipped, and no
existing file of the same name (in any case) is ever replaced. On the player the
hidden file is listed in the recovery journal first, so an interruption is
cleaned up by **Clean up interrupted copy**.

Lyrics files beside the tracks go to the player with **Add to player** and
**Sync**, also when only some tracks of an album are copied for a playlist (by
the track's file name or title). If the player already has a different lyrics
file there, for example one `fetch_pb` saved, it is kept and the rest is copied.
When a write on the player was interrupted, saving waits until **Add to player…
→ Clean up interrupted copy** has removed the hidden file.

Lyrics are copyright; keep them for your own listening.

## Liner notes and biographies

Turn them on on the player first: **Settings > Library > Music > Liner Notes and
Biographies > Enabled**. The **Notes** tab says whether the player's settings
have them on.

Pages are Markdown files PodBox reads from:

| Page | File |
| --- | --- |
| An album | `/Notes/Albums/<Artist> - <Album>.md` |
| A person (an artist, producer, anyone) | `/Notes/People/<Name>.md` |
| Anything else | `/Notes/<Folder>/<Name>.md` |
| An album, beside the music | `notes.md` in the album folder, named "Artist - Album" after its folders |
| A person, beside the music | `bio.md` in the artist's folder |

A page in `/Notes` wins over the same page beside the music, and `.md` over
`.txt`. Names match the way PodBox matches pictures (capitals, accents,
punctuation and a leading "The" don't matter); an album's page is found by
album artist and title, else by title alone.

### On the player

**Player → Notes** lists every page with its kind, size and whether PodBox uses
it, and which pages PodBox's `fetch_pb notes` wrote (editing one makes it yours;
`fetch_pb` then leaves it alone). **New page…** asks for the kind and the name
and opens the editor; **Edit…** (or a double click) opens a page; **Remove…**
moves it into a verified local backup first.

### From Wikipedia

**Notes → From Wikipedia…** lists the player's albums (one track's tags per album
folder) and album artists that have no page. **Look up** (the selected rows, or
all) finds each on MusicBrainz with a close match on both artist and title
(preferring the album over a single or a live album; an artist name several
MusicBrainz artists share is left for you to write), follows MusicBrainz's link
to Wikidata and from there to the English Wikipedia article, and takes the
article's opening section. MusicBrainz allows one request a second; when it is
busy, the lookup waits once and asks again, and three failures in a row stop it.
Nothing is fetched before you ask, and no contact details are sent.

Select a row to read the page, untick the ones you don't want, then **Save
selected pages**: albums go to `/Notes/Albums/<Artist> - <Album>.md` and artists to
`/Notes/People/<Name>.md`, each ending with the line PodBox's `fetch_pb notes`
writes, `*Adapted from Wikipedia, "<Title>", <address>, CC BY-SA 4.0.*`, which the
licence requires when a page is passed on. Pages are cut at about 8 KB, at a
paragraph. Existing pages are never replaced; PodBox adds the track list and the
pages that mention each one.

### Beside the music

**Liner notes…** on a selected album, or in **Album details…**, edits that
album's `notes.md`. It goes to the player with the album when you add or sync it.
An existing `notes.txt` is edited instead (PodBox reads it), but **Add to player**
and **Sync** copy only `notes.md`. A page is saved only into the album folder as
it is: if the folder was moved or renamed meanwhile, nothing is created.

### The editor

The editor is plain Markdown with PodBox's marks: `#` and `##` headings, `*dimmed*`,
`**bold**`, `> pull lines`, lists, `[Name]` links and `<!-- comments -->`. Write
each paragraph on one line; each line is a line on the player. **Insert** adds:

* **A section for each track**, read from the album's tags: `## 1. Title` per
  track, under `# Disc N` headings when the album has more than one disc, so a
  track's section opens with it on the player.
* PodBox's pieces: `{{tracks}}`, `{{albums}}`, `{{mentions}}`, `{{contents}}` and
  the album line `[{{artist}}] · {{year}} · {{genre}}`.
* **Opening of the Wikipedia article** for the album or artist, fetched only when
  chosen (below), with the source line Wikipedia's licence asks you to keep.
* **Background text from TheAudioDB** for the album or artist, fetched only when
  chosen, with a line naming its source.

The checks under the text count the 32 KB PodBox reads of a page, more than 512
links, bracketed names over 192 bytes, a first heading that repeats the page's
name and pieces PodBox doesn't know.

**Save** creates a new page under a hidden name, verified and renamed, and never
over an existing file; an unchanged page is not rewritten. Saving over a page you opened first checks that it hasn't
changed since, then keeps a verified copy of the previous version in the local
`notes-backups` folder. Pages that aren't UTF-8 are not opened, so no characters
change. PodBox shows an edit the next time the page opens; a new page appears
after the player next connects to a computer, or after **Settings > Library >
Maintenance > Rebuild File Index**.

## Limits

* SYLT frames are not written, and lyrics are never embedded in music files.
* Wikipedia pages hold the article's opening only. PodBox's `fetch_pb notes` adds
  background sections, personnel credits and pages for producers and band
  members; its pages are shown and can be edited here.
* An album's page beside the music is matched by folder on the player; the
  **Notes** tab names the page each album folder gives, not the album it plays.
