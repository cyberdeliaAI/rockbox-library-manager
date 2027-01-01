# Rockbox Library Manager

**A desktop companion for [Rockbox](https://www.rockbox.org/) and [PodBox](https://github.com/anthonyfletcher/podbox)
on Windows, macOS and Linux.** It keeps your music library in order and helps you
get it, and everything that goes with it, onto your player.

## Screenshots

Screenshots from version 1.1.0-beta.1 on Windows.

**Browse your music library** — explore artists and albums with their artwork.

![Artist library with artwork, search and library health tools](docs/screenshots/artist-library.png)

**Find artwork** — search online and choose an image for an artist or album.

![Artwork search showing image choices for a-ha](docs/screenshots/find-artwork.png)

## What it does

**Your music library**

- Browse artists and albums with their artwork.
- Find missing artwork online or use your own, saved in a form Rockbox can show.
- Find duplicate artists, tag mistakes and tags that trouble Rockbox, and fix
  them in the album tag editor.
- Convert hi-res FLAC and fix artwork that is too large or that the player can't show.
- See an album's tracks, and read background information on an artist or album.

**Your player**

- Add albums, playlists, games and e-books, or keep a selection in sync with
  your computer.
- Update the Rockbox database, or build PodBox's database, artwork cache and
  sound index.
- Add timed lyrics, liner notes and biographies, pictures of artists and
  authors, and covers for e-books, audiobooks and podcasts.
- Keep a listening history from the player, with optional Last.fm or
  ListenBrainz scrobbling.
- Check that audio files decode cleanly, and make EQ presets with fewer bands.

Tag edits and changes to the player are shown for review before anything is written.

## Download

Download the package for your system from
[Releases](https://github.com/cyberdeliaAI/rockbox-library-manager/releases):

| System | Package ending | Start |
|---|---|---|
| Windows, 64-bit | `windows-x64.zip` | Extract the whole folder and open `Rockbox Library Manager.exe`. |
| macOS, Apple Silicon | `macos-arm64.zip` | Extract and move `Rockbox Library Manager.app` to Applications. |
| macOS, Intel | `macos-x64.zip` | Extract and move `Rockbox Library Manager.app` to Applications. |
| Linux, x86-64 | `linux-x64.tar.gz` | Extract and run `./"Rockbox Library Manager"` inside the extracted folder. |

No Python installation is needed. On Windows and Linux, keep the program next
to its `_internal` folder. For FLAC conversion or **Audio integrity**, install
FFmpeg separately and select it in **Settings**. Library scans and artwork
work without it.

On macOS you can also install with [Homebrew](https://github.com/cyberdeliaAI/homebrew-apps):

```sh
brew install --cask cyberdeliaAI/apps/rockbox-library-manager
```

Homebrew installs the latest stable version; beta versions are on the Releases page.
To run from source with Python, see [run from source](docs/run-from-source.md).

## Getting started

1. Start the application and choose your music folder.
2. Scan the library to build the local index.
3. Browse artists and albums, then fetch missing artwork or choose it yourself.
4. Run **Library Health** to check tags and artist names.
5. Connect your player and open **Player** in the sidebar for everything on the player.

Most online sources need no key; a few give more results with a free key in
**Settings → Online sources**. Your settings are kept when you replace the
application with a newer version.

## Guides

- [Library, artwork and tags](docs/library-and-artwork.md): online sources and keys, Library Health, the tag editor and duplicate artists
- [Album details, health checks and updates](docs/library-details.md)
- [Prepare media for PodBox](docs/media-preparation.md)
- [Player content](docs/player-content.md): adding, games, e-books and their covers, playlists, sync, people pictures and known artists
- [Lyrics and liner notes](docs/lyrics-and-notes.md)
- [Working with PodBox's fetch_pb](docs/fetch_pb.md)
- [Rockbox database updates](docs/rockbox-database.md)
- [PodBox preparation](docs/podbox-tools.md): database, artwork cache, soundscan and EQ Refit
- [Listening history and audio integrity](docs/listening-and-integrity.md)
- [Downloads, Homebrew and the command line](docs/native-builds.md)
- [Run from source and tests](docs/run-from-source.md)
- [Changelog](CHANGELOG.md)

## Credits and origins

Full credit for **PodBox and the original Rockbox Music Artwork Fetcher** goes to
[Anthony Fletcher (@anthonyfletcher)](https://github.com/anthonyfletcher).
This application grew out of his
[artwork tool](https://github.com/anthonyfletcher/podbox/tree/master/tools/art_fetch),
and its artwork engine is adapted from his
[`art_fetch.py`](https://github.com/anthonyfletcher/podbox/blob/master/tools/art_fetch/art_fetch.py).
His work is the foundation of this project. [CREDITS.md](CREDITS.md) lists the
other projects and sources this application uses.

## License

This project is distributed under the **GNU General Public License, version 2
(GPL-2.0)**, following the license of the original PodBox source.
The full license is included in [LICENSE](LICENSE). See also
[PodBox's license declaration](https://github.com/anthonyfletcher/podbox#licence).
