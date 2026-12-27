# MusicShelf 1.2

MusicShelf checks audio quality, organizes albums, renames tracks and downloads lyrics for local music players. It runs in a terminal on Windows, Linux, NixOS and macOS.

**AI credit** — MusicShelf and this README were created with AI assistance using OpenAI GPT.

## Quick start

1. Extract the entire ZIP into a folder of your choice. Keep the two launchers and `MusicShelf.py` together. You can keep the app separate from your music.
2. On Windows, double-click **Start.bat**. On Linux, NixOS or macOS, open a terminal in the app folder and run `sh start.sh`.
3. When prompted, enter the path to your music folder. If you put MusicShelf inside your library as shown below, enter **`..`** to select the parent folder.
4. Verify the path at the top of the menu. Choose **2** to organize, **3** to download lyrics or **1** to check quality. Running the check after organizing keeps the paths in the report current.

```text
Music/
├── MusicShelf/
│   ├── MusicShelf.py
│   ├── Start.bat
│   ├── start.sh
│   └── README.md
├── Unsorted track.flac
└── Another song.m4a
```

### Choosing a library

| Input at the folder prompt | Result |
| --- | --- |
| `D:\Music` or `~/Music` | Use this directory. Paths with spaces work with or without surrounding quotes. |
| `B` | Open a folder dialog if the desktop supports one. You can always paste a path. |
| `..` | Use the parent of the app folder. Relative paths are always based on the app folder. |
| Enter | Accept the displayed default. On first use this is the app folder. |
| `0` | Cancel selection, or exit during initial setup. |

MusicShelf remembers the last valid selection for your user account. Choose **5** to change it. If the folder is missing or unreadable, MusicShelf asks you to choose again. It does not create a missing library. The selected path appears above every menu.

## Menu

| Key | Action | Scope |
| --- | --- | --- |
| 1 | Check audio quality and save a CSV report | Selected folder and all subfolders |
| 2 | Organize by artist and album, then rename | Selected folder by default. Enter 2 at the scope prompt to include subfolders. |
| 3 | Download lyrics from LRCLIB | Selected folder and all subfolders |
| 4 | Rename in place | Same scope options as 2. Preserves the current directory structure. |
| 5 | Change music folder | Applies to all subsequent actions |
| 0 | Exit | No further changes |

### Organizing and renaming

Options **2** and **4** show a preview before changing files. Type **y** or **yes** to apply it. Press Enter to cancel. Review the paths, especially when including subfolders. Changes already applied will remain if you interrupt the process with Ctrl+C. Keep a backup before reorganizing a large library.

For a track tagged with album artist *Example Artist*, album *Night Drive*, track number *7/14* and title *City Lights*, option 2 produces the following layout.

```text
Example Artist/
└── Night Drive/
    ├── 07 - City Lights.flac
    └── 07 - City Lights.lrc
```

- The artist folder uses **Album Artist** first, then **Artist**. If both are missing, option 2 skips the track. A missing album goes into `Unknown Album`.
- Both options use the track number and title from the tags. Numbers below 10 get a leading zero. If either tag is missing or the number is invalid, option 2 keeps the original filename and option 4 skips the track.
- Audio extensions, audio data, embedded artwork and tags remain unchanged. The app replaces characters forbidden in Windows filenames and shortens very long names.
- Matching `.lrc` and `.txt` files move with the audio. Review any unrelated text files that share a track's base name. Existing destinations are protected. Conflicts receive suffixes such as ` (2)` or ` (3)`.
- The app skips tracks with matching CUE files or ambiguous shared lyric files. It leaves other CUE sheets, standalone artwork, playlists and empty directories in place. Moving or renaming tracks may break existing playlist references.
- Scans skip symbolic links and Windows reparse points within the selected folder. Use local copies of cloud placeholders.

### Lyrics

