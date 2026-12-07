#!/usr/bin/env python3
"""
Video gallery that works in ANY folder.

Usage:
    python3 gallery.py                 # use the folder you are in
    python3 gallery.py /path/to/videos # use another folder
    python3 gallery.py -p 9000         # different port
    python3 gallery.py --lan           # also reachable from other devices on your Wi-Fi

Then open the address it prints (usually http://localhost:8000).
Only needs Python 3, nothing to install.
"""
import argparse
import json
import mimetypes
import os
import re
import socket
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

EXTS = (".mp4", ".webm", ".mov", ".mkv", ".m4v", ".ogv", ".ogg", ".avi", ".3gp")
mimetypes.add_type("video/x-matroska", ".mkv")
mimetypes.add_type("video/mp4", ".m4v")

ROOT = os.getcwd()

PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Videos</title>
<style>
  * { box-sizing: border-box; }
  body { font-family: system-ui, -apple-system, sans-serif; background: #121212; color: #fff; margin: 0; padding: 20px; }
  .header { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin-bottom: 20px; }
  h1 { font-size: 1.4rem; margin: 0; margin-right: auto; }
  .count { color: #888; font-size: 0.9rem; }
  input, select { background: #1e1e1e; color: #fff; border: 1px solid #333; border-radius: 8px; padding: 8px 10px; font-size: 0.9rem; }
  input { min-width: 180px; }
  .cats { display: flex; gap: 8px; overflow-x: auto; margin-bottom: 16px; padding-bottom: 4px; }
  .chip { background: #1e1e1e; color: #ccc; border: 1px solid #333; border-radius: 999px; padding: 6px 14px; font-size: .85rem; cursor: pointer; white-space: nowrap; }
  .chip small { color: #888; margin-left: 6px; }
  .chip.active { background: #fff; color: #000; border-color: #fff; }
  .chip.active small { color: #555; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 16px; }
  .card { background: #1e1e1e; border-radius: 10px; overflow: hidden; cursor: pointer; transition: transform .2s, box-shadow .2s; }
  .card:hover { transform: translateY(-4px); box-shadow: 0 8px 20px rgba(0,0,0,.5); }
  .thumb { position: relative; width: 100%; aspect-ratio: 16/9; background: #000; display: flex; align-items: center; justify-content: center; }
  .thumb img { width: 100%; height: 100%; object-fit: cover; display: none; }
  .loader { font-size: .8rem; color: #777; }
  .duration { position: absolute; bottom: 8px; right: 8px; background: rgba(0,0,0,.8); padding: 2px 6px; border-radius: 4px; font-size: .75rem; display: none; }
  .meta { padding: 10px 12px; font-size: .85rem; color: #ccc; }
  .name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .sub { color: #777; font-size: .75rem; margin-top: 3px; display: flex; justify-content: space-between; gap: 8px; }
  .sub span:first-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .empty { color: #888; padding: 40px 0; text-align: center; }
  .modal { display: none; position: fixed; inset: 0; background: rgba(0,0,0,.94); flex-direction: column; align-items: center; justify-content: center; z-index: 1000; }
  .modal.active { display: flex; }
  .modal video { max-width: 95vw; max-height: 82vh; border-radius: 8px; background: #000; }
  .title { margin-top: 12px; color: #ccc; font-size: .9rem; max-width: 90vw; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .close, .nav { position: absolute; color: #fff; cursor: pointer; background: none; border: none; font-size: 2.2rem; padding: 10px 16px; }
  .close { top: 10px; right: 14px; }
  .nav.prev { left: 6px; top: 50%; }
  .nav.next { right: 6px; top: 50%; }
</style>
</head>
<body>
  <div class="header">
    <h1>Videos</h1>
    <input id="search" type="search" placeholder="Search...">
    <select id="sort">
      <option value="new">Newest</option>
      <option value="old">Oldest</option>
      <option value="name">Name</option>
      <option value="big">Largest</option>
    </select>
    <span class="count" id="count">Scanning...</span>
  </div>
  <div class="cats" id="cats"></div>
  <div class="grid" id="grid"></div>

  <div class="modal" id="modal">
    <button class="close" id="close">&times;</button>
    <button class="nav prev" id="prev">&#8249;</button>
    <button class="nav next" id="next">&#8250;</button>
    <video id="player" controls autoplay playsinline></video>
    <div class="title" id="title"></div>
  </div>

<script>
const $ = id => document.getElementById(id);
const grid = $("grid"), count = $("count"), modal = $("modal"), player = $("player");
let videos = [], shown = [], idx = -1, observer = null;
const ALL = "\u0000all";
let cat = ALL;
const catOf = v => { const i = v.path.indexOf("/"); return i > -1 ? v.path.slice(0, i) : "(this folder)"; };

function renderCats() {
  const counts = {};
  videos.forEach(v => { const c = catOf(v); counts[c] = (counts[c] || 0) + 1; });
  const names = Object.keys(counts).sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
  if (cat !== ALL && !counts[cat]) cat = ALL;
  const box = $("cats");
  box.innerHTML = "";
  const add = (label, key, n) => {
    const b = document.createElement("button");
    b.className = "chip" + (key === cat ? " active" : "");
    b.textContent = label;
    const sm = document.createElement("small");
    sm.textContent = n;
    b.appendChild(sm);
    b.onclick = () => { cat = key; renderCats(); render(); };
    box.appendChild(b);
  };
  add("All", ALL, videos.length);
  names.forEach(n => add(n, n, counts[n]));
}

const url = v => "/v/" + v.path.split("/").map(encodeURIComponent).join("/");
const fmtTime = s => {
  if (!s || isNaN(s)) return "";
  const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), sec = Math.floor(s % 60);
  return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(sec).padStart(2, "0");
};
const fmtSize = b => b > 1e9 ? (b / 1e9).toFixed(1) + " GB" : (b / 1e6).toFixed(1) + " MB";

// Thumbnails are made 3 at a time so big folders don't freeze the page
const queue = []; let active = 0;
function enqueue(job) { queue.push(job); pump(); }
function pump() {
  while (active < 3 && queue.length) {
    active++;
    queue.shift()(() => { active--; pump(); });
  }
}

function makeThumb(v, img, loader, dur) {
  return done => {
    const t = document.createElement("video");
    let finished = false;
    const finish = msg => {
      if (finished) return;
      finished = true;
      if (msg) loader.textContent = msg;
      t.removeAttribute("src"); t.load();
      done();
    };
    const timer = setTimeout(() => finish("No preview"), 10000);
    t.muted = true; t.playsInline = true; t.preload = "metadata";
    t.src = url(v);
    t.addEventListener("loadedmetadata", () => {
      dur.textContent = fmtTime(t.duration);
      dur.style.display = "block";
      t.currentTime = Math.min(1, (t.duration || 4) * 0.25);
    });
    t.addEventListener("seeked", () => {
      try {
        const c = document.createElement("canvas");
        c.width = 320;
        c.height = Math.round(320 * (t.videoHeight || 180) / (t.videoWidth || 320));
        c.getContext("2d").drawImage(t, 0, 0, c.width, c.height);
        img.src = c.toDataURL("image/jpeg", 0.7);
        img.style.display = "block";
        loader.style.display = "none";
        clearTimeout(timer);
        finish();
      } catch (e) { clearTimeout(timer); finish("No preview"); }
    });
    t.addEventListener("error", () => { clearTimeout(timer); finish("No preview"); });
  };
}

function render() {
  const q = $("search").value.toLowerCase();
  const s = $("sort").value;
  shown = videos.filter(v => (cat === ALL || catOf(v) === cat) && v.path.toLowerCase().includes(q));
  shown.sort((a, b) =>
    s === "name" ? a.path.localeCompare(b.path, undefined, { numeric: true }) :
    s === "old" ? a.mtime - b.mtime :
    s === "big" ? b.size - a.size :
    b.mtime - a.mtime);
  count.textContent = shown.length === videos.length ? shown.length + " videos" : shown.length + " / " + videos.length + " videos";

  queue.length = 0;
  if (observer) observer.disconnect();
  observer = new IntersectionObserver(entries => {
    entries.forEach(e => {
      if (e.isIntersecting) {
        observer.unobserve(e.target);
        e.target._start();
      }
    });
  }, { rootMargin: "300px" });

  grid.innerHTML = "";
  if (!shown.length) {
    const d = document.createElement("div");
    d.className = "empty";
    d.textContent = videos.length ? "No matches" : "No videos found in this folder";
    grid.appendChild(d);
    return;
  }

  shown.forEach((v, i) => {
    const slash = v.path.lastIndexOf("/");
    const base = v.path.slice(slash + 1);
    const folder = slash > -1 ? v.path.slice(0, slash) : "";

    const card = document.createElement("div");
    card.className = "card";
    card.title = v.path;
    card.innerHTML = '<div class="thumb"><span class="loader">Loading...</span><img alt=""><span class="duration"></span></div>' +
      '<div class="meta"><div class="name"></div><div class="sub"><span></span><span></span></div></div>';
    card.querySelector(".name").textContent = base;
    const subs = card.querySelectorAll(".sub span");
    subs[0].textContent = folder || "";
    subs[1].textContent = fmtSize(v.size);

    const img = card.querySelector("img");
    const loader = card.querySelector(".loader");
    const dur = card.querySelector(".duration");
    card._start = () => enqueue(makeThumb(v, img, loader, dur));
    card.addEventListener("click", () => openPlayer(i));

    grid.appendChild(card);
    observer.observe(card);
  });
}

function openPlayer(i) {
  if (i < 0 || i >= shown.length) return;
  idx = i;
  player.src = url(shown[i]);
  $("title").textContent = shown[i].path;
  modal.classList.add("active");
}
function closePlayer() {
  modal.classList.remove("active");
  player.pause();
  player.removeAttribute("src");
  player.load();
  idx = -1;
}

$("close").onclick = closePlayer;
$("prev").onclick = () => openPlayer(idx - 1);
$("next").onclick = () => openPlayer(idx + 1);
modal.addEventListener("click", e => { if (e.target === modal) closePlayer(); });
player.addEventListener("ended", () => openPlayer(idx + 1));
document.addEventListener("keydown", e => {
  if (!modal.classList.contains("active")) return;
  if (e.key === "Escape") closePlayer();
  else if (e.key === "ArrowRight" && e.shiftKey) openPlayer(idx + 1);
  else if (e.key === "ArrowLeft" && e.shiftKey) openPlayer(idx - 1);
});
$("search").addEventListener("input", render);
$("sort").addEventListener("change", render);

fetch("/api/videos")
  .then(r => r.json())
  .then(list => { videos = list; renderCats(); render(); })
  .catch(() => { count.textContent = "Could not load the video list"; });
</script>
</body>
</html>
"""


def is_video(path):
    return path.lower().endswith(EXTS)


def scan():
    """Find every video under ROOT (including subfolders). Runs on each page load."""
    out = []
    for d, dirs, files in os.walk(ROOT):
        dirs[:] = [x for x in dirs if not x.startswith(".")]
        for f in files:
            if f.startswith(".") or not is_video(f):
                continue
            p = os.path.join(d, f)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.append({
                "path": os.path.relpath(p, ROOT).replace(os.sep, "/"),
                "size": st.st_size,
                "mtime": st.st_mtime,
            })
    return out


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass  # keep the terminal quiet

    def send_bytes(self, data, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = unquote(self.path.split("?", 1)[0])
        try:
            if path == "/":
                return self.send_bytes(PAGE.encode("utf-8"), "text/html; charset=utf-8")
            if path == "/api/videos":
                return self.send_bytes(json.dumps(scan()).encode("utf-8"), "application/json")
            if path.startswith("/v/"):
                full = os.path.realpath(os.path.join(ROOT, path[3:]))
                if full.startswith(ROOT + os.sep) and os.path.isfile(full) and is_video(full):
                    return self.send_file(full)
            self.send_error(404)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_file(self, path):
        """Serve a file with Range support so seeking works in the player."""
        size = os.path.getsize(path)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        start, end, status = 0, size - 1, 200

        m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if m and size > 0:
            s, e = m.groups()
            if s == "" and e == "":
                m = None
            elif s == "":
                start = max(0, size - int(e))
            else:
                start = int(s)
                if e:
                    end = min(int(e), size - 1)
            if m:
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = 206

        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()

        with open(path, "rb") as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(1 << 16, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return None


def main():
    global ROOT
    ap = argparse.ArgumentParser(description="Video gallery for any folder")
    ap.add_argument("folder", nargs="?", default=".", help="folder with videos (default: current)")
    ap.add_argument("-p", "--port", type=int, default=8000)
    ap.add_argument("--lan", action="store_true", help="let other devices on your network open it")
    ap.add_argument("--open", action="store_true", help="open the browser automatically (desktop only)")
    args = ap.parse_args()

    ROOT = os.path.realpath(args.folder)
    if not os.path.isdir(ROOT):
        raise SystemExit(f"Not a folder: {ROOT}")

    host = "0.0.0.0" if args.lan else "127.0.0.1"
    server = None
    for port in range(args.port, args.port + 20):
        try:
            server = ThreadingHTTPServer((host, port), Handler)
            break
        except OSError:
            continue
    if server is None:
        raise SystemExit("Could not find a free port, try: -p 9000")

    print(f"Serving videos from: {ROOT}")
    print(f"Open:  http://localhost:{port}")
    if args.lan:
        ip = lan_ip()
        if ip:
            print(f"Other devices: http://{ip}:{port}")
    print("Press Ctrl+C to stop.")

    if args.open:
        threading.Thread(target=webbrowser.open, args=(f"http://localhost:{port}",), daemon=True).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
