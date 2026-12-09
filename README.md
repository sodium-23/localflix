# Video Gallery

A one-file video gallery for any folder. Drop `gallery.py` anywhere, run it, and browse your videos in the browser. Needs only Python 3, nothing to install.

## Features

- Finds videos in the folder and all its subfolders (new files show up on refresh)
- Folder buttons at the top to filter by category, with video counts
- Thumbnails and durations, loaded as you scroll
- Search box and sorting (newest, oldest, name, largest)
- Built-in player with working seek, auto-play of the next video, and `Shift+Left` / `Shift+Right` to jump between videos
- Resume where you stopped, "watched" marks, and a Continue watching row
- Optional password protection (`--password` or `GALLERY_PASSWORD`)
- Private by default: only your own device can open it and nothing is uploaded

## Usage

```bash
python3 gallery.py                       # use the current folder
python3 gallery.py /path/to/videos       # use another folder
python3 gallery.py -p 9000               # use a different port
python3 gallery.py --lan                 # also allow other devices on your network
python3 gallery.py --open                # open the browser automatically (desktop)
python3 gallery.py --password            # require a generated random password
python3 gallery.py --password=secret     # require a specific password
GALLERY_PASSWORD=secret python3 gallery.py  # set password via environment variable
```

If you combine a folder path with `--password`, put the folder first (for example, `python3 gallery.py /path/to/videos --password`) or use `--password=secret`.

Then open the address it prints, usually `http://localhost:8000`. Press `Ctrl+C` to stop.

## Using it from another device

**Over USB with adb** (phone to laptop, no network exposed):

```bash
# on the phone
python3 gallery.py /path/to/videos

# on the laptop
adb forward tcp:8000 tcp:8000
```

Open `http://localhost:8000` on the laptop.

**Over Wi-Fi or USB tethering:** start it with `--lan --password` and open the printed address from the other device, for example `http://192.168.x.x:8000`. Because the server uses plain HTTP (not HTTPS), only do this on a network you trust.

## Notes

- Watch progress is saved in a hidden file, `.gallery_progress.json`, inside the video folder (and in your browser). Delete that file to reset it. If the folder is read-only, progress is kept in the browser only.
- When password protection is enabled, every page, API call, and video stream requires signing in, and sessions reset whenever you restart the server.
- Folders are grouped by their first-level subfolder. Videos in the main folder appear under "(this folder)".
- Hidden folders and files (names starting with `.`) found inside the chosen folder are skipped.
- Supported extensions: `.mp4 .webm .mov .mkv .m4v .ogv .ogg .avi .3gp`. Whether a video plays depends on your browser's codec support, so some `.mkv` and `.avi` files may show "No preview".
- Only video files inside the chosen folder are served. The progress file is the only thing the script ever writes.
