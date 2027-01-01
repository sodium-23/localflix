# Local File Server & Media Browser

A single-file local file server and media browser for any folder. Drop `gallery.py` anywhere, run it, and browse your videos, images, audio, and general files in the browser. Needs only the Python 3 standard library—nothing to install.

![LocalFlix showcase](docs/showcase.png)

## Features

* **Pure-Black Theme & Live Blur Toggle**

  * OLED-friendly pure-black (`#000`) interface with subtle borders

  * Built-in **Blur** toggle in the top bar (saved in `localStorage`) that enables frosted-glass blur on the sticky header, sort menu, tasks popover, selection bar, action dialogs, mobile drawer, and modal viewer

* **Sidebar Navigation, Bookmarks & Storage Meter**

  * Collapsible sidebar (slides out as a drawer on mobile)

  * **Quick Access** virtual tabs with live counts: `Home`, `Videos`, `Images`, `Audio`, and `Downloads`

  * **Storage Bookmarks**: `/DCIM`, `/Movies`, `/Recordings`, and `/Download` (auto-detected under the served folder)

  * Live **free / total disk space** readout in the sidebar footer

* **Folder-Grouped Media & Fast Navigation**

  * **Videos**, **Images**, and **Audio** tabs group files by folder (showing item count, total size, and path), with a **Folders / All** toggle to switch to a flat view anytime

  * Real folder browsing with clickable **breadcrumbs** (`Home / Folder / Subfolder`), a `..` **Back** tile, and `Backspace` keyboard shortcut

  * Compact **Grid View** with crisp folder and file icons (`APK`, `PDF`, `ZIP`, `DOC`, `CODE`, `Audio`) plus 16:9 media cards, and a **List View** with type, size, modified date, and quick actions

  * Live filter box, custom **Sort** menu (`Name A–Z`, `Name Z–A`, `Size Larger`, `Size Smaller`, `Date Newer`, `Date Older`), 15-second scan/count caching, and a top-bar **Refresh** button for files added outside the browser

* **Media Playback, M3U Playlists, Subtitles & Watch History**

  * Unified preview modal for videos, images, and audio (plus new-tab viewing for PDFs/text/code and direct download for binaries)

  * Automatic sidecar `.srt` and `.vtt` subtitle detection in the browser player (`.srt` converted to WebVTT on the fly with a `CC` indicator)

  * Resume where you stopped, "watched" marks, and a **Continue watching** row

  * Fast zero-copy streaming (`os.sendfile`, `TCP_NODELAY`, no mid-stream timeout) with full HTTP `Range` and `HEAD` support for smooth seeking in external players (`Just Player`, `VLC`, `mpv`)

  * **Copy link** button in Grid cards, file tiles, List view, and the media modal—complete with per-file signed stream tokens when `--password` is enabled

  * **M3U Playlists** on Videos and Audio tabs (whole tab or current folder) with **M3U ↓** download and **Copy M3U** signed stream links for VLC and `mpv`

* **Resumable Chunked Uploads, Bulk ZIP & Tasks**

  * Multi-file **Upload** button and drag-and-drop support with automatic duplicate renaming (`file (1).ext`) and `--no-upload` to disable uploads

  * 2 MB resumable chunked uploads stored hidden in `.cache/uploads/` with content-based fingerprinting (survives Wi-Fi drops and mobile browser re-picks), 2-file concurrency queue, auto-retry with backoff, and **Retry / Cancel** controls in the **Tasks** popover

  * **Select Mode** with bulk **Download ZIP** and bulk **Mark Watched**

* **Opt-In File Management (`--rw`)**

  * Off by default; enable with `--rw --password` to unlock **New folder**, **Rename**, **Move** (with a filterable folder picker), and **Delete**

  * Deleting files or folders moves them safely into `.trash/<timestamp>-<name>` instead of permanently erasing them, and symlinks are unlinked without touching their targets

* **Thumbnail & Duration Pipeline**

  * Disk-cached thumbnails stored in `.cache/thumbs/` keyed by file path and modified time

  * Uses `ffmpeg` (with the `thumbnail=48` filter to skip black intro frames) and `ffprobe` (cached in `.cache/durations.json`) automatically when installed, populating video duration badges on cards

  * Falls back to browser-side frame capture for compatible formats while skipping huge files (> 300 MB) and non-browser containers (`.mkv`, `.avi`, `.ts`, `.m2ts`)

