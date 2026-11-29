# Run from source, command line and tests

The [standalone downloads](native-builds.md) need no Python installation. To run
from source instead, download `rockbox-library-manager-vVERSION.zip` from
[Releases](https://github.com/cyberdeliaAI/rockbox-library-manager/releases) and
extract it, or clone this repository. Open a terminal in the extracted folder.
Python 3.10 or later, including Tk, is required.

## Windows

Install Python 3.13 with Tcl/Tk support, then run:

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe rockbox_library_manager.py
```

After installation, double-click `start_rockbox_library_manager.bat` to launch.

## macOS and Linux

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

## Optional drag and drop

Install `tkinterdnd2` with the same virtual environment's Python:

```sh
.venv/bin/python -m pip install tkinterdnd2
```

On Windows, use `.venv\Scripts\python.exe` instead.

## Command line

With your virtual environment activated:

```sh
python rockbox_library_manager.py --version
python -m rockbox_manager --help
python rockbox_library_manager.py artwork --help
python rockbox_library_manager.py artwork both "/path/to/Music"
```

Installing the folder as a package (`python -m pip install -e .`) also provides a
`rockbox-library-manager` command with the same options. The standalone
downloads include the same command; see the [native build guide](native-builds.md#command-line).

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

`rockbox_library_manager.py` is the entry point and `rockbox_manager/` holds the
application. [AGENTS.md](../AGENTS.md) describes what each module does.