MusicShelf uses the [LRCLIB API](https://lrclib.net/docs) directly. No personal API key is needed. The app sends artist, track title, album and duration when available. Audio files stay on your device. The app can infer missing artist and title information from a filename like `Artist - Title.flac`.

When the album and duration are available, MusicShelf tries `/api/get` first. If the exact request fails or does not find a suitable synced version, it also tries `/api/search`, unless the service has requested a pause. Candidates must match the normalized artist and title and be within two seconds of the local duration. A matching album helps distinguish editions. Some versions may still differ in timing.

1. A matching line-synced text is saved as a UTF-8 `.lrc` file beside the audio.
2. If only plain lyrics are available, MusicShelf saves a UTF-8 `.txt` file. Player support for plain text varies.
3. Existing non-empty LRC files are skipped, including uppercase extensions. An existing TXT file is preserved while MusicShelf looks for a synced version. Instrumental tracks and unmatched recordings get no new file. Empty or unavailable lyric files are reported and never overwritten.

Requests run sequentially, with at least 1.5 seconds between responses and the next request. The initial network timeout is 25 seconds. Temporary connection failures, read timeouts and server errors receive one retry with a 40-second timeout and a short delay. If a request still fails, MusicShelf can try the other search endpoint. Temporary track failures receive one additional pass after the main scan, if the connection is still available.

MusicShelf honors HTTP Retry-After values, including dates, and pauses network requests after repeated rate limiting, access errors, long server-requested cooldowns or three consecutive failed track lookups. It continues to inventory the remaining files. Run option 3 again after the connection recovers. You can set `MUSICSHELF_CONTACT` to include a public project URL or contact email in the HTTP User-Agent.

#### Terminal download report

Every run ends with a complete summary, including after Ctrl+C or a network pause.

- **Synced LRC** — a non-empty local LRC file is present.
- **Plain TXT only** — a local TXT file is present but there is no non-empty LRC. Each track is listed separately.
- **MISSING LYRICS** — every track with neither text format, excluding tracks identified as instrumental. The report includes the full relative path and the reason, such as a network timeout, no matching record, missing metadata, an empty existing file, or a request that could not be attempted.
- **Instrumental tracks** — tracks that LRCLIB identifies as instrumental. Listed separately.

The counters reflect local sidecar availability and known instrumental matches. Existing files are not checked for lyrical accuracy. For example:

```text
MISSING LYRICS (no LRC or TXT): 2
  Example Artist/Album/01 - First Song.flac | No matching version
  Example Artist/Album/02 - Second Song.flac | Network/API error: /search: Timed out after 40s
PLAIN TEXT ONLY (no synced LRC): 1
  Example Artist/Album/03 - Third Song.flac | Saved TXT
```

### Audio quality

Option 1 creates a timestamped, semicolon-separated CSV in the selected music folder. It reads the actual codec, so an M4A with AAC and an M4A with ALAC get different treatment.

| Result | Interpretation |
| --- | --- |
| LOSSY | The detected codec uses lossy compression. |
| SUSPICIOUS | A repeated sharp high-frequency cutoff may indicate a lossy source. Mastering filters can produce similar results. |
| NO CLEAR SIGNS | The sampled sections showed no consistent cutoff. The recording's origin remains unverified. |
| INCONCLUSIVE | The signal, track duration, sample rate or codec does not allow a confident assessment. |
| ERROR | The file could not be analyzed. See the Reason column. |

The spectral test samples seven segments of up to 1.25 seconds each. It looks for a sustained drop of at least 22 dB between roughly 10 and 20.5 kHz. It can miss transcodes or flag genuine masters. It cannot verify an entire file's integrity, original bit depth or high-resolution provenance. Review the source before replacing any recording.

## Installation and local settings

The first run needs an internet connection to fetch dependencies. MusicShelf uses PyAV and NumPy. The launchers handle setup without a separate FFmpeg installation.

| Platform | Requirements | Settings file |
| --- | --- | --- |
| Windows x64 | Standard 64-bit [Python 3.11–3.14](https://www.python.org/downloads/windows/) with pip and venv. Enable **Add python.exe to PATH**. | `%APPDATA%\MusicShelf\settings.json` |
| Linux | 64-bit Python 3.11–3.14 with pip and venv. Debian and Ubuntu may need `python3-venv`. | `~/.config/MusicShelf/settings.json` |
| NixOS | Nix with access to nixpkgs. The launcher uses nix-shell or a flake-based nix shell with Python, NumPy and PyAV. | `~/.config/MusicShelf/settings.json` |
| macOS | 64-bit Python 3.11–3.14 with pip and venv. For the bundled dependency versions, use macOS 14+ on Apple silicon or 11+ on Intel. | `~/Library/Application Support/MusicShelf/settings.json` |

On Linux and NixOS, an absolute `XDG_CONFIG_HOME` overrides `~/.config`. The settings file stores only the selected path. Close MusicShelf and remove this file to reset the selection.

Python environments live under `%LOCALAPPDATA%\MusicShelf` on Windows, `~/.cache/MusicShelf` on Linux (or `$XDG_CACHE_HOME/MusicShelf`) and `~/Library/Caches/MusicShelf` on macOS. Nix manages its own environment on NixOS.

## Troubleshooting

- **No tracks found** — Check the menu path and the scope. Choose 5 to change the library or include subfolders when organizing.
- **Folder dialog unavailable** — Paste the path at the prompt. The optional dialog uses KDialog or Zenity on Linux when available, with Tk as a fallback.
- **Permission denied** — Close players or tag editors that lock the track and check write access to the library.
- **Network/API error** — Read the endpoint and error reason in the final list. Check internet access to LRCLIB and rerun option 3 when the service is reachable. Existing LRC files are skipped, so you can safely repeat the download operation.
- **Old NixOS error mentioning Disposition and int** — Replace the old Python script and launchers with this version. Version 1.1 handles PyAV 17 cover-art flags and continues to skip actual videos.
- **Setup fails** — Check access to PyPI or nixpkgs. If you replaced your Python installation, close MusicShelf and rename its cached environment directory to let the launcher rebuild it.