## Usage

```
python3 gallery.py                            # use the current folder
python3 gallery.py /path/to/folder            # use another folder
python3 gallery.py -p 9000                    # use a different port
python3 gallery.py --lan                      # also allow other devices on your network
python3 gallery.py --open                     # open the browser automatically (desktop)
python3 gallery.py --password                 # require a generated random password
python3 gallery.py --password=secret          # require a specific password
python3 gallery.py --no-upload                # disable uploads (browse, stream, download only)
python3 gallery.py --rw --password            # enable file management (mkdir, rename, move, .trash/ delete)
GALLERY_PASSWORD=secret python3 gallery.py    # set password via environment variable

```

If you combine a folder path with `--password`, put the folder first (for example, `python3 gallery.py /path/to/folder --password`) or use `--password=secret`.

Then open the address it prints, usually `http://localhost:8000`. Press `Ctrl+C` to stop.

## Using it from another device

**Over USB with adb** (phone to laptop, no network exposed):

```
# on the phone (Termux)
python3 gallery.py /sdcard

# on the laptop
adb forward tcp:8000 tcp:8000

```

Open `http://localhost:8000` on the laptop.

**Over Wi-Fi or USB tethering:** start it with `--lan --password` and open the printed address from the other device, for example `http://192.168.x.x:8000`.

## Security

* **Local by default:** It listens only on `127.0.0.1` (your own device) unless you pass `--lan`.

* **LAN exposure:** `--lan` makes the server reachable by everyone on the same network.

* **Uploads without a password:** Without `--password` (or `GALLERY_PASSWORD`), anyone on that network can browse, download, and **upload** files (pass `--no-upload` to disable uploads). A startup warning is printed whenever `--lan` is used without a password.

* **Strict `--rw` gate:** File management (`--rw`) is off by default and **refuses to start** unless `--password` or `GALLERY_PASSWORD` is set.

* **Plain HTTP:** Traffic is not encrypted with HTTPS, so only use `--lan` on networks you trust.

* **External players & signed links:** Web UI login uses an `HttpOnly`, `SameSite=Strict` session cookie. When `--password` is enabled, **Copy link** and **Copy M3U** append HMAC-signed `?token=` parameters so external players (`Just Player`, `VLC`, `mpv`) can stream directly without logging in. Tokens cannot browse other files or modify data, and all copied links automatically invalidate when you restart the server.

* **Built-in protections:** Root Lock using `os.path.realpath` and `os.path.commonpath` (`403 Forbidden` on `../`, external symlinks, and hidden dot-files—including `.cache/` and `.trash/`), symlink-safe mutations, `X-Content-Type-Options: nosniff`, `Content-Security-Policy: sandbox` on served HTML/SVG/XML files, and a 60-second idle socket timeout (paused during active file streams).

## Supported Media Filters

* **Videos:** `.mp4`, `.mkv`, `.webm`, `.mov`, `.avi`, `.m4v`, `.ts`, `.m2ts`

* **Images:** `.jpg`, `.jpeg`, `.png`, `.webp`, `.gif`, `.avif`, `.bmp`

* **Audio:** `.ogg`, `.mp3`, `.wav`, `.m4a`, `.flac`, `.opus`, `.aac`

* **Subtitles (sidecar):** `.vtt`, `.srt` (auto-detected alongside matching videos)

* **Browse Mode (`Home` & Bookmarks):** Shows all non-hidden folders and files

## Notes

* **Disk files written:** The script only writes `.gallery_progress.json` (watch history), `.cache/thumbs/` (cached thumbnails), `.cache/durations.json` (cached video durations), `.cache/uploads/` (temporary resumable upload parts), `.trash/` (items deleted in `--rw` mode), and any files you explicitly upload. If you run it inside a Git repo, add `.gallery_progress.json`, `.cache/`, and `.trash/` to `.gitignore`.

* **Optional `ffmpeg` / `ffprobe`:** Installing `ffmpeg` (e.g., `pkg install ffmpeg` in Termux or `sudo apt install ffmpeg` on Linux) enables fast server-side thumbnail generation and automatic video duration badges.

* **Sessions:** When password protection is enabled, every page, API call, thumbnail, and file stream requires either a valid session cookie or a signed per-file/playlist token, and both reset whenever you restart the server.

* **Hidden items:** Dot-files and dot-folders (names starting with `.`) are skipped and blocked from being served.
