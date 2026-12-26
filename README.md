# Local File Server & Media Browser

A single-file local file server and media browser for any folder. Drop `gallery.py` anywhere, run it, and browse your videos, images, audio, and general files in the browser. Needs only the Python 3 standard library—nothing to install.
![LocalFlix showcase](docs/showcase.png)
## Features

* **Pure-Black Theme & Live Blur Toggle**
  * OLED-friendly pure-black (`#000`) interface with subtle borders
  * Built-in **Blur** toggle in the top bar (saved in `localStorage`) that enables frosted-glass blur on the sticky header, sort menu, tasks popover, selection bar, mobile drawer, and modal viewer
* **Sidebar Navigation, Bookmarks & Storage Meter**
  * Collapsible sidebar (slides out as a drawer on mobile)
  * **Quick Access** virtual tabs with live counts: `Home`, `Videos`, `Images`, `Audio`, and `Downloads`
  * **Storage Bookmarks**: `/DCIM`, `/Movies`, `/Recordings`, and `/Download` (auto-detected under the served folder)
  * Live **free / total disk space** readout in the sidebar footer
* **Folder-Grouped Media & Fast Navigation**
  * **Videos**, **Images**, and **Audio** tabs group files by folder (showing item count, total size, and path), with a **Folders / All** toggle to switch to a flat view anytime
  * Real folder browsing with clickable **breadcrumbs** (`Home / Folder / Subfolder`), a `..` **Back** tile, and `Backspace` keyboard shortcut
  * Compact **Grid View** with crisp folder and file icons (`APK`, `PDF`, `ZIP`, `DOC`, `CODE`, `Audio`) plus 16:9 media cards, and a **List View** with type, size, modified date, and quick actions
  * Live filter box and custom **Sort** menu (`Name A–Z`, `Name Z–A`, `Size Larger`, `Size Smaller`, `Date Newer`, `Date Older`)
* **Media Playback & Watch History**
  * Unified preview modal for videos, images, and audio (plus new-tab viewing for PDFs/text/code and direct download for binaries)
  * Resume where you stopped, "watched" marks, and a **Continue watching** row
  * HTTP `Range` and `HEAD` support for smooth seeking and streaming in external LAN players (such as `mpv`, VLC, or REX Player)
* **Uploads, Bulk ZIP & Tasks**
  * Multi-file **Upload** button and drag-and-drop support with automatic duplicate renaming (`file (1).ext`)
  * **Select Mode** with bulk **Download ZIP** and bulk **Mark Watched**
  * Live **Queue/Tasks** badge and popover tracking upload progress and thumbnail generation
* **Thumbnail Cache Pipeline**
  * Disk-cached thumbnails stored in `.cache/thumbs/` keyed by file path and modified time
  * Uses `ffmpeg` automatically if installed; otherwise falls back to browser-side frame capture (with dark-frame skipping) and caches the result to disk

## Usage

```bash
python3 gallery.py                            # use the current folder
python3 gallery.py /path/to/folder            # use another folder
python3 gallery.py -p 9000                    # use a different port
python3 gallery.py --lan                      # also allow other devices on your network
python3 gallery.py --open                     # open the browser automatically (desktop)
python3 gallery.py --password                 # require a generated random password
python3 gallery.py --password=secret          # require a specific password
GALLERY_PASSWORD=secret python3 gallery.py    # set password via environment variable
```

If you combine a folder path with `--password`, put the folder first (for example, `python3 gallery.py /path/to/folder --password`) or use `--password=secret`.

Then open the address it prints, usually `http://localhost:8000`. Press `Ctrl+C` to stop.

## Using it from another device

**Over USB with adb** (phone to laptop, no network exposed):

```bash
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
* **Uploads without a password:** Without `--password` (or `GALLERY_PASSWORD`), anyone on that network can browse, download, and **upload** files. A startup warning is printed whenever `--lan` is used without a password.
* **Plain HTTP:** Traffic is not encrypted with HTTPS, so only use `--lan` on networks you trust.
* **External players & cookies:** Password protection uses an `HttpOnly`, `SameSite=Strict` session cookie, so external players like `mpv` and VLC cannot log in. Use the browser, or run without a password on a trusted private network.
* **Built-in protections:** Root Lock (`403 Forbidden` on `../`, external symlinks, and hidden dot-files), `X-Content-Type-Options: nosniff`, `Content-Security-Policy: sandbox` on served HTML/SVG/XML files, and a 60-second socket timeout to prevent idle connections from piling up.

## Supported Media Filters

* **Videos:** `.mp4`, `.mkv`, `.webm`, `.mov`, `.avi`
* **Images:** `.jpg`, `.jpeg`, `.png`, `.webp`, `.gif`
* **Audio:** `.ogg`, `.mp3`, `.wav`, `.m4a`, `.flac`
* **Browse Mode (`Home` & Bookmarks):** Shows all non-hidden folders and files

## Notes

* **Disk files written:** The script only writes `.gallery_progress.json` (watch history), `.cache/thumbs/` (cached thumbnails), and any files you explicitly upload. If you run it inside a Git repo, add `.gallery_progress.json` and `.cache/` to `.gitignore`.
* **Optional `ffmpeg`:** Installing `ffmpeg` (e.g., `pkg install ffmpeg` in Termux or `sudo apt install ffmpeg` on Linux) enables fast server-side thumbnail generation.
* **Sessions:** When password protection is enabled, every page, API call, thumbnail, and file stream requires signing in, and sessions reset whenever you restart the server.
* **Hidden items:** Dot-files and dot-folders (names starting with `.`) are skipped and blocked from being served.
