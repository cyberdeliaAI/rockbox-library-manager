# Working with PodBox's fetch_pb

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

See also [lyrics and liner notes](lyrics-and-notes.md) and
[player content](player-content.md) (book covers and people pictures).
