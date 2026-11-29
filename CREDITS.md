# Credits and source attribution

The listening-history, optional scrobbling and audio-integrity additions were
inspired by [Scrobbox by Roy](https://github.com/RoyLikesAudio/Scrobbox), reviewed
at commit `592a89f653e8735573bf66eaedf9dd50607d0c8e`. They are independent Python/Tk
implementations using the portable-player log format and service API documents;
no Scrobbox source or PyQt UI is included. Existing GPL-2.0-only licensing applies.

Rockbox Library Manager was created as a desktop helper for
[PodBox](https://github.com/anthonyfletcher/podbox).

## Anthony Fletcher and PodBox

Full credit for PodBox and the original **Rockbox Music Artwork Fetcher** goes to
[Anthony Fletcher (@anthonyfletcher)](https://github.com/anthonyfletcher).
His artwork tool provided the foundation on which this application was built.

- Original project: [anthonyfletcher/podbox](https://github.com/anthonyfletcher/podbox)
- Original tool and documentation: [tools/art_fetch](https://github.com/anthonyfletcher/podbox/tree/master/tools/art_fetch)
- Original source: [tools/art_fetch/art_fetch.py](https://github.com/anthonyfletcher/podbox/blob/master/tools/art_fetch/art_fetch.py)
- Adapted component here: [rockbox_manager/artwork_engine.py](rockbox_manager/artwork_engine.py)

The artwork engine retains and adapts the original tool's artist and album
artwork lookup, candidate scoring, image processing, and caching workflows.
Changes made here include integration into a Python package, desktop interface
support, shared application versioning, and artwork workflow adjustments.

The desktop interface and additional library-management features are maintained
in this companion project by [cyberdeliaAI](https://github.com/cyberdeliaAI).
Full credit for the original artwork tool remains with Anthony Fletcher.

The PodBox preparation engines and host codecs are built from the player sources
at `a438f3a4f2a1c3894fee99959ba5506760d1a514`, including `database_pb`,
`artcache_pb` and `soundscan`. Their original source/license notices are retained
in the corresponding-source archive shipped in `licenses/PodBox/source.tar.gz`.
This project's host adapters enforce the local preview overlay and explicit FAT
timestamps; these adaptations are marked in the supplied source and build recipe.

`rockbox_manager/_eq_refit.py` adapts Anthony Fletcher's numerical EQ fitter.
`guest_credits.py` ports his PodBox `db_featured_parse.c`; the 56 fixed parser
cases are adapted from its `tools/dbfeat` harness. These originate from the same
pinned PodBox revision and are distributed under GPL v2 with this application.

`people_art.py` adapts the person-name reduction of PodBox's
`apps-ipod/metadata/art_name.c`. `lyrics.py` follows the lyrics search of
`apps-ipod/viewers/lyric_viewer/lyrics.c` (adapted there from Rockbox's
`apps/plugins/lrcplayer.c`, © 2008-2009 Teruaki Kawashima) and the LRCLIB matching of
`tools/fetch/lyric_fetch.py`; `notes.py` follows the page naming and matching of
`apps-ipod/viewers/notes_viewer/notes_files.c` and `docs/podbox/notes-guide.md`.
Lyrics lookups use the public [LRCLIB](https://lrclib.net) API only on request.
`book_covers.py` adapts `tools/fetch/art_books.py` and the name rules of
`tools/fetch/fetchlib.py` (finding books, audiobooks and podcasts, the pictures the
player already shows, ISBN/ASIN handling and candidate matching); covers come, on
request, from [Audnexus](https://audnex.us), Apple, [Open Library](https://openlibrary.org)
and podcasts' own feeds.
`wiki_notes.py` writes the Wikipedia source line of `tools/fetch/notes_fetch.py`;
its text comes, on request, from [Wikipedia](https://www.wikipedia.org) (CC BY-SA
4.0) through [MusicBrainz](https://musicbrainz.org) and
[Wikidata](https://www.wikidata.org) links. `pbg.py` and `ebooks.py` are independent Python
readers written from PodBox's Arcade loader (`apps-ipod/games/arcade`, SDK
`arcade/sdk`) and e-book readers (`apps-ipod/viewers/text_viewer`,
`apps-ipod/files/book_index.c`) at the pinned revision, so the application
predicts what the player accepts. The game catalogue reads releases of
[cyberdeliaAI/podbox-games](https://github.com/cyberdeliaAI/podbox-games) (MIT);
games are downloaded only when you choose them and are not bundled.

## Tagcast

The online sources in [rockbox_manager/sources.py](rockbox_manager/sources.py)
(MusicBrainz release groups, Deezer, Apple Music, Discogs, Last.fm, TheAudioDB and
fanart.tv lookups, title matching and per-host request pacing) are adapted from
[Tagcast](https://github.com/cyberdeliaAI/tagcast)'s `sources.py`, a metadata
editor for iBroadcast by the same author, published under the MIT licence. They
are included here under GNU GPL v2 like the rest of this application.

The stable-release checker and its regression tests are adapted from Tagcast
0.41.1. Album-detail and track-health behavior also takes inspiration from its
read-only summaries. The checker retains the upstream MIT notice in
`rockbox_manager/updates.py`; the MIT notice is reproduced below for source
and packaged documentation.

```text
MIT License

Copyright (c) 2026 Cyberdelia

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

Artist/album background identity matching and HTML-to-text handling in
`rockbox_manager/online_info.py` are adapted from Tagcast 1.6.5. The macOS
signing verification in `scripts/macos_signing.py` follows Tagcast's tested
Developer ID/notarization workflow, adapted for this application's PyInstaller
GUI and CLI. Both adapted files retain the upstream MIT notice above their
implementation; the notice reproduced above also applies.

## Rockbox and other contributors

PodBox builds on [Rockbox](https://www.rockbox.org/) and other projects credited
in [PodBox's development credits](https://github.com/anthonyfletcher/podbox#development-credits).
Thank you to those authors and contributors for the underlying player software
and ecosystem.

Artwork displayed or downloaded by the application belongs to its respective
creators and rights holders. Python dependencies retain their own licenses.

## License

PodBox declares its source and additions licensed under the GNU General Public
License, version 2. Rockbox Library Manager, including its adapted artwork engine,
is distributed under GNU GPL v2. The full text is included in [LICENSE](LICENSE),
copied verbatim from [PodBox's docs/COPYING](https://github.com/anthonyfletcher/podbox/blob/master/docs/COPYING).

These attribution and license notices were added on 2026-09-25 to correct their
omission from the initial publication.
