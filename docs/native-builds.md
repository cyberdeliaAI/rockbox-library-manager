# Standalone applications and native builds

Release downloads bundle Python, Tcl/Tk, Pillow, requests, mutagen and
tkinterdnd2 with PyInstaller. No Python installation or pip commands are needed
on the user's computer. The source installation remains available.

## Downloads and platform coverage

- `rockbox-library-manager-vVERSION-windows-x64.zip`: extract the whole folder
  and double-click `Rockbox Library Manager.exe`. Next to it,
  `rockbox-library-manager.exe` (with Windows' plain program icon) is the
  [command line](#command-line); double-clicked, it opens the application too,
  without leaving a console window open.
- `rockbox-library-manager-vVERSION-macos-arm64.zip`: for Apple Silicon Macs.
- `rockbox-library-manager-vVERSION-macos-x64.zip`: for Intel Macs.
  Extract the matching `.app` and move it to Applications.
- `rockbox-library-manager-vVERSION-linux-x64.tar.gz`: extract with a tool
  that preserves permissions and symbolic links. In the extracted directory,
  run `./"Rockbox Library Manager"` to open the GUI.

Windows and Linux executables need their accompanying `_internal` directory;
do not move only the executable. macOS bundles likewise need their complete
Contents directory. macOS ZIPs and Linux tarballs preserve PyInstaller's
symbolic links.

Builds are checked on Windows Server 2022, macOS 15 (Apple Silicon), macOS 15
(Intel) and Ubuntu 22.04 (x86-64). Linux needs a graphical desktop and compatible
system libraries, including glibc 2.35 or later; it is not a universal Linux
binary. Other OS versions are not part of this native build matrix.

Official macOS downloads built with the 1.4.0 recipe are Developer ID signed and
notarized by Apple, with a stapled ticket, Gatekeeper and signature checks after
extraction. Ordinary PR/local builds keep ad-hoc integrity signatures; historical
releases retain their original signing status. Windows packages are not
Authenticode signed. See [code signing](code-signing.md) for prerequisites,
secret handling and signed test builds.

Every native archive has a `.sha256` file. Compare it with `Get-FileHash` on
Windows, `shasum -a 256` on macOS, or `sha256sum` on Linux.

FFmpeg is **not bundled**. Artwork and normal library scans work without it.
FLAC conversion and **Audio integrity** require a separate FFmpeg installation.
Use Settings to select its full path,
especially on macOS where Finder's PATH differs from a terminal's PATH.
On frozen Linux builds, external FFmpeg and the file manager inherit the
original system library search path rather than PyInstaller's bundled paths.

Settings, credentials, SQLite data, thumbnails and backups retain their existing
locations and formats. Installing a new application package does not reset them.
Backups remain on the user's configured local storage.

## Homebrew on macOS

The publisher-maintained [Cyberdelia tap](https://github.com/cyberdeliaAI/homebrew-apps)
offers these same macOS archives:

```sh
brew install --cask cyberdeliaAI/apps/rockbox-library-manager
```

The cask selects `macos-arm64` or `macos-x64`, verifies a pinned SHA-256,
installs the app and links its `rockbox-library-manager` CLI. It retains the
same signing status, settings locations and optional external FFmpeg dependency.
It does not disable Gatekeeper or remove quarantine attributes.

Quit the app before upgrading. Use `brew update`, then
`brew upgrade --cask cyberdeliaAI/apps/rockbox-library-manager`.
After successful stable release builds, the **Update Homebrew tap** workflow
verifies the actual macOS downloads against their companion SHA-256 files and
GitHub asset digests, checks the bundled version, and tests the candidate cask
installation and GUI/CLI on both Mac architectures. It then commits the verified
version and hashes to the tap. Prereleases and older versions are skipped.
The tap's own validation workflow checks every cask after the push.

`brew uninstall --cask cyberdeliaAI/apps/rockbox-library-manager` removes the app
and CLI link; settings, credentials, indexes, music and backups remain.
See the tap README for migration from a manually installed app and maintenance.

## Command line

The command-line executable shares the same application and retains existing
`artwork`, `artist`, `album`, `both` and credential-management commands.

Windows, from the extracted directory in Command Prompt or PowerShell (a
console program needs an executable of its own on Windows):

```powershell
.\rockbox-library-manager.exe --version
.\rockbox-library-manager.exe artwork --help
```

macOS:

```sh
"/Applications/Rockbox Library Manager.app/Contents/MacOS/rockbox-library-manager" --version
"/Applications/Rockbox Library Manager.app/Contents/MacOS/rockbox-library-manager" artwork --help
```

Linux, from the extracted directory:

```sh
./rockbox-library-manager --version
./rockbox-library-manager artwork --help
```

## Build locally

Use Python 3.13 with Tcl/Tk on the target OS and architecture. PyInstaller is
not a cross-compiler. Build dependencies are separate from runtime requirements:

```sh
python -m pip install -r requirements-build.txt
# Build the pinned native engines first; see docs/podbox-tools.md.
python scripts/build_podbox.py --source /path/to/disposable/pinned/podbox
python scripts/build_app.py
```

Generated files are ignored by Git: `build/` contains work files and check
reports, while `dist/packages/` contains verified archives and SHA-256 files.
The script derives the version from `rockbox_manager/__init__.py`, renders the
existing application icon, includes project/dependency license notices, and
builds GUI and CLI executables sharing one Python runtime. It tests the extracted
archive from a directory with spaces outside the checkout. macOS signatures are
checked after extraction. Build checks use only temporary settings and libraries.

The frozen checks instantiate the actual desktop, media and background dialogs, require
native drag and drop, exercise SQLite scanning, FLAC tags, JPEG resizing and
verified backups, and check CLI help/version dispatch and HTTPS certificate data.
If FFmpeg is installed, they also perform and verify a real audio conversion.
CI requires that FFmpeg check to run; FFmpeg is still not included in downloads.
On Intel Macs the workflow uses the FFmpeg executable from a pinned
`imageio-ffmpeg` wheel and installs the SDL2 headers and configuration tool
from an upstream release. Both downloads are checked against SHA-256 digests
and stay in the runner's temporary directory. This avoids compiling the
Homebrew FFmpeg dependency tree during Intel builds.
The new PodBox checks additionally exercise actual native database/artwork engines,
decode and analyse a WAV through the bundled host codec, and export a numerical EQ
refit. Helpers and `.codec` libraries are part of Mac signing/notarization. Their
adapted corresponding source and original notices ship under `licenses/PodBox`.
No player or live artwork provider is used by these checks.

## GitHub Actions and publishing

`Native downloads` builds all four targets on pull requests and main pushes.
Validated archives and smoke-test reports appear as workflow artifacts. This
complements the existing six-job Python/platform regression matrix.

Publishing a GitHub release triggers native builds from that release's tag.
The tag must match `v` plus the application version and contain this build recipe.
After all four builds pass, the publication job attaches the archives, SHA-256
files, and the existing source ZIP format to that release. Only the publication
job has `contents: write`; pull-request build jobs cannot publish.

To retry an existing release, run `Native downloads` manually on main and enter
its tag. This replaces generated assets with the same filenames after successful
validation. Leave the tag blank to build workflow artifacts without publishing.

After uploading, `scripts/publish_release.py` compares every attached download
with the locally verified file by name, size and the SHA-256 digest GitHub
reports; a missing, incomplete or different download fails the job.

**Draft-first releases (recommended).** Push the `vVERSION` tag, create a
*draft* release for it (mark it as a pre-release for betas), then run `Native
downloads` manually from that tag with the tag entered and **publish_draft**
checked (and **sign_macos** for official Mac downloads). The draft is published
only after all downloads are attached and verified, so the in-app update check
and Homebrew never see a release without its downloads. Publishing a release
directly still works as before; its downloads are attached afterwards.

## Automatic Homebrew publishing

`.github/workflows/homebrew.yml` runs after successful `Native downloads` release
or manual publication runs. It executes scripts from trusted `main`, excludes
pull-request and ordinary main builds, and updates only
`Casks/rockbox-library-manager.rb` in `cyberdeliaAI/homebrew-apps`. The existing
Tagcast cask is unaffected. Verification and installation jobs have read-only
GitHub permissions. Only the final job receives a dedicated tap deploy key.

The writable deploy key named **Rockbox Library Manager release automation**
is registered in the tap repository. Its private key is stored only as the
`HOMEBREW_TAP_DEPLOY_KEY` Actions secret in this repository; it is not a personal
account token. To rotate it, replace that secret and the corresponding tap
deploy key. Revoke both to disable this cross-repository publishing access.

The workflow is serialized, refuses to downgrade, and refuses to overwrite a
cask changed during validation. Repeated runs with identical downloads do not
create commits. Rebuilding the same release with different verified archives
refreshes its hashes; it does not force reinstallations of existing working
copies. Prefer a new application version for changes users should upgrade to.

To backfill or retry, run **Update Homebrew tap** manually on `main`, optionally
entering the current latest stable tag. A manual run also tests an unchanged
cask and verifies SSH publishing access with a dry-run push. No new release is
needed. Failures leave the cask unchanged; inspect the failed workflow job and
retry after correcting the prerequisite. Concurrent tap changes cause a clean
failure rather than a forced push.
