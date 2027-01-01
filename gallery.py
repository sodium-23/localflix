#!/usr/bin/env python3
"""
Local File Server & Media Browser that works in ANY folder.

Usage:
    python3 gallery.py                     # use the folder you are in
    python3 gallery.py /path/to/folder     # use another folder
    python3 gallery.py -p 9000             # different port
    python3 gallery.py --lan               # also reachable from other devices on your Wi-Fi
    python3 gallery.py --password          # require a generated random password
    python3 gallery.py --password=secret   # require a specific password (or set GALLERY_PASSWORD)
    python3 gallery.py --no-upload         # disable file uploads (browse, stream, download only)
    python3 gallery.py --rw --password     # enable file management (mkdir, rename, move, delete to .trash/)

Then open the address it prints (usually http://localhost:8000).
Only needs Python 3 standard library. Optional: ffmpeg for instant server-side thumbnails.
"""
import argparse
import errno
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import webbrowser
import zipfile
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

# Strict extension filters per tab
VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".ts", ".m2ts")
AUDIO_EXTS = (".ogg", ".mp3", ".wav", ".m4a", ".flac", ".opus", ".aac")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".bmp")
SUB_EXTS = (".vtt", ".srt")

ARCHIVE_EXTS = (".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar")
DOC_EXTS = (".pdf", ".txt", ".md", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".csv", ".epub")
CODE_EXTS = (".py", ".js", ".ts", ".html", ".css", ".json", ".xml", ".yaml", ".yml", ".sh", ".c", ".cpp", ".java", ".rs", ".go")

mimetypes.add_type("video/x-matroska", ".mkv")
mimetypes.add_type("video/mp4", ".m4v")
mimetypes.add_type("video/mp2t", ".ts")
mimetypes.add_type("video/mp2t", ".m2ts")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("image/avif", ".avif")
mimetypes.add_type("audio/flac", ".flac")
mimetypes.add_type("audio/mp4", ".m4a")
mimetypes.add_type("audio/opus", ".opus")
mimetypes.add_type("audio/aac", ".aac")
mimetypes.add_type("text/vtt", ".vtt")
mimetypes.add_type("application/vnd.android.package-archive", ".apk")

ROOT = os.path.realpath(os.getcwd())
ROOT_ID = hashlib.sha1(ROOT.encode("utf-8", "replace")).hexdigest()[:12]
PROGRESS_FILE = ".gallery_progress.json"
PROGRESS_LOCK = threading.Lock()
THUMB_CACHE_REL = os.path.join(".cache", "thumbs")
UPLOAD_CACHE_REL = os.path.join(".cache", "uploads")
UPLOAD_CHUNK_MAX = 16 * 1024 * 1024
UPLOAD_PART_TTL = 24 * 3600
UPLOAD_CLEAN_INTERVAL = 600.0
UPLOAD_CLEAN_LAST = None
UPLOAD_LOCKS_GUARD = threading.Lock()
UPLOAD_PART_LOCKS = {}
DUR_CACHE_REL = os.path.join(".cache", "durations.json")
DUR_CACHE_LOCK = threading.Lock()
DUR_CACHE = {}
DUR_CACHE_ROOT = None
SCAN_CACHE_TTL = 15.0
SCAN_CACHE_LOCK = threading.Lock()
SCAN_CACHE = {}
THUMB_SEM = threading.Semaphore(2)
FFMPEG_BIN = shutil.which("ffmpeg")
FFPROBE_BIN = shutil.which("ffprobe")

BOOKMARK_NAMES = ("DCIM", "Movies", "Recordings", "Download")

PASSWORD = None
UPLOAD_ENABLED = True
READ_WRITE = False
TRASH_REL = ".trash"
SESSION_COOKIE = "gallery_session"
SESSION_KEY = secrets.token_bytes(32)
LOGIN_LOCK = threading.Lock()
WRONG_DELAY = 1.5

LOGIN_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Sign in - Local Files</title>
<style>
  * { box-sizing: border-box; }
  body { font-family: system-ui, -apple-system, sans-serif; background: #000; color: #f3f4f6; margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center; padding: 20px; }
  .box { width: 100%; max-width: 340px; background: #0c0e12; border: 1px solid #22262f; border-radius: 14px; padding: 24px; box-shadow: 0 12px 30px rgba(0,0,0,.65); }
  h1 { font-size: 1.25rem; margin: 0 0 6px; }
  p { color: #8c95a6; font-size: 0.9rem; margin: 0 0 18px; }
  input { width: 100%; background: #000; color: #fff; border: 1px solid #2b303b; border-radius: 9px; padding: 10px 12px; font-size: 1rem; margin-bottom: 12px; outline: none; }
  input:focus { border-color: #4ea1ff; }
  button { width: 100%; background: #4ea1ff; color: #05080d; border: none; border-radius: 9px; padding: 10px 12px; font-size: 0.95rem; font-weight: 600; cursor: pointer; }
  button:hover { background: #6bb2ff; }
  .err { color: #ff6b6b; font-size: 0.85rem; margin: 0 0 12px; }
</style>
</head>
<body>
  <form class="box" method="post" action="/login">
    <h1>Local Files</h1>
    <p>Enter the password to continue.</p>
    __ERROR__
    <input type="password" name="password" placeholder="Password" autocomplete="current-password" required autofocus>
    <button type="submit">Unlock</button>
  </form>
</body>
</html>
"""

PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Local Files</title>
<style>
  :root {
    --bg: #000000;
    --surface: #090a0d;
    --surface-glass: rgba(12, 14, 18, 0.72);
    --popover-glass: rgba(20, 22, 27, 0.78);
    --card: #0e1015;
    --card-hover: #171a22;
    --tile-hover: rgba(255, 255, 255, 0.065);
    --border: #1d2028;
    --border-strong: #2d323e;
    --text: #f3f4f6;
    --muted: #8b93a3;
    --accent: #4ea1ff;
    --accent-soft: rgba(78, 161, 255, 0.16);
    --folder: #f2c94c;
    --green: #22c55e;
    --danger: #ef4444;
    --sidebar-w: 242px;
  }
  * { box-sizing: border-box; }
  html, body { height: 100%; }
  body {
    font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    background: var(--bg);
    color: var(--text);
    margin: 0;
    display: flex;
    overflow: hidden;
  }
  button, input, select { font-family: inherit; color: inherit; }

  /* Sidebar */
  .sidebar {
    width: var(--sidebar-w);
    flex-shrink: 0;
    background: var(--surface);
    border-right: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    height: 100%;
    overflow-y: auto;
    z-index: 40;
    transition: transform .22s ease, background .2s ease;
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 15px 15px 12px;
    border-bottom: 1px solid var(--border);
  }
  .brand-icon {
    width: 32px;
    height: 32px;
    border-radius: 9px;
    background: rgba(242, 201, 76, 0.14);
    color: var(--folder);
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }
  .brand-text { min-width: 0; flex: 1; }
  .brand-title { font-size: .94rem; font-weight: 700; line-height: 1.2; }
  .brand-sub { font-size: .73rem; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

  .nav-group { padding: 13px 10px 6px; }
  .nav-label {
    font-size: .68rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: .07em;
    color: #6b7280;
    padding: 0 10px 7px;
  }
  .nav-item {
    width: 100%;
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 10px;
    border: 1px solid transparent;
    border-radius: 9px;
    background: transparent;
    color: #d1d5db;
    font-size: .87rem;
    cursor: pointer;
    text-align: left;
    transition: background .14s, color .14s, border-color .14s;
    margin-bottom: 2px;
  }
  .nav-item:hover { background: rgba(255,255,255,.06); color: #fff; }
  .nav-item.active { background: rgba(255,255,255,.09); border-color: rgba(255,255,255,.08); color: #fff; font-weight: 600; }
  .nav-item.missing { opacity: .42; }
  .nav-item svg { width: 18px; height: 18px; flex-shrink: 0; }
  .nav-item .nav-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1; }
  .nav-badge {
    font-size: .71rem;
    color: var(--muted);
    background: rgba(255,255,255,.06);
    padding: 1px 7px;
    border-radius: 999px;
  }
  .nav-item.active .nav-badge { background: rgba(78,161,255,.22); color: #bfe0ff; }
  .sidebar-footer {
    margin-top: auto;
    padding: 12px 14px;
    border-top: 1px solid var(--border);
    font-size: .75rem;
    color: var(--muted);
    display: none;
  }
  .sidebar-footer.show { display: block; }
  .disk-bar {
    height: 4px;
    background: #1a1d24;
    border-radius: 99px;
    overflow: hidden;
    margin-top: 6px;
  }
  .disk-fill { height: 100%; background: var(--accent); width: 0%; }

  .sidebar-backdrop {
    display: none;
    position: fixed;
    inset: 0;
    background: rgba(0,0,0,.62);
    z-index: 35;
  }

  /* Main Shell */
  .main-shell {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    height: 100%;
    position: relative;
    background: var(--bg);
  }

  /* Scrollable stage with sticky translucent topbar so content visibly blurs underneath */
  .content {
    flex: 1;
    overflow-y: auto;
    position: relative;
    background: var(--bg);
  }
  .content.dragover::after {
    content: "Drop files here to upload";
    position: fixed;
    inset: 16px;
    border: 2px dashed var(--accent);
    background: rgba(0, 0, 0, 0.82);
    border-radius: 16px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 1.2rem;
    font-weight: 600;
    color: var(--accent);
    z-index: 100;
    pointer-events: none;
  }

  /* Top Bar (sticky inside scroll area so cards scroll underneath the blur) */
  .topbar {
    position: sticky;
    top: 0;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 10px 12px;
    padding: 11px 18px;
    background: #07080b;
    border-bottom: 1px solid var(--border);
    z-index: 25;
    transition: background .2s ease;
  }
  .topbar-left {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
    flex: 1 1 200px;
  }
  .menu-btn {
    display: none;
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 7px 9px;
    cursor: pointer;
    align-items: center;
    justify-content: center;
  }
  .breadcrumbs {
    display: flex;
    align-items: center;
    gap: 3px;
    overflow-x: auto;
    white-space: nowrap;
    scrollbar-width: none;
    font-size: .92rem;
  }
  .breadcrumbs::-webkit-scrollbar { display: none; }
  .crumb {
    background: none;
    border: none;
    color: var(--muted);
    padding: 4px 6px;
    border-radius: 6px;
    cursor: pointer;
    font-size: .9rem;
  }
  .crumb:hover { background: rgba(255,255,255,.08); color: #fff; }
  .crumb.current { color: #fff; font-weight: 600; cursor: default; }
  .crumb.current:hover { background: none; }
  .crumb-sep { color: #4b5563; user-select: none; }

  .topbar-right {
    display: flex;
    align-items: center;
    gap: 7px;
    flex-wrap: wrap;
  }
  .search-wrap {
    position: relative;
    display: flex;
    align-items: center;
  }
  .search-wrap svg {
    position: absolute;
    left: 10px;
    width: 14px;
    height: 14px;
    color: var(--muted);
    pointer-events: none;
  }
  .search-input {
    background: rgba(255,255,255,.04);
    border: 1px solid var(--border);
    border-radius: 9px;
    padding: 6px 10px 6px 30px;
    font-size: .85rem;
    width: 175px;
    outline: none;
  }
  .search-input:focus { border-color: var(--accent); background: rgba(255,255,255,.07); }

  .view-toggle {
    display: inline-flex;
    background: rgba(255,255,255,.04);
    border: 1px solid var(--border);
    border-radius: 9px;
    padding: 2px;
  }
  .view-btn {
    background: transparent;
    border: none;
    color: var(--muted);
    padding: 5px 8px;
    border-radius: 7px;
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .view-btn.active { background: rgba(255,255,255,.12); color: #fff; }
  .view-btn svg { width: 15px; height: 15px; }

  .tool-btn {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: rgba(255,255,255,.04);
    border: 1px solid var(--border);
    border-radius: 9px;
    padding: 6px 10px;
    font-size: .83rem;
    font-weight: 500;
    cursor: pointer;
    white-space: nowrap;
    transition: background .14s, border-color .14s, color .14s;
  }
  .tool-btn:hover { background: rgba(255,255,255,.09); border-color: var(--border-strong); }
  .tool-btn.primary { background: var(--accent); color: #05080d; border-color: var(--accent); font-weight: 600; }
  .tool-btn.primary:hover { background: #6bb2ff; }
  .tool-btn.danger { background: rgba(239,68,68,.16); color: #fca5a5; border-color: rgba(239,68,68,.45); font-weight: 600; }
  .tool-btn.danger:hover { background: rgba(239,68,68,.28); color: #fff; }
  .tool-btn.active { background: var(--accent-soft); border-color: rgba(78,161,255,.55); color: #9bcaff; }
  .tool-btn:disabled { opacity: .45; cursor: not-allowed; }
  .row-act.danger { color: #fca5a5; border-color: rgba(239,68,68,.35); }
  .row-act.danger:hover { background: rgba(239,68,68,.24); color: #fff; }
  .tool-btn svg { width: 15px; height: 15px; }

  /* Custom Frosted Sort Dropdown (MiXplorer style) */
  .menu-wrap { position: relative; }
  .dropdown-menu {
    display: none;
    position: absolute;
    right: 0;
    top: calc(100% + 8px);
    min-width: 196px;
    background: #12141a;
    border: 1px solid rgba(255,255,255,.12);
    border-radius: 12px;
    box-shadow: 0 16px 40px rgba(0,0,0,.72);
    padding: 6px;
    z-index: 65;
  }
  .dropdown-menu.open { display: block; }
  .drop-item {
    width: 100%;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 9px 12px;
    border: none;
    border-radius: 8px;
    background: transparent;
    color: #e5e7eb;
    font-size: .86rem;
    cursor: pointer;
    text-align: left;
  }
  .drop-item:hover { background: rgba(255,255,255,.1); }
  .drop-item.active { color: #fff; font-weight: 600; background: rgba(255,255,255,.07); }
  .drop-sep { height: 1px; background: rgba(255,255,255,.09); margin: 4px 6px; }
  .drop-check { color: var(--accent); font-size: .9rem; }

  .tasks-wrap { position: relative; }
  .badge-dot {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-width: 18px;
    height: 18px;
    padding: 0 5px;
    border-radius: 999px;
    background: rgba(255,255,255,.1);
    color: var(--muted);
    font-size: .71rem;
    font-weight: 700;
  }
  .badge-dot.busy { background: var(--accent); color: #05080d; }
  .tasks-popover {
    display: none;
    position: absolute;
    right: 0;
    top: calc(100% + 8px);
    width: 310px;
    max-width: calc(100vw - 24px);
    background: #12141a;
    border: 1px solid rgba(255,255,255,.12);
    border-radius: 12px;
    box-shadow: 0 16px 40px rgba(0,0,0,.72);
    padding: 12px;
    z-index: 65;
  }
  .tasks-popover.open { display: block; }
  .tasks-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: .84rem;
    font-weight: 600;
    margin-bottom: 10px;
  }
  .task-row {
    background: rgba(255,255,255,.04);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 8px 10px;
    margin-bottom: 8px;
    font-size: .8rem;
  }
  .task-row:last-child { margin-bottom: 0; }
  .task-top { display: flex; justify-content: space-between; gap: 8px; margin-bottom: 5px; }
  .task-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .task-status { color: var(--muted); white-space: nowrap; font-size: .75rem; }
  .task-bar { height: 4px; background: #20242e; border-radius: 99px; overflow: hidden; }
  .task-fill { height: 100%; background: var(--accent); width: 0%; transition: width .15s; }
  .task-fill.done { background: var(--green); }
  .task-fill.paused { background: #f59e0b; }
  .task-fill.err { background: var(--danger); }
  .task-foot { display: flex; align-items: center; justify-content: space-between; gap: 6px; margin-top: 6px; font-size: .73rem; color: var(--muted); }
  .task-btns { display: inline-flex; gap: 5px; margin-left: auto; }

  /* Selection Bar */
  .select-bar {
    position: sticky;
    top: 56px;
    display: none;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
    padding: 9px 18px;
    background: #101b2c;
    border-bottom: 1px solid #243c5e;
    font-size: .85rem;
    z-index: 22;
  }
  .select-bar.active { display: flex; }
  .select-count { font-weight: 600; margin-right: auto; }

  /* Frosted Blur Mode (toggled via body.blur-on) */
  body.blur-on .topbar {
    background: var(--surface-glass);
    backdrop-filter: blur(18px) saturate(150%);
    -webkit-backdrop-filter: blur(18px) saturate(150%);
  }
  body.blur-on .select-bar {
    background: rgba(16, 28, 46, 0.78);
    backdrop-filter: blur(16px) saturate(140%);
    -webkit-backdrop-filter: blur(16px) saturate(140%);
  }
  body.blur-on .dropdown-menu,
  body.blur-on .tasks-popover {
    background: rgba(14, 16, 22, 0.92);
    backdrop-filter: blur(20px) saturate(160%);
    -webkit-backdrop-filter: blur(20px) saturate(160%);
  }
  body.blur-on .modal {
    background: rgba(0, 0, 0, 0.78);
    backdrop-filter: blur(20px) saturate(130%);
    -webkit-backdrop-filter: blur(20px) saturate(130%);
  }
  body.blur-on .sidebar-backdrop {
    background: rgba(0, 0, 0, 0.48);
    backdrop-filter: blur(6px);
    -webkit-backdrop-filter: blur(6px);
  }
  body.blur-on .toast {
    background: rgba(24, 28, 36, 0.8);
    backdrop-filter: blur(14px);
    -webkit-backdrop-filter: blur(14px);
  }

  /* Inner Content Area */
  .stage {
    padding: 16px 20px 28px;
  }
  .status-line {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 10px;
    margin-bottom: 14px;
    font-size: .82rem;
    color: var(--muted);
  }
  .status-left {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }
  .group-toggle {
    display: none;
    background: rgba(255,255,255,.04);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 2px;
  }
  .group-toggle.show { display: inline-flex; }
  .grp-btn {
    background: transparent;
    border: none;
    color: var(--muted);
    padding: 3px 10px;
    border-radius: 6px;
    font-size: .76rem;
    font-weight: 500;
    cursor: pointer;
  }
  .grp-btn.active { background: rgba(255,255,255,.12); color: #fff; font-weight: 600; }
  .playlist-actions {
    display: none;
    align-items: center;
    gap: 6px;
  }
  .playlist-actions.show { display: inline-flex; }
  .pl-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    background: rgba(255,255,255,.04);
    border: 1px solid var(--border);
    border-radius: 8px;
    color: #d1d5db;
    padding: 4px 9px;
    font-size: .76rem;
    font-weight: 500;
    cursor: pointer;
    text-decoration: none;
    white-space: nowrap;
    transition: background .14s, border-color .14s, color .14s;
  }
  .pl-btn:hover { background: rgba(255,255,255,.1); border-color: var(--border-strong); color: #fff; }

  .notice {
    background: rgba(78,161,255,.1);
    border: 1px solid rgba(78,161,255,.3);
    color: #cde4ff;
    padding: 10px 14px;
    border-radius: 10px;
    margin-bottom: 16px;
    font-size: .86rem;
    display: none;
  }
  .notice.show { display: block; }

  /* Continue Watching */
  .continue-wrap {
    display: none;
    margin-bottom: 22px;
    padding-bottom: 16px;
    border-bottom: 1px solid var(--border);
  }
  .continue-wrap.active { display: block; }
  .section-title { font-size: .92rem; font-weight: 600; color: #e5e7eb; margin: 0 0 12px; }
  .sub-section-title {
    font-size: .75rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: .06em;
    color: #6b7280;
    margin: 18px 0 10px;
  }
  .continue-row {
    display: flex;
    gap: 14px;
    overflow-x: auto;
    padding-bottom: 6px;
    -webkit-overflow-scrolling: touch;
  }
  .continue-row .card { flex: 0 0 220px; }

  /* MiXplorer-style Compact Icon Grid (Folders & General Files) */
  .icon-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(126px, 1fr));
    gap: 8px 10px;
  }
  .icon-tile {
    position: relative;
    display: flex;
    flex-direction: column;
    align-items: center;
    text-align: center;
    padding: 14px 8px 11px;
    border-radius: 11px;
    border: 1px solid transparent;
    background: transparent;
    cursor: pointer;
    transition: background .14s ease, border-color .14s ease, transform .14s ease;
    user-select: none;
  }
  .icon-tile:hover {
    background: var(--tile-hover);
    border-color: rgba(255,255,255,.11);
  }
  .icon-tile.selected {
    background: rgba(78, 161, 255, 0.13);
    border-color: rgba(78, 161, 255, 0.6);
  }
  .icon-art {
    width: 56px;
    height: 52px;
    display: flex;
    align-items: center;
    justify-content: center;
    margin-bottom: 8px;
  }
  .icon-name {
    font-size: .83rem;
    font-weight: 500;
    line-height: 1.28;
    color: #f3f4f6;
    width: 100%;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
    word-break: break-word;
  }
  .icon-sub {
    margin-top: 3px;
    font-size: .73rem;
    color: var(--muted);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    max-width: 100%;
  }
  .icon-loc {
    margin-top: 2px;
    font-size: .68rem;
    color: #5e6675;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    max-width: 100%;
  }

  /* Media Thumbnail Grid (Videos & Images) */
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(208px, 1fr));
    gap: 14px;
  }
  .card {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 11px;
    overflow: hidden;
    cursor: pointer;
    transition: transform .16s ease, border-color .16s ease, box-shadow .16s ease, background .16s ease;
    display: flex;
    flex-direction: column;
    position: relative;
  }
  .card:hover { transform: translateY(-2px); border-color: var(--border-strong); background: var(--card-hover); box-shadow: 0 10px 24px rgba(0,0,0,.55); }
  .card.selected { border-color: var(--accent); box-shadow: 0 0 0 2px rgba(78,161,255,.35); }
  .card.back-card {
    background: rgba(255,255,255,.025);
    border-style: dashed;
    border-color: #272b35;
    justify-content: center;
    align-items: center;
    min-height: 150px;
    text-align: center;
    padding: 16px;
  }
  .card.back-card:hover { background: var(--tile-hover); border-style: solid; border-color: rgba(255,255,255,.2); }

  .thumb {
    position: relative;
    width: 100%;
    aspect-ratio: 16 / 9;
    background: #050608;
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: hidden;
  }
  .thumb img { width: 100%; height: 100%; object-fit: cover; display: none; }
  .card.watched .thumb img { opacity: .62; }
  .loader { font-size: .76rem; color: #5b6373; }
  .duration {
    position: absolute;
    bottom: 7px;
    right: 7px;
    background: rgba(0,0,0,.84);
    color: #fff;
    padding: 2px 6px;
    border-radius: 5px;
    font-size: .72rem;
    font-weight: 600;
    display: none;
  }
  .prog-track {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    height: 4px;
    background: rgba(255,255,255,.2);
    display: none;
  }
  .prog-fill { height: 100%; background: var(--accent); width: 0%; }

  /* Card / Tile Checkbox: hidden until hover or Select mode active */
  .card-check {
    position: absolute;
    top: 7px;
    left: 7px;
    width: 23px;
    height: 23px;
    border-radius: 6px;
    background: rgba(0, 0, 0, 0.78);
    border: 1.5px solid rgba(255,255,255,.45);
    display: flex;
    align-items: center;
    justify-content: center;
    opacity: 0;
    transition: opacity .14s, background .14s, border-color .14s;
    z-index: 4;
    cursor: pointer;
    padding: 0;
  }
  .card:hover .card-check,
  .icon-tile:hover .card-check,
  body.select-mode .card-check,
  .card.selected .card-check,
  .icon-tile.selected .card-check { opacity: 1; }
  .card.selected .card-check,
  .icon-tile.selected .card-check { background: var(--accent); border-color: var(--accent); color: #05080d; }
  .card-check svg { width: 14px; height: 14px; display: none; }
  .card.selected .card-check svg,
  .icon-tile.selected .card-check svg { display: block; }

  .watch-btn {
    position: absolute;
    top: 7px;
    right: 7px;
    background: rgba(0,0,0,.76);
    color: #d1d5db;
    border: 1px solid rgba(255,255,255,.22);
    border-radius: 999px;
    padding: 2px 8px;
    font-size: .7rem;
    cursor: pointer;
    opacity: .85;
    z-index: 3;
  }
  .watch-btn:hover { opacity: 1; background: rgba(0,0,0,.95); }
  .card.watched .watch-btn { background: #1f7a3e; border-color: #2ea043; color: #fff; opacity: 1; }

  .dismiss-btn {
    position: absolute;
    top: 7px;
    right: 7px;
    background: rgba(0,0,0,.76);
    color: #e5e7eb;
    border: 1px solid rgba(255,255,255,.22);
    border-radius: 50%;
    width: 24px;
    height: 24px;
    line-height: 20px;
    text-align: center;
    font-size: .85rem;
    cursor: pointer;
    padding: 0;
    z-index: 3;
  }
  .dismiss-btn:hover { background: rgba(220,38,38,.92); color: #fff; }
  .continue-row .watch-btn { right: 36px; }

  .link-btn {
    position: absolute;
    bottom: 7px;
    left: 7px;
    width: 26px;
    height: 26px;
    border-radius: 7px;
    background: rgba(0, 0, 0, 0.78);
    color: #d1d5db;
    border: 1px solid rgba(255,255,255,.22);
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    opacity: 0;
    transition: opacity .14s, background .14s, color .14s;
    z-index: 4;
    padding: 0;
  }
  .card:hover .link-btn,
  .icon-tile:hover .link-btn,
  .link-btn:focus-visible { opacity: 1; }
  .link-btn:hover { background: var(--accent); border-color: var(--accent); color: #05080d; }
  .icon-tile .link-btn { top: 7px; right: 7px; bottom: auto; left: auto; width: 24px; height: 24px; }
  .sub-badge { color: #86efac; font-size: .78rem; }
  @media (hover: none) {
    .card .link-btn { opacity: .82; }
  }

  .meta { padding: 10px 11px; display: flex; flex-direction: column; gap: 6px; flex: 1; }
  .name {
    font-size: .84rem;
    font-weight: 500;
    line-height: 1.3;
    color: #f3f4f6;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
    overflow-wrap: anywhere;
  }
  .sub {
    margin-top: auto;
    color: var(--muted);
    font-size: .74rem;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
  }
  .sub-left { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
  .size-tag { white-space: nowrap; flex-shrink: 0; }

  /* List View */
  .list-table {
    width: 100%;
    border-collapse: collapse;
    background: #08090c;
    border: 1px solid var(--border);
    border-radius: 12px;
    overflow: hidden;
    font-size: .87rem;
  }
  .list-table thead th {
    text-align: left;
    padding: 10px 12px;
    color: var(--muted);
    font-size: .72rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: .05em;
    border-bottom: 1px solid var(--border);
    background: rgba(255,255,255,.02);
    white-space: nowrap;
  }
  .list-row {
    border-bottom: 1px solid rgba(255,255,255,.045);
    cursor: pointer;
    transition: background .12s;
  }
  .list-row:last-child { border-bottom: none; }
  .list-row:hover { background: rgba(255,255,255,.06); }
  .list-row.selected { background: rgba(78,161,255,.12); }
  .list-row td { padding: 8px 12px; vertical-align: middle; }
  .col-check { width: 34px; text-align: center; }
  .col-icon { width: 40px; }
  .list-icon {
    width: 30px;
    height: 30px;
    border-radius: 7px;
    background: rgba(255,255,255,.04);
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .list-icon svg { width: 20px; height: 20px; }
  .list-name-wrap { display: flex; flex-direction: column; min-width: 0; max-width: 44vw; }
  .list-name { font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .list-sub { font-size: .73rem; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .col-type { color: var(--muted); text-transform: uppercase; font-size: .75rem; white-space: nowrap; }
  .col-size { white-space: nowrap; color: #d1d5db; font-variant-numeric: tabular-nums; }
  .col-date { white-space: nowrap; color: var(--muted); font-size: .79rem; }
  .col-actions { white-space: nowrap; text-align: right; }
  .row-act {
    background: rgba(255,255,255,.05);
    border: 1px solid var(--border);
    color: #d1d5db;
    border-radius: 7px;
    padding: 4px 8px;
    font-size: .75rem;
    cursor: pointer;
    text-decoration: none;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    margin-left: 4px;
  }
  .row-act:hover { background: rgba(255,255,255,.12); color: #fff; }
  .row-act.watched { background: #1f7a3e; border-color: #2ea043; color: #fff; }
  .row-checkbox { width: 16px; height: 16px; accent-color: var(--accent); cursor: pointer; }

  .empty {
    color: var(--muted);
    padding: 56px 16px;
    text-align: center;
    font-size: .95rem;
  }

  /* Modal Viewer */
  .modal {
    display: none;
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.96);
    flex-direction: column;
    align-items: center;
    justify-content: center;
    z-index: 1000;
    padding: 16px;
  }
  .modal.active { display: flex; }
  .modal video, .modal img.preview-img {
    max-width: 94vw;
    max-height: 76vh;
    border-radius: 10px;
    background: #000;
    display: none;
  }
  .audio-stage {
    display: none;
    flex-direction: column;
    align-items: center;
    gap: 18px;
    background: #0e1015;
    border: 1px solid var(--border-strong);
    border-radius: 16px;
    padding: 28px 24px;
    width: min(440px, 92vw);
  }
  .audio-art {
    width: 86px;
    height: 86px;
    border-radius: 20px;
    background: rgba(192, 132, 252, 0.14);
    color: #c084fc;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .audio-stage audio { width: 100%; }
  .modal-bar {
    margin-top: 14px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: center;
    gap: 8px 14px;
    max-width: 94vw;
  }
  .title {
    color: #e5e7eb;
    font-size: .9rem;
    max-width: 65vw;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .modal-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; justify-content: center; }
  .resume-note { color: var(--accent); font-size: .8rem; }
  .pill-btn {
    background: #171a22;
    color: #f3f4f6;
    border: 1px solid var(--border-strong);
    border-radius: 999px;
    padding: 5px 12px;
    font-size: .8rem;
    cursor: pointer;
    text-decoration: none;
  }
  .pill-btn:hover { background: #232834; }
  .pill-btn.active { background: #1f7a3e; border-color: #2ea043; color: #fff; }
  .close, .nav {
    position: absolute;
    color: #fff;
    cursor: pointer;
    background: rgba(255,255,255,.08);
    border: 1px solid rgba(255,255,255,.12);
    border-radius: 50%;
    width: 44px;
    height: 44px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 1.8rem;
  }
  .close:hover, .nav:hover { background: rgba(255,255,255,.18); }
  .close { top: 14px; right: 16px; }
  .nav.prev { left: 12px; top: 50%; transform: translateY(-50%); }
  .nav.next { right: 12px; top: 50%; transform: translateY(-50%); }

  .toast {
    position: fixed;
    bottom: 20px;
    left: 50%;
    transform: translateX(-50%) translateY(20px);
    background: #171a22;
    border: 1px solid var(--border-strong);
    color: #fff;
    padding: 9px 16px;
    border-radius: 999px;
    font-size: .84rem;
    opacity: 0;
    pointer-events: none;
    transition: opacity .2s, transform .2s;
    z-index: 1200;
  }
  .toast.show { opacity: 1; transform: translateX(-50%) translateY(0); }

  /* Frosted Action Dialogs (New Folder, Rename, Delete Confirm, Move Picker) */
  .dlg-backdrop {
    display: none;
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.72);
    align-items: center;
    justify-content: center;
    padding: 16px;
    z-index: 1100;
  }
  .dlg-backdrop.open { display: flex; }
  body.blur-on .dlg-backdrop {
    background: rgba(0, 0, 0, 0.56);
    backdrop-filter: blur(8px);
    -webkit-backdrop-filter: blur(8px);
  }
  .dlg-box {
    width: 100%;
    max-width: 420px;
    background: #101218;
    border: 1px solid rgba(255,255,255,.14);
    border-radius: 14px;
    box-shadow: 0 20px 50px rgba(0,0,0,.78);
    padding: 18px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  body.blur-on .dlg-box {
    background: rgba(16, 18, 24, 0.92);
    backdrop-filter: blur(22px) saturate(150%);
    -webkit-backdrop-filter: blur(22px) saturate(150%);
  }
  .dlg-title { font-size: 1rem; font-weight: 700; margin: 0; }
  .dlg-desc { font-size: .84rem; color: var(--muted); margin: 0; line-height: 1.4; }
  .dlg-input {
    width: 100%;
    background: #050608;
    color: #fff;
    border: 1px solid var(--border-strong);
    border-radius: 9px;
    padding: 9px 12px;
    font-size: .92rem;
    outline: none;
  }
  .dlg-input:focus { border-color: var(--accent); }
  .dlg-list {
    max-height: 240px;
    overflow-y: auto;
    border: 1px solid var(--border);
    border-radius: 10px;
    background: #07080b;
    padding: 4px;
  }
  .dlg-dir-row {
    width: 100%;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 10px;
    border: 1px solid transparent;
    border-radius: 7px;
    background: transparent;
    color: #e5e7eb;
    font-size: .84rem;
    text-align: left;
    cursor: pointer;
  }
  .dlg-dir-row:hover { background: rgba(255,255,255,.07); }
  .dlg-dir-row.selected { background: var(--accent-soft); border-color: rgba(78,161,255,.5); color: #fff; font-weight: 600; }
  .dlg-dir-row:disabled { opacity: .35; cursor: not-allowed; }
  .dlg-dir-path { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1; }
  .dlg-items-preview {
    max-height: 120px;
    overflow-y: auto;
    background: #07080b;
    border: 1px solid var(--border);
    border-radius: 9px;
    padding: 8px 10px;
    font-size: .8rem;
    color: #d1d5db;
    line-height: 1.45;
  }
  .dlg-actions {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    margin-top: 4px;
  }

  /* Mobile */
  @media (max-width: 860px) {
    .menu-btn { display: inline-flex; }
    .sidebar {
      position: fixed;
      top: 0;
      left: 0;
      bottom: 0;
      transform: translateX(-100%);
    }
    body.blur-on .sidebar {
      background: rgba(10, 12, 16, 0.82);
      backdrop-filter: blur(20px) saturate(150%);
      -webkit-backdrop-filter: blur(20px) saturate(150%);
    }
    .sidebar.open { transform: translateX(0); }
    .sidebar-backdrop.open { display: block; }
    .topbar { padding: 10px 12px; }
    .stage { padding: 12px 12px 24px; }
    .search-input { width: 130px; }
    .icon-grid { grid-template-columns: repeat(auto-fill, minmax(98px, 1fr)); gap: 6px; }
    .grid { grid-template-columns: repeat(auto-fill, minmax(154px, 1fr)); gap: 11px; }
    .col-type, .col-date { display: none; }
    .list-name-wrap { max-width: 46vw; }
    .tool-label { display: none; }
  }
</style>
</head>
<body class="blur-on">
  <div class="sidebar-backdrop" id="backdrop"></div>
  <aside class="sidebar" id="sidebar">
    <div class="brand">
      <div class="brand-icon">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M3 6a2 2 0 0 1 2-2h4.6a2 2 0 0 1 1.4.58L12.4 6H19a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6z"/></svg>
      </div>
      <div class="brand-text">
        <div class="brand-title">Local Files</div>
        <div class="brand-sub" id="rootName">Loading...</div>
      </div>
    </div>

    <div class="nav-group">
      <div class="nav-label">Quick Access</div>
      <button class="nav-item active" data-tab="home" type="button">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V20h14V9.5"/></svg>
        <span class="nav-name">Home</span>
      </button>
      <button class="nav-item" data-tab="videos" type="button">
        <svg viewBox="0 0 24 24" fill="none" stroke="#4ea1ff" stroke-width="2"><rect x="2" y="5" width="15" height="14" rx="2"/><path d="m17 10 5-3v10l-5-3z"/></svg>
        <span class="nav-name">Videos</span>
        <span class="nav-badge" id="badge-videos"></span>
      </button>
      <button class="nav-item" data-tab="images" type="button">
        <svg viewBox="0 0 24 24" fill="none" stroke="#34d399" stroke-width="2"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9.5" r="1.5"/><path d="m21 15-5-5L5 20"/></svg>
        <span class="nav-name">Images</span>
        <span class="nav-badge" id="badge-images"></span>
      </button>
      <button class="nav-item" data-tab="audio" type="button">
        <svg viewBox="0 0 24 24" fill="none" stroke="#c084fc" stroke-width="2"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>
        <span class="nav-name">Audio</span>
        <span class="nav-badge" id="badge-audio"></span>
      </button>
      <button class="nav-item" data-tab="downloads" type="button">
        <svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2"><path d="M12 3v12"/><path d="m7 10 5 5 5-5"/><path d="M5 20h14"/></svg>
        <span class="nav-name">Downloads</span>
        <span class="nav-badge" id="badge-downloads"></span>
      </button>
    </div>

    <div class="nav-group">
      <div class="nav-label">Storage Bookmarks</div>
      <div id="bookmarks"></div>
    </div>

    <div class="sidebar-footer" id="diskBox">
      <div id="diskText"></div>
      <div class="disk-bar"><div class="disk-fill" id="diskFill"></div></div>
    </div>
  </aside>

  <div class="main-shell">
    <main class="content" id="content">
      <header class="topbar">
        <div class="topbar-left">
          <button class="menu-btn" id="menuBtn" type="button" title="Menu">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 6h16M4 12h16M4 18h16"/></svg>
          </button>
          <nav class="breadcrumbs" id="breadcrumbs"></nav>
        </div>

        <div class="topbar-right">
          <div class="search-wrap">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/></svg>
            <input class="search-input" id="search" type="search" placeholder="Type to filter">
          </div>

          <div class="menu-wrap">
            <button class="tool-btn" id="sortBtn" type="button" title="Sort">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M7 4v16M7 4l-3 3M7 4l3 3M17 20V4M17 20l-3-3M17 20l3-3"/></svg>
              <span class="tool-label" id="sortLabel">Newest</span>
            </button>
            <div class="dropdown-menu" id="sortMenu">
              <button class="drop-item" data-sort="name" type="button"><span>Name (A - Z)</span><span class="drop-check"></span></button>
              <button class="drop-item" data-sort="name_desc" type="button"><span>Name (Z - A)</span><span class="drop-check"></span></button>
              <div class="drop-sep"></div>
              <button class="drop-item" data-sort="big" type="button"><span>Size (Larger)</span><span class="drop-check"></span></button>
              <button class="drop-item" data-sort="small" type="button"><span>Size (Smaller)</span><span class="drop-check"></span></button>
              <div class="drop-sep"></div>
              <button class="drop-item" data-sort="new" type="button"><span>Date (Newer)</span><span class="drop-check"></span></button>
              <button class="drop-item" data-sort="old" type="button"><span>Date (Older)</span><span class="drop-check"></span></button>
            </div>
          </div>

          <div class="view-toggle" role="group" aria-label="View mode">
            <button class="view-btn active" id="gridBtn" type="button" title="Grid view">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>
            </button>
            <button class="view-btn" id="listBtn" type="button" title="List view">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/></svg>
            </button>
          </div>

          <button class="tool-btn" id="refreshBtn" type="button" title="Refresh folder & counts">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/></svg>
          </button>

          <button class="tool-btn active" id="blurBtn" type="button" title="Toggle frosted glass blur">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2.69l5.66 5.66a8 8 0 1 1-11.31 0z"/></svg>
            <span class="tool-label">Blur</span>
          </button>

          <button class="tool-btn" id="selectModeBtn" type="button" title="Toggle select mode">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="18" height="18" rx="3"/><path d="m9 12 2 2 4-4"/></svg>
            <span class="tool-label">Select</span>
          </button>

          <button class="tool-btn" id="newFolderBtn" type="button" title="Create new folder" style="display:none">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6a2 2 0 0 1 2-2h4.6a2 2 0 0 1 1.4.58L12.4 6H19a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6z"/><path d="M12 10v6M9 13h6"/></svg>
            <span class="tool-label">New folder</span>
          </button>

          <button class="tool-btn primary" id="uploadBtn" type="button" title="Upload files to current folder">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 16V4"/><path d="m7 9 5-5 5 5"/><path d="M5 20h14"/></svg>
            <span class="tool-label">Upload</span>
          </button>
          <input id="uploadInput" type="file" multiple hidden>

          <div class="tasks-wrap">
            <button class="tool-btn" id="tasksBtn" type="button" title="Queue & Tasks">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 6v6l4 2"/><circle cx="12" cy="12" r="9"/></svg>
              <span class="tool-label">Tasks</span>
              <span class="badge-dot" id="tasksBadge">0</span>
            </button>
            <div class="tasks-popover" id="tasksPopover">
              <div class="tasks-head">
                <span>Queue &amp; Tasks</span>
                <button class="row-act" id="clearTasksBtn" type="button">Clear done</button>
              </div>
              <div id="tasksList"><div class="task-status">No active tasks</div></div>
            </div>
          </div>
        </div>
      </header>

      <div class="select-bar" id="selectBar">
        <span class="select-count" id="selectCount">0 selected</span>
        <button class="tool-btn" id="selectAllBtn" type="button">Select all</button>
        <button class="tool-btn primary" id="zipDownloadBtn" type="button">Download ZIP</button>
        <button class="tool-btn" id="bulkWatchBtn" type="button">Mark watched</button>
        <button class="tool-btn" id="bulkRenameBtn" type="button" style="display:none">Rename</button>
        <button class="tool-btn" id="bulkMoveBtn" type="button" style="display:none">Move</button>
        <button class="tool-btn danger" id="bulkDeleteBtn" type="button" style="display:none">Delete</button>
        <button class="tool-btn" id="cancelSelectBtn" type="button">Done</button>
      </div>

      <div class="stage">
        <div class="notice" id="notice"></div>
        <div class="status-line">
          <div class="status-left">
            <span id="count">Loading...</span>
            <div class="group-toggle" id="groupToggle">
              <button class="grp-btn active" id="grpFoldersBtn" type="button">Folders</button>
              <button class="grp-btn" id="grpAllBtn" type="button">All</button>
            </div>
            <div class="playlist-actions" id="playlistActions">
              <a class="pl-btn" id="m3uDownloadBtn" download>M3U ↓</a>
              <button class="pl-btn" id="m3uCopyBtn" type="button">Copy M3U</button>
            </div>
          </div>
          <span id="thumbEngine"></span>
        </div>

        <div class="continue-wrap" id="continueWrap">
          <h2 class="section-title">Continue watching</h2>
          <div class="continue-row" id="continueRow"></div>
        </div>

        <div id="itemsHost"></div>
      </div>
    </main>
  </div>

  <div class="modal" id="modal">
    <button class="close" id="close" type="button">&times;</button>
    <button class="nav prev" id="prev" type="button">&#8249;</button>
    <button class="nav next" id="next" type="button">&#8250;</button>

    <video id="player" controls autoplay playsinline></video>
    <img id="imgViewer" class="preview-img" alt="">
    <div class="audio-stage" id="audioStage">
      <div class="audio-art">
        <svg viewBox="0 0 24 24" width="42" height="42" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>
      </div>
      <audio id="audioPlayer" controls autoplay></audio>
    </div>

    <div class="modal-bar">
      <div class="title" id="title"></div>
      <div class="modal-actions">
        <span class="resume-note" id="resumeNote"></span>
        <span class="sub-badge" id="subNote"></span>
        <button class="pill-btn" id="restartBtn" type="button">Restart</button>
        <button class="pill-btn" id="watchToggleBtn" type="button">Mark watched</button>
        <button class="pill-btn" id="modalCopyBtn" type="button">Copy link</button>
        <a class="pill-btn" id="modalDownloadBtn" download>Download</a>
      </div>
    </div>
  </div>

  <div class="dlg-backdrop" id="actionDlg">
    <form class="dlg-box" id="actionDlgForm">
      <h3 class="dlg-title" id="actionDlgTitle"></h3>
      <p class="dlg-desc" id="actionDlgDesc"></p>
      <input class="dlg-input" id="actionDlgInput" type="text" autocomplete="off">
      <div class="dlg-items-preview" id="actionDlgList" style="display:none"></div>
      <div class="dlg-actions">
        <button class="tool-btn" id="actionDlgCancel" type="button">Cancel</button>
        <button class="tool-btn primary" id="actionDlgOk" type="submit">Confirm</button>
      </div>
    </form>
  </div>

  <div class="dlg-backdrop" id="moveDlg">
    <div class="dlg-box">
      <h3 class="dlg-title" id="moveDlgTitle">Move to folder</h3>
      <p class="dlg-desc" id="moveDlgDesc"></p>
      <input class="dlg-input" id="moveDlgFilter" type="search" placeholder="Filter folders...">
      <div class="dlg-list" id="moveDlgList"></div>
      <div class="dlg-actions">
        <button class="tool-btn" id="moveDlgCancel" type="button">Cancel</button>
        <button class="tool-btn primary" id="moveDlgOk" type="button">Move here</button>
      </div>
    </div>
  </div>

  <div class="toast" id="toast"></div>

<script>
const $ = id => document.getElementById(id);
const itemsHost = $("itemsHost"), count = $("count"), modal = $("modal");
const player = $("player"), imgViewer = $("imgViewer"), audioStage = $("audioStage"), audioPlayer = $("audioPlayer");
const continueWrap = $("continueWrap"), continueRow = $("continueRow");

let serverInfo = { root_id: "local", root_name: "Home", has_ffmpeg: false, bookmarks: [], counts: {}, disk: null, upload: true, read_write: false };
let tabPlaylistToken = "";
let folderPlaylistTokens = {};
let mode = "browse"; // "browse" | "videos" | "images" | "audio" | "downloads"
let currentDir = "";
let mediaFolder = null; // null = folder list view inside videos/images/audio; string = drilled into folder
let mediaGroupByFolder = true;

let viewMode = "grid"; // "grid" | "list"
let userPickedView = false;
let sortBy = "new";

let rawItems = [];
let shown = [];
let allVideos = [];
let previewList = [];
let idx = -1;
let observer = null;

let rootId = "local";
let progress = {};
let currentVideo = null, playerReady = false, pendingSeek = 0, lastSaveAt = 0;

let selectMode = false;
const selectedPaths = new Set();
const thumbCache = new Map();
const tasks = [];
let taskSeq = 1;

const isMediaTab = () => mode === "videos" || mode === "images" || mode === "audio";
const fileUrl = (path, dl, token) => {
  const base = "/f/" + path.split("/").map(encodeURIComponent).join("/");
  const params = [];
  if (dl) params.push("download=1");
  if (token) params.push("token=" + encodeURIComponent(token));
  return params.length ? base + "?" + params.join("&") : base;
};
const thumbUrl = path => "/api/thumb?path=" + encodeURIComponent(path);
const subUrl = (path, token) => "/api/sub?path=" + encodeURIComponent(path) + (token ? "&token=" + encodeURIComponent(token) : "");
const LINK_ICON_SVG = '<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>';
const CLIENT_THUMB_EXTS = new Set([".mp4", ".webm", ".mov", ".m4v"]);
const CLIENT_THUMB_MAX_BYTES = 300 * 1024 * 1024;
let currentModalItem = null;

function copyTextFallback(text) {
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.cssText = "position:fixed;left:-9999px;top:0;opacity:0;";
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return ok;
  } catch (e) {
    return false;
  }
}

function copyTextWithToast(text, msg) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text)
      .then(() => showToast(msg))
      .catch(() => showToast(copyTextFallback(text) ? msg : text));
  } else {
    showToast(copyTextFallback(text) ? msg : text);
  }
}

function copyItemLink(item) {
  if (!item || !item.path) return;
  const fullUrl = location.origin + fileUrl(item.path, false, item.token);
  const msg = item.token ? "Signed stream link copied" : "Link copied";
  copyTextWithToast(fullUrl, msg);
}

function currentPlaylistUrl(asDownload) {
  if (mode !== "videos" && mode !== "audio") return "";
  const scopedDir = (mediaGroupByFolder && mediaFolder !== null) ? mediaFolder : null;
  const params = ["tab=" + encodeURIComponent(mode)];
  if (scopedDir !== null) params.push("dir=" + encodeURIComponent(scopedDir));
  if (sortBy) params.push("sort=" + encodeURIComponent(sortBy));
  if (asDownload) params.push("download=1");
  const tok = scopedDir !== null
    ? (folderPlaylistTokens[scopedDir] || "")
    : tabPlaylistToken;
  if (tok) params.push("token=" + encodeURIComponent(tok));
  return "/api/playlist?" + params.join("&");
}

function updatePlaylistUI() {
  const box = $("playlistActions");
  const eligible = (mode === "videos" || mode === "audio") && rawItems.length > 0;
  if (!eligible) {
    box.classList.remove("show");
    return;
  }
  const scopedDir = (mediaGroupByFolder && mediaFolder !== null) ? mediaFolder : null;
  const scopeLabel = scopedDir !== null ? folderLabel(scopedDir) : mode;
  const dlBtn = $("m3uDownloadBtn");
  dlBtn.href = currentPlaylistUrl(true);
  dlBtn.download = scopeLabel.replace(/[^a-zA-Z0-9._-]+/g, "_") + ".m3u";
  dlBtn.title = "Download M3U playlist for " + scopeLabel;
  $("m3uCopyBtn").title = "Copy M3U stream link for " + scopeLabel + " (paste in VLC / mpv)";
  box.classList.add("show");
}

const SORT_LABELS = {
  name: "Name (A - Z)",
  name_desc: "Name (Z - A)",
  big: "Size (Larger)",
  small: "Size (Smaller)",
  new: "Date (Newer)",
  old: "Date (Older)"
};

const fmtTime = s => {
  if (!s || isNaN(s)) return "";
  const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), sec = Math.floor(s % 60);
  return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(sec).padStart(2, "0");
};
const fmtSize = b => {
  if (b == null) return "";
  if (b >= 1e9) return (b / 1e9).toFixed(1) + " GB";
  if (b >= 1e6) return (b / 1e6).toFixed(1) + " MB";
  if (b >= 1e3) return (b / 1e3).toFixed(1) + " KB";
  return b + " B";
};
const fmtGiB = b => (b / (1024 ** 3)).toFixed(1) + " GiB";
const fmtDate = ts => {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
};

function showToast(msg) {
  const t = $("toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(t._tid);
  t._tid = setTimeout(() => t.classList.remove("show"), 2400);
}

function showNotice(msg) {
  const n = $("notice");
  if (!msg) { n.classList.remove("show"); n.textContent = ""; return; }
  n.textContent = msg;
  n.classList.add("show");
}

/* MiXplorer-inspired Crisp Filled Folder & File SVG Icons */
function iconSvg(type, size) {
  const sz = size || 44;
  if (type === "folder" || type === "back") {
    return (
      `<svg viewBox="0 0 48 48" width="${sz}" height="${sz}" fill="none">` +
        `<path d="M5 12.5A3.5 3.5 0 0 1 8.5 9h9.8c1.1 0 2.1.52 2.75 1.4L23.2 13H39.5A3.5 3.5 0 0 1 43 16.5v19A3.5 3.5 0 0 1 39.5 39h-31A3.5 3.5 0 0 1 5 35.5v-23z" fill="#e5b83b"/>` +
        `<path d="M5 17.5A2.5 2.5 0 0 1 7.5 15h33a2.5 2.5 0 0 1 2.5 2.5v18A3.5 3.5 0 0 1 39.5 39h-31A3.5 3.5 0 0 1 5 35.5v-18z" fill="#f7d358"/>` +
        (type === "back"
          ? `<path d="M27 29.5h-7.5m0 0 3.5-3.5m-3.5 3.5 3.5 3.5M27 29.5a4 4 0 0 0 0-8h-3" stroke="#5c4308" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`
          : `<path d="M8.5 15h31" stroke="#ffe587" stroke-width="1.2" opacity=".7"/>`) +
      `</svg>`
    );
  }
  const pageBase = (accent, label, glyph) =>
    `<svg viewBox="0 0 48 48" width="${sz}" height="${sz}" fill="none">` +
      `<path d="M11 6h17l9 9v25a3 3 0 0 1-3 3H11a3 3 0 0 1-3-3V9a3 3 0 0 1 3-3z" fill="#e5e7eb"/>` +
      `<path d="M28 6v7a2 2 0 0 0 2 2h7l-9-9z" fill="#bfc5d0"/>` +
      `<rect x="11" y="25" width="23" height="12" rx="2.5" fill="${accent}"/>` +
      (glyph || `<text x="22.5" y="34" text-anchor="middle" font-family="system-ui,sans-serif" font-size="8.5" font-weight="800" fill="#ffffff">${label}</text>`) +
      `<path d="M13 15h11M13 19.5h15" stroke="#9ca3af" stroke-width="2" stroke-linecap="round"/>` +
    `</svg>`;

  if (type === "video") return pageBase("#2563eb", "VID");
  if (type === "image") return pageBase("#059669", "IMG");
  if (type === "audio") {
    return (
      `<svg viewBox="0 0 48 48" width="${sz}" height="${sz}" fill="none">` +
        `<rect x="7" y="7" width="34" height="34" rx="10" fill="#1b1429" stroke="#5b3b8c" stroke-width="1.6"/>` +
        `<path d="M21 31V17l12-2.5v13" stroke="#c084fc" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>` +
        `<circle cx="18" cy="31" r="3.4" fill="#c084fc"/>` +
        `<circle cx="30" cy="28" r="3.4" fill="#c084fc"/>` +
      `</svg>`
    );
  }
  if (type === "apk") return pageBase("#16a34a", "APK");
  if (type === "pdf") return pageBase("#dc2626", "PDF");
  if (type === "archive") return pageBase("#d97706", "ZIP");
  if (type === "doc") return pageBase("#2563eb", "DOC");
  if (type === "code") return pageBase("#0284c7", "CODE");
  return (
    `<svg viewBox="0 0 48 48" width="${sz}" height="${sz}" fill="none">` +
      `<path d="M11 6h17l9 9v25a3 3 0 0 1-3 3H11a3 3 0 0 1-3-3V9a3 3 0 0 1 3-3z" fill="#dce1e8"/>` +
      `<path d="M28 6v7a2 2 0 0 0 2 2h7l-9-9z" fill="#b4bcc8"/>` +
      `<path d="M14 21h17M14 27h17M14 33h11" stroke="#60a5fa" stroke-width="2.4" stroke-linecap="round"/>` +
    `</svg>`
  );
}

/* Blur Toggle */
function applyBlurState(on) {
  document.body.classList.toggle("blur-on", on);
  $("blurBtn").classList.toggle("active", on);
  try { localStorage.setItem("localfiles_blur", on ? "1" : "0"); } catch (e) {}
}
(function initBlur() {
  let saved = "1";
  try { saved = localStorage.getItem("localfiles_blur") ?? "1"; } catch (e) {}
  applyBlurState(saved !== "0");
})();

/* Sort Menu Helpers */
function setSort(val) {
  sortBy = val;
  $("sortLabel").textContent = SORT_LABELS[val] || "Sort";
  document.querySelectorAll("#sortMenu .drop-item").forEach(btn => {
    const active = btn.dataset.sort === val;
    btn.classList.toggle("active", active);
    btn.querySelector(".drop-check").textContent = active ? "✓" : "";
  });
  $("sortMenu").classList.remove("open");
  renderCurrentView();
}

/* Progress storage */
function localKey() { return "gallery_progress_" + rootId; }
function loadLocal() {
  try { return JSON.parse(localStorage.getItem(localKey()) || "{}") || {}; }
  catch (e) { return {}; }
}
function saveLocal() {
  try { localStorage.setItem(localKey(), JSON.stringify(progress)); }
  catch (e) {}
}
function isContinue(entry) {
  if (!entry || entry.watched) return false;
  if (!entry.time || entry.time < 5) return false;
  if (entry.duration && entry.time >= entry.duration - 2) return false;
  return true;
}
function isNearEnd(t, d) {
  if (!d || isNaN(d) || d <= 0) return false;
  if (t / d >= 0.9) return true;
  if (d >= 60 && d - t <= 10) return true;
  return false;
}
function setProgress(path, data, useBeacon) {
  if (data.clear) {
    delete progress[path];
  } else {
    progress[path] = {
      time: data.time || 0,
      duration: data.duration || 0,
      watched: !!data.watched,
      updated: data.updated || Math.floor(Date.now() / 1000)
    };
  }
  saveLocal();
  const body = JSON.stringify(Object.assign({ path }, data));
  if (useBeacon && navigator.sendBeacon) {
    navigator.sendBeacon("/api/progress", new Blob([body], { type: "application/json" }));
    return;
  }
  fetch("/api/progress", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body,
    keepalive: true
  }).then(r => { if (r.status === 401) location.href = "/login"; }).catch(() => {});
}

/* Queue & Tasks Manager */
const thumbQueue = [];
let thumbActive = 0;

function renderTasks() {
  const pendingUploads = tasks.filter(t => t.state === "running" || t.state === "queued").length;
  const pausedUploads = tasks.filter(t => t.state === "paused").length;
  const thumbPending = thumbActive + thumbQueue.length;
  const totalBusy = pendingUploads + (thumbPending > 0 ? 1 : 0);

  const badge = $("tasksBadge");
  badge.textContent = pendingUploads + pausedUploads + thumbPending;
  badge.classList.toggle("busy", totalBusy > 0);

  const list = $("tasksList");
  list.innerHTML = "";
  if (thumbPending > 0) {
    const row = document.createElement("div");
    row.className = "task-row";
    row.innerHTML =
      '<div class="task-top"><span class="task-name">Generating thumbnails</span><span class="task-status">' + thumbPending + ' queued</span></div>' +
      '<div class="task-bar"><div class="task-fill" style="width:60%"></div></div>';
    list.appendChild(row);
  }

  const visible = tasks.slice().reverse().slice(0, 14);
  if (!visible.length && thumbPending === 0) {
    list.innerHTML = '<div class="task-status">No active tasks</div>';
    return;
  }

  visible.forEach(t => {
    const row = document.createElement("div");
    row.className = "task-row";
    const cls = t.state === "done" ? "done" : (t.state === "paused" ? "paused" : (t.state === "error" ? "err" : ""));
    let statusText = Math.round(t.pct) + "%";
    if (t.state === "done") statusText = "Done";
    else if (t.state === "queued") statusText = "Queued";
    else if (t.state === "paused") statusText = "Paused · " + Math.round(t.pct) + "%";
    else if (t.state === "error") statusText = t.err || "Failed";
    else if (t.note) statusText = t.note;

    const top = document.createElement("div");
    top.className = "task-top";
    const nameEl = document.createElement("span");
    nameEl.className = "task-name";
    nameEl.textContent = t.name;
    const stEl = document.createElement("span");
    stEl.className = "task-status";
    stEl.textContent = statusText;
    top.appendChild(nameEl);
    top.appendChild(stEl);
    row.appendChild(top);

    const bar = document.createElement("div");
    bar.className = "task-bar";
    const fill = document.createElement("div");
    fill.className = "task-fill" + (cls ? " " + cls : "");
    fill.style.width = Math.max(0, Math.min(100, Math.round(t.pct))) + "%";
    bar.appendChild(fill);
    row.appendChild(bar);

    if (t.state === "paused" || (t.state === "running" && t.cancelFn) || (t.state === "queued" && t.cancelFn)) {
      const foot = document.createElement("div");
      foot.className = "task-foot";
      if (t.err) {
        const msg = document.createElement("span");
        msg.textContent = t.err;
        foot.appendChild(msg);
      }
      const btns = document.createElement("span");
      btns.className = "task-btns";
      if (t.state === "paused" && t.retryFn) {
        const rb = document.createElement("button");
        rb.type = "button";
        rb.className = "row-act";
        rb.textContent = "Retry";
        rb.onclick = e => { e.stopPropagation(); t.retryFn(); };
        btns.appendChild(rb);
      }
      if (t.cancelFn) {
        const cb = document.createElement("button");
        cb.type = "button";
        cb.className = "row-act";
        cb.textContent = "Cancel";
        cb.onclick = e => { e.stopPropagation(); t.cancelFn(); };
        btns.appendChild(cb);
      }
      foot.appendChild(btns);
      row.appendChild(foot);
    }
    list.appendChild(row);
  });
}

function enqueueThumb(job) {
  thumbQueue.push(job);
  renderTasks();
  pumpThumbs();
}
function pumpThumbs() {
  while (thumbActive < 3 && thumbQueue.length) {
    thumbActive++;
    renderTasks();
    thumbQueue.shift()(() => {
      thumbActive--;
      renderTasks();
      pumpThumbs();
    });
  }
}

/* Thumbnail Pipeline (Server Cache First -> Client Fallback + Cache Upload) */
function applyThumb(cached, img, loader, dur) {
  if (cached.img) {
    img.src = cached.img;
    img.style.display = "block";
    if (loader) loader.style.display = "none";
  } else if (loader) {
    loader.textContent = "No preview";
  }
  if (cached.dur && dur) {
    dur.textContent = fmtTime(cached.dur);
    dur.style.display = "block";
  }
}

function isDarkFrame(ctx, w, h) {
  try {
    const d = ctx.getImageData(0, 0, w, h).data;
    let lit = 0, total = 0;
    const step = Math.max(4, Math.floor(d.length / 400) * 4);
    for (let i = 0; i < d.length; i += step) {
      total++;
      if (d[i] + d[i + 1] + d[i + 2] > 45) lit++;
    }
    return total > 0 && lit / total < 0.05;
  } catch (e) { return false; }
}

function uploadThumbCache(path, blob) {
  if (!blob || blob.size > 250000) return;
  fetch(thumbUrl(path), {
    method: "POST",
    headers: { "Content-Type": "image/jpeg" },
    body: blob
  }).catch(() => {});
}

function makeVideoThumbClient(v, img, loader, dur, done) {
  const t = document.createElement("video");
  t.muted = true;
  t.defaultMuted = true;
  t.playsInline = true;
  t.preload = "auto";
  t.style.cssText = "position:fixed;left:-9999px;top:0;width:160px;height:90px;opacity:0;pointer-events:none;";
  document.body.appendChild(t);

  let finished = false, points = [], attempt = 0, lastDataUrl = "", lastBlob = null;

  const finish = msg => {
    if (finished) return;
    finished = true;
    clearTimeout(timer);
    if (msg) {
      if (loader) loader.textContent = msg;
      thumbCache.set(v.path, { img: "", dur: t.duration || 0 });
    }
    t.pause();
    t.removeAttribute("src");
    t.load();
    t.remove();
    done();
  };

  const commit = (dataUrl, blob) => {
    const entry = { img: dataUrl, dur: t.duration || 0 };
    thumbCache.set(v.path, entry);
    applyThumb(entry, img, loader, dur);
    if (blob) uploadThumbCache(v.path, blob);
    finish();
  };

  const timer = setTimeout(() => {
    if (lastDataUrl) commit(lastDataUrl, lastBlob);
    else finish("No preview");
  }, 15000);

  function seekNext() {
    if (finished) return;
    if (attempt >= points.length) {
      if (lastDataUrl) commit(lastDataUrl, lastBlob);
      else finish("No preview");
      return;
    }
    t.currentTime = points[attempt++];
  }

  function captureFrame() {
    if (finished) return;
    try {
      const vw = t.videoWidth || 320, vh = t.videoHeight || 180;
      const c = document.createElement("canvas");
      c.width = 320;
      c.height = Math.max(1, Math.round(320 * vh / vw));
      const ctx = c.getContext("2d");
      ctx.drawImage(t, 0, 0, c.width, c.height);
      const dark = isDarkFrame(ctx, c.width, c.height);
      const dataUrl = c.toDataURL("image/jpeg", 0.72);
      lastDataUrl = dataUrl;
      if (dark && attempt < points.length) {
        seekNext();
        return;
      }
      if (c.toBlob) {
        c.toBlob(blob => {
          lastBlob = blob;
          commit(dataUrl, blob);
        }, "image/jpeg", 0.72);
      } else {
        commit(dataUrl, null);
      }
    } catch (e) { finish("No preview"); }
  }

  function waitForPaint() {
    if (finished) return;
    const afterPlay = () => {
      if (finished) return;
      let painted = false;
      const donePaint = () => {
        if (painted || finished) return;
        painted = true;
        t.pause();
        captureFrame();
      };
      const fallback = setTimeout(donePaint, 400);
      if (typeof t.requestVideoFrameCallback === "function") {
        t.requestVideoFrameCallback(() => { clearTimeout(fallback); donePaint(); });
      } else {
        requestAnimationFrame(() => requestAnimationFrame(() => { clearTimeout(fallback); donePaint(); }));
      }
    };
    const p = t.play();
    if (p && typeof p.then === "function") {
      p.then(afterPlay).catch(() => requestAnimationFrame(captureFrame));
    } else {
      afterPlay();
    }
  }

  t.addEventListener("loadedmetadata", () => {
    if (finished) return;
    const d = t.duration;
    if (d && !isNaN(d) && isFinite(d) && d > 0) {
      if (dur) { dur.textContent = fmtTime(d); dur.style.display = "block"; }
      points = d > 4 ? [d * 0.1, d * 0.25, d * 0.5] : [d * 0.25];
    } else {
      points = [0.5];
    }
    seekNext();
  });
  t.addEventListener("seeked", () => {
    if (finished) return;
    if (t.readyState >= 2) waitForPaint();
    else t.addEventListener("canplay", waitForPaint, { once: true });
  });
  t.addEventListener("error", () => finish("No preview"));
  t.src = fileUrl(v.path);
}

function shouldClientThumbVideo(v) {
  if (!v || v.type !== "video") return false;
  if (!CLIENT_THUMB_EXTS.has((v.ext || "").toLowerCase())) return false;
  if ((v.size || 0) > CLIENT_THUMB_MAX_BYTES) return false;
  return true;
}

function loadThumbJob(v, img, loader, dur) {
  return done => {
    const cached = thumbCache.get(v.path);
    if (cached) {
      applyThumb(cached, img, loader, dur);
      done();
      return;
    }
    const finishVideoFallback = () => {
      if (shouldClientThumbVideo(v)) {
        makeVideoThumbClient(v, img, loader, dur, done);
        return;
      }
      const prog = progress[v.path];
      const entry = { img: "", dur: v.duration || (prog && prog.duration) || 0 };
      thumbCache.set(v.path, entry);
      applyThumb(entry, img, loader, dur);
      done();
    };
    fetch(thumbUrl(v.path))
      .then(r => {
        if (r.status === 401) { location.href = "/login"; throw new Error("auth"); }
        const hdrDur = parseFloat(r.headers.get("X-Video-Duration") || "0") || 0;
        if (!r.ok) return { blob: null, dur: hdrDur };
        return r.blob().then(blob => ({ blob, dur: hdrDur }));
      })
      .then(res => {
        if (res && res.blob) {
          const objUrl = URL.createObjectURL(res.blob);
          const prog = progress[v.path];
          const durVal = res.dur || v.duration || (prog && prog.duration) || 0;
          if (durVal) v.duration = durVal;
          const entry = { img: objUrl, dur: durVal };
          thumbCache.set(v.path, entry);
          applyThumb(entry, img, loader, dur);
          done();
          return;
        }
        if (v.type === "image") {
          const direct = fileUrl(v.path);
          thumbCache.set(v.path, { img: direct, dur: 0 });
          applyThumb({ img: direct, dur: 0 }, img, loader, dur);
          done();
          return;
        }
        finishVideoFallback();
      })
      .catch(() => {
        if (v.type === "image") {
          const direct = fileUrl(v.path);
          thumbCache.set(v.path, { img: direct, dur: 0 });
          applyThumb({ img: direct, dur: 0 }, img, loader, dur);
          done();
        } else {
          finishVideoFallback();
        }
      });
  };
}

/* Selection Helpers */
function isItemSelectable(item) {
  if (!item || item.is_back || item.is_media_folder) return false;
  if (item.is_dir) return !!serverInfo.read_write;
  return true;
}

function updateSelectUI() {
  document.body.classList.toggle("select-mode", selectMode || selectedPaths.size > 0);
  $("selectModeBtn").classList.toggle("active", selectMode);
  const bar = $("selectBar");
  bar.classList.toggle("active", selectMode || selectedPaths.size > 0);
  $("selectCount").textContent = selectedPaths.size + " selected";

  const selItems = Array.from(selectedPaths)
    .map(p => shown.find(x => x.path === p) || rawItems.find(x => x.path === p))
    .filter(Boolean);
  const hasVideo = selItems.some(it => !it.is_dir && it.type === "video");
  const hasFile = selItems.some(it => !it.is_dir);
  const rw = !!serverInfo.read_write;

  $("bulkWatchBtn").style.display = hasVideo ? "" : "none";
  $("zipDownloadBtn").disabled = !hasFile;
  $("bulkRenameBtn").style.display = (rw && selectedPaths.size === 1) ? "" : "none";
  $("bulkMoveBtn").style.display = (rw && selectedPaths.size > 0) ? "" : "none";
  $("bulkDeleteBtn").style.display = (rw && selectedPaths.size > 0) ? "" : "none";
}

function toggleSelect(path, forceState) {
  if (forceState === true) selectedPaths.add(path);
  else if (forceState === false) selectedPaths.delete(path);
  else if (selectedPaths.has(path)) selectedPaths.delete(path);
  else selectedPaths.add(path);
  updateSelectUI();
  renderCurrentView();
}

/* Media Folder Grouping (inspired by mp_tui.py) */
function folderOfPath(relPath) {
  const i = relPath.lastIndexOf("/");
  return i > -1 ? relPath.slice(0, i) : "";
}
function folderLabel(folderPath) {
  if (!folderPath) return serverInfo.root_name || "(root)";
  const i = folderPath.lastIndexOf("/");
  return i > -1 ? folderPath.slice(i + 1) : folderPath;
}
function mediaUnit(countNum) {
  if (mode === "videos") return countNum === 1 ? "video" : "videos";
  if (mode === "images") return countNum === 1 ? "photo" : "photos";
  if (mode === "audio") return countNum === 1 ? "track" : "tracks";
  return countNum === 1 ? "file" : "files";
}

function buildMediaFolderGroups(items) {
  const map = new Map();
  items.forEach(it => {
    const fp = folderOfPath(it.path);
    let g = map.get(fp);
    if (!g) {
      g = {
        name: folderLabel(fp),
        path: fp,
        short_path: fp || "/",
        is_dir: true,
        is_media_folder: true,
        type: "folder",
        ext: "",
        items_count: 0,
        size: 0,
        mtime: 0
      };
      map.set(fp, g);
    }
    g.items_count++;
    g.size += it.size || 0;
    if ((it.mtime || 0) > g.mtime) g.mtime = it.mtime || 0;
  });
  return Array.from(map.values());
}

/* Back Navigation Helper */
function getBackAction() {
  if (mode === "browse" && currentDir !== "") {
    const i = currentDir.lastIndexOf("/");
    const parent = i > -1 ? currentDir.slice(0, i) : "";
    return { label: "..", sub: "Back", go: () => navigateBrowse(parent) };
  }
  if (isMediaTab() && mediaGroupByFolder && mediaFolder !== null) {
    return {
      label: "..",
      sub: "Back",
      go: () => {
        mediaFolder = null;
        $("search").value = "";
        selectedPaths.clear();
        updateSelectUI();
        renderBreadcrumbs();
        applySmartDefaultView();
        renderCurrentView();
      }
    };
  }
  return null;
}

/* Sidebar & Breadcrumbs */
function renderSidebar() {
  const rootLabel = serverInfo.root_name || "Home";
  const canUpload = serverInfo.upload !== false;
  const canRw = !!serverInfo.read_write;
  const flags = [];
  if (canRw) flags.push("RW");
  if (!canUpload) flags.push("No uploads");
  $("rootName").textContent = rootLabel + (flags.length ? " · " + flags.join(" · ") : "");
  $("uploadBtn").style.display = canUpload ? "" : "none";
  const showNewFolder = canRw && (mode === "browse" || mediaFolder !== null);
  $("newFolderBtn").style.display = showNewFolder ? "" : "none";
  if (!canUpload) $("content").classList.remove("dragover");
  $("thumbEngine").textContent = serverInfo.has_ffmpeg ? "Server thumbnail cache (ffmpeg)" : "Cached browser thumbnails";

  if (serverInfo.disk && serverInfo.disk.total > 0) {
    const d = serverInfo.disk;
    const used = d.total - d.free;
    const pct = Math.min(100, Math.max(0, (used / d.total) * 100));
    $("diskText").textContent = fmtGiB(d.free) + " free / " + fmtGiB(d.total);
    $("diskFill").style.width = pct.toFixed(1) + "%";
    $("diskBox").classList.add("show");
  }

  const c = serverInfo.counts || {};
  ["videos", "images", "audio", "downloads"].forEach(k => {
    const el = $("badge-" + k);
    if (el) el.textContent = c[k] != null ? c[k] : "";
  });

  document.querySelectorAll(".nav-item[data-tab]").forEach(btn => {
    const tab = btn.dataset.tab;
    const isAct = (tab === "home" && mode === "browse" && currentDir === "") || (tab === mode);
    btn.classList.toggle("active", isAct);
  });

  const bmBox = $("bookmarks");
  bmBox.innerHTML = "";
  (serverInfo.bookmarks || []).forEach(bm => {
    const btn = document.createElement("button");
    btn.type = "button";
    const isActive = mode === "browse" && (currentDir === bm.path || currentDir.startsWith(bm.path + "/"));
    btn.className = "nav-item" + (isActive ? " active" : "") + (bm.exists ? "" : " missing");
    btn.innerHTML =
      iconSvg("folder", 18) +
      '<span class="nav-name">/' + bm.name + '</span>';
    btn.onclick = () => {
      closeSidebar();
      if (!bm.exists) {
        showNotice("/" + bm.name + " was not found inside the served folder (" + serverInfo.root_name + ").");
        return;
      }
      navigateBrowse(bm.path);
    };
    bmBox.appendChild(btn);
  });
}

function renderBreadcrumbs() {
  const box = $("breadcrumbs");
  box.innerHTML = "";
  const addCrumb = (label, isCurrent, onClick) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "crumb" + (isCurrent ? " current" : "");
    b.textContent = label;
    if (!isCurrent && onClick) b.onclick = onClick;
    box.appendChild(b);
  };
  const addSep = () => {
    const s = document.createElement("span");
    s.className = "crumb-sep";
    s.textContent = "/";
    box.appendChild(s);
  };

  if (mode !== "browse") {
    addCrumb("Home", false, () => navigateBrowse(""));
    addSep();
    const label = mode.charAt(0).toUpperCase() + mode.slice(1);
    const inMediaSub = isMediaTab() && mediaGroupByFolder && mediaFolder !== null;
    addCrumb(label, !inMediaSub, () => {
      mediaFolder = null;
      $("search").value = "";
      selectedPaths.clear();
      updateSelectUI();
      renderBreadcrumbs();
      applySmartDefaultView();
      renderCurrentView();
    });
    if (inMediaSub) {
      addSep();
      addCrumb(folderLabel(mediaFolder), true);
    }
    return;
  }

  const parts = currentDir ? currentDir.split("/").filter(Boolean) : [];
  addCrumb("Home", parts.length === 0, () => navigateBrowse(""));
  let acc = "";
  parts.forEach((p, i) => {
    addSep();
    acc = acc ? acc + "/" + p : p;
    const target = acc;
    addCrumb(p, i === parts.length - 1, () => navigateBrowse(target));
  });
}

function setViewMode(next, manual) {
  viewMode = next;
  if (manual) userPickedView = true;
  $("gridBtn").classList.toggle("active", viewMode === "grid");
  $("listBtn").classList.toggle("active", viewMode === "list");
  renderCurrentView();
}

/* MiXplorer-style Compact Tile Builder (Back, Folders, General Files, Audio) */
function buildIconTile(item, onOpen) {
  const isBack = !!item.is_back;
  const selectable = isItemSelectable(item);
  const isSelected = selectable && selectedPaths.has(item.path);

  const tile = document.createElement("div");
  tile.className = "icon-tile" + (isSelected ? " selected" : "");
  tile.title = isBack ? "Go back" : (item.short_path || item.path || item.name);

  let subText = "";
  let locText = "";
  if (isBack) {
    subText = "Back";
  } else if (item.is_media_folder) {
    subText = item.items_count + " " + mediaUnit(item.items_count) + " · " + fmtSize(item.size);
    if (item.path && item.path.includes("/")) locText = item.path;
  } else if (item.is_dir) {
    subText = item.items_count != null ? "<dir> · " + item.items_count : "<dir>";
  } else {
    subText = fmtSize(item.size);
  }

  const kind = isBack ? "back" : (item.is_dir ? "folder" : item.type);
  tile.innerHTML =
    (selectable
      ? '<button class="card-check" type="button" title="Select"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3"><path d="m5 12 5 5L20 7"/></svg></button>'
      : '') +
    (!isBack && !item.is_dir
      ? '<button class="link-btn" type="button" title="Copy stream link">' + LINK_ICON_SVG + '</button>'
      : '') +
    '<div class="icon-art">' + iconSvg(kind, 50) + '</div>' +
    '<div class="icon-name"></div>' +
    '<div class="icon-sub"></div>' +
    (locText ? '<div class="icon-loc"></div>' : '');

  tile.querySelector(".icon-name").textContent = item.name;
  tile.querySelector(".icon-sub").textContent = subText;
  if (locText) tile.querySelector(".icon-loc").textContent = locText;

  const checkBtn = tile.querySelector(".card-check");
  if (checkBtn) {
    checkBtn.addEventListener("click", e => {
      e.stopPropagation();
      toggleSelect(item.path);
    });
  }

  const linkBtn = tile.querySelector(".link-btn");
  if (linkBtn) {
    linkBtn.addEventListener("click", e => {
      e.stopPropagation();
      copyItemLink(item);
    });
  }

  tile.addEventListener("click", () => {
    if (selectable && (selectMode || selectedPaths.size > 0)) {
      toggleSelect(item.path);
      return;
    }
    onOpen();
  });
  return tile;
}

/* Media Card Builder (16:9 Videos & Images) */
function buildMediaCard(item, onOpen, isContinueCard) {
  const entry = progress[item.path];
  const cached = thumbCache.get(item.path);
  const isSelected = selectedPaths.has(item.path);

  const card = document.createElement("div");
  card.className = "card" + (entry && entry.watched ? " watched" : "") + (isSelected ? " selected" : "");
  card.title = item.path;

  card.innerHTML =
    '<div class="thumb">' +
      '<span class="loader">Loading...</span><img alt="" loading="lazy">' +
      (!isContinueCard
        ? '<button class="card-check" type="button" title="Select"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3"><path d="m5 12 5 5L20 7"/></svg></button>'
        : '') +
      '<button class="link-btn" type="button" title="Copy stream link">' + LINK_ICON_SVG + '</button>' +
      (item.type === "video" ? '<button class="watch-btn" type="button"></button>' : '') +
      (isContinueCard ? '<button class="dismiss-btn" type="button" title="Remove from Continue watching">&times;</button>' : '') +
      (item.type === "video" ? '<span class="duration"></span><div class="prog-track"><div class="prog-fill"></div></div>' : '') +
    '</div>' +
    '<div class="meta">' +
      '<div class="name"></div>' +
      '<div class="sub"><span class="sub-left"></span><span class="size-tag"></span></div>' +
    '</div>';

  card.querySelector(".name").textContent = item.name;
  const subLeft = card.querySelector(".sub-left");
  const sizeTag = card.querySelector(".size-tag");

  if (isContinueCard && entry) {
    subLeft.textContent = entry.duration
      ? fmtTime(entry.time) + " / " + fmtTime(entry.duration)
      : "At " + fmtTime(entry.time);
  } else {
    const slash = item.path.lastIndexOf("/");
    subLeft.textContent = slash > -1 && mode !== "browse" && mediaFolder === null
      ? item.path.slice(0, slash)
      : (item.ext ? item.ext.slice(1).toUpperCase() : item.type);
  }
  sizeTag.textContent = fmtSize(item.size);

  const checkBtn = card.querySelector(".card-check");
  if (checkBtn) {
    checkBtn.addEventListener("click", e => {
      e.stopPropagation();
      toggleSelect(item.path);
    });
  }

  const linkBtn = card.querySelector(".link-btn");
  if (linkBtn) {
    linkBtn.addEventListener("click", e => {
      e.stopPropagation();
      copyItemLink(item);
    });
  }

  const watchBtn = card.querySelector(".watch-btn");
  if (watchBtn) {
    watchBtn.textContent = entry && entry.watched ? "✓ Watched" : "✓";
    watchBtn.title = entry && entry.watched ? "Mark as unwatched" : "Mark as watched";
    watchBtn.addEventListener("click", e => {
      e.stopPropagation();
      const cur = progress[item.path];
      if (cur && cur.watched) {
        setProgress(item.path, { clear: true });
      } else {
        const durVal = (cur && cur.duration) || (cached && cached.dur) || 0;
        setProgress(item.path, { time: 0, duration: durVal, watched: true, updated: Math.floor(Date.now() / 1000) });
      }
      renderCurrentView();
    });
  }

  if (isContinueCard) {
    card.querySelector(".dismiss-btn").addEventListener("click", e => {
      e.stopPropagation();
      setProgress(item.path, { clear: true });
      renderCurrentView();
    });
  }

  if (item.type === "video") {
    const progTrack = card.querySelector(".prog-track");
    const progFill = card.querySelector(".prog-fill");
    if (isContinue(entry)) {
      const durVal = entry.duration || (cached && cached.dur) || 0;
      const pct = durVal > 0 ? Math.min(100, Math.max(2, (entry.time / durVal) * 100)) : 20;
      progTrack.style.display = "block";
      progFill.style.width = pct.toFixed(1) + "%";
    }
  }

  const img = card.querySelector("img");
  const loader = card.querySelector(".loader");
  const dur = card.querySelector(".duration");
  if (cached) {
    if (!cached.dur && item.duration) cached.dur = item.duration;
    applyThumb(cached, img, loader, dur);
  } else {
    const knownDur = item.duration || (entry && entry.duration) || 0;
    if (dur && knownDur) {
      dur.textContent = fmtTime(knownDur);
      dur.style.display = "block";
    }
    card._start = () => enqueueThumb(loadThumbJob(item, img, loader, dur));
    observer.observe(card);
  }

  card.addEventListener("click", () => {
    if ((selectMode || selectedPaths.size > 0) && !isContinueCard) {
      toggleSelect(item.path);
      return;
    }
    onOpen();
  });

  return card;
}

/* List View Table Builder */
function buildListTable(items, backAction) {
  const table = document.createElement("table");
  table.className = "list-table";
  table.innerHTML =
    '<thead><tr>' +
      '<th class="col-check"></th>' +
      '<th class="col-icon"></th>' +
      '<th>Name</th>' +
      '<th class="col-type">Type</th>' +
      '<th class="col-size">Size</th>' +
      '<th class="col-date">Modified</th>' +
      '<th class="col-actions">Actions</th>' +
    '</tr></thead><tbody></tbody>';

  const tbody = table.querySelector("tbody");

  if (backAction) {
    const tr = document.createElement("tr");
    tr.className = "list-row";
    tr.innerHTML =
      '<td class="col-check"></td>' +
      '<td class="col-icon"><div class="list-icon">' + iconSvg("back", 20) + '</div></td>' +
      '<td><div class="list-name-wrap"><span class="list-name">..</span><span class="list-sub">Back</span></div></td>' +
      '<td class="col-type">Up</td>' +
      '<td class="col-size">—</td>' +
      '<td class="col-date"></td>' +
      '<td class="col-actions"></td>';
    tr.addEventListener("click", backAction.go);
    tbody.appendChild(tr);
  }

  items.forEach(item => {
    const tr = document.createElement("tr");
    const entry = progress[item.path];
    const selectable = isItemSelectable(item);
    const isSel = selectable && selectedPaths.has(item.path);
    tr.className = "list-row" + (isSel ? " selected" : "");

    const typeLabel = item.is_media_folder
      ? item.items_count + " " + mediaUnit(item.items_count)
      : (item.is_dir ? "Folder" : (item.ext ? item.ext.slice(1).toUpperCase() : item.type));
    const sizeLabel = item.is_media_folder
      ? fmtSize(item.size)
      : (item.is_dir ? (item.items_count != null ? item.items_count + " items" : "—") : fmtSize(item.size));

    let parentHint = "";
    if (item.is_media_folder) {
      parentHint = item.short_path;
    } else if (mode !== "browse" && mediaFolder === null) {
      const slash = item.path.lastIndexOf("/");
      if (slash > -1) parentHint = item.path.slice(0, slash);
    }

    tr.innerHTML =
      '<td class="col-check">' + (selectable ? '<input class="row-checkbox" type="checkbox"' + (isSel ? ' checked' : '') + '>' : '') + '</td>' +
      '<td class="col-icon"><div class="list-icon">' + iconSvg(item.is_dir ? "folder" : item.type, 20) + '</div></td>' +
      '<td><div class="list-name-wrap"><span class="list-name"></span>' + (parentHint ? '<span class="list-sub"></span>' : '') + '</div></td>' +
      '<td class="col-type">' + typeLabel + '</td>' +
      '<td class="col-size">' + sizeLabel + '</td>' +
      '<td class="col-date">' + fmtDate(item.mtime) + '</td>' +
      '<td class="col-actions"></td>';

    tr.querySelector(".list-name").textContent = item.name;
    if (parentHint) tr.querySelector(".list-sub").textContent = parentHint;

    const cb = tr.querySelector(".row-checkbox");
    if (cb) {
      cb.addEventListener("click", e => e.stopPropagation());
      cb.addEventListener("change", () => toggleSelect(item.path, cb.checked));
    }

    const actCell = tr.querySelector(".col-actions");
    if (!item.is_dir) {
      if (item.type === "video") {
        const wb = document.createElement("button");
        wb.type = "button";
        wb.className = "row-act" + (entry && entry.watched ? " watched" : "");
        wb.textContent = entry && entry.watched ? "✓ Watched" : "✓";
        wb.title = entry && entry.watched ? "Mark unwatched" : "Mark watched";
        wb.onclick = e => {
          e.stopPropagation();
          if (entry && entry.watched) setProgress(item.path, { clear: true });
          else setProgress(item.path, { time: 0, duration: (entry && entry.duration) || 0, watched: true, updated: Math.floor(Date.now() / 1000) });
          renderCurrentView();
        };
        actCell.appendChild(wb);
      }

      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "row-act";
      copyBtn.textContent = "Link";
      copyBtn.title = "Copy direct link";
      copyBtn.onclick = e => {
        e.stopPropagation();
        copyItemLink(item);
      };
      actCell.appendChild(copyBtn);

      const dl = document.createElement("a");
      dl.className = "row-act";
      dl.href = fileUrl(item.path, true);
      dl.download = item.name;
      dl.textContent = "Save";
      dl.onclick = e => e.stopPropagation();
      actCell.appendChild(dl);
    }

    if (serverInfo.read_write && !item.is_media_folder) {
      const rn = document.createElement("button");
      rn.type = "button";
      rn.className = "row-act";
      rn.textContent = "Rename";
      rn.onclick = e => { e.stopPropagation(); openRenameDialog(item); };
      actCell.appendChild(rn);

      const mv = document.createElement("button");
      mv.type = "button";
      mv.className = "row-act";
      mv.textContent = "Move";
      mv.onclick = e => { e.stopPropagation(); openMoveDialog([item]); };
      actCell.appendChild(mv);

      const del = document.createElement("button");
      del.type = "button";
      del.className = "row-act danger";
      del.textContent = "Delete";
      del.onclick = e => { e.stopPropagation(); openDeleteDialog([item]); };
      actCell.appendChild(del);
    }

    tr.addEventListener("click", () => {
      if (selectable && (selectMode || selectedPaths.size > 0)) {
        toggleSelect(item.path);
        return;
      }
      openItem(item);
    });
    tbody.appendChild(tr);
  });
  return table;
}

/* Continue Watching Row */
function renderContinue(q) {
  continueRow.innerHTML = "";
  const showRow = !q && ((mode === "browse" && currentDir === "") || (mode === "videos" && mediaFolder === null));
  if (!showRow) {
    continueWrap.classList.remove("active");
    return;
  }
  const items = allVideos
    .filter(v => isContinue(progress[v.path]))
    .sort((a, b) => (progress[b.path].updated || 0) - (progress[a.path].updated || 0));

  if (!items.length) {
    continueWrap.classList.remove("active");
    return;
  }
  continueWrap.classList.add("active");
  items.forEach(v => {
    const card = buildMediaCard(v, () => openPreviewFromList(items, v.path), true);
    continueRow.appendChild(card);
  });
}

/* Main Render */
function sortItems(list) {
  list.sort((a, b) => {
    if (a.is_dir !== b.is_dir) return a.is_dir ? -1 : 1;
    if (sortBy === "name") return a.name.localeCompare(b.name, undefined, { numeric: true });
    if (sortBy === "name_desc") return b.name.localeCompare(a.name, undefined, { numeric: true });
    if (sortBy === "old") return (a.mtime || 0) - (b.mtime || 0);
    if (sortBy === "big") return (b.size || 0) - (a.size || 0);
    if (sortBy === "small") return (a.size || 0) - (b.size || 0);
    return (b.mtime || 0) - (a.mtime || 0);
  });
}

function renderCurrentView() {
  const q = $("search").value.trim().toLowerCase();
  const inMedia = isMediaTab();
  const grpToggle = $("groupToggle");
  grpToggle.classList.toggle("show", inMedia);
  $("grpFoldersBtn").classList.toggle("active", mediaGroupByFolder);
  $("grpAllBtn").classList.toggle("active", !mediaGroupByFolder);
  updatePlaylistUI();
  $("newFolderBtn").style.display = (serverInfo.read_write && (mode === "browse" || mediaFolder !== null)) ? "" : "none";

  let working = rawItems;
  if (inMedia && mediaGroupByFolder) {
    if (mediaFolder === null) {
      working = buildMediaFolderGroups(rawItems);
    } else {
      working = rawItems.filter(it => folderOfPath(it.path) === mediaFolder);
    }
  }

  shown = working.filter(it => !q || it.name.toLowerCase().includes(q) || (it.path || "").toLowerCase().includes(q));
  sortItems(shown);

  if (inMedia && mediaGroupByFolder && mediaFolder === null) {
    count.textContent = shown.length + (shown.length === 1 ? " folder" : " folders") + " (" + rawItems.length + " " + mediaUnit(rawItems.length) + ")";
  } else {
    const dirsCount = shown.filter(x => x.is_dir).length;
    const filesCount = shown.length - dirsCount;
    const parts = [];
    if (dirsCount) parts.push(dirsCount + (dirsCount === 1 ? " folder" : " folders"));
    if (filesCount || !dirsCount) parts.push(filesCount + " " + (inMedia ? mediaUnit(filesCount) : (filesCount === 1 ? "file" : "files")));
    count.textContent = parts.join(", ");
  }

  thumbQueue.length = 0;
  renderTasks();
  if (observer) observer.disconnect();
  observer = new IntersectionObserver(entries => {
    entries.forEach(e => {
      if (e.isIntersecting) {
        observer.unobserve(e.target);
        if (e.target._start) e.target._start();
      }
    });
  }, { rootMargin: "300px" });

  renderContinue(q);
  itemsHost.innerHTML = "";

  const backAction = getBackAction();

  if (!shown.length && !backAction) {
    const d = document.createElement("div");
    d.className = "empty";
    d.textContent = working.length ? "No matching items" : "This view is empty";
    itemsHost.appendChild(d);
    return;
  }

  if (viewMode === "list") {
    itemsHost.appendChild(buildListTable(shown, backAction));
    return;
  }

  // Grid View: MiXplorer compact icon tiles for folders/general files + 16:9 cards for videos/images
  const visualMedia = shown.filter(x => !x.is_dir && (x.type === "video" || x.type === "image"));
  const iconItems = shown.filter(x => x.is_dir || (x.type !== "video" && x.type !== "image"));

  if (iconItems.length || (backAction && visualMedia.length === 0)) {
    const ig = document.createElement("div");
    ig.className = "icon-grid";
    if (backAction) {
      ig.appendChild(buildIconTile({ name: "..", is_back: true, is_dir: true }, backAction.go));
    }
    iconItems.forEach(item => {
      ig.appendChild(buildIconTile(item, () => openItem(item)));
    });
    itemsHost.appendChild(ig);
  }

  if (visualMedia.length) {
    if (iconItems.length) {
      const h = document.createElement("div");
      h.className = "sub-section-title";
      h.textContent = "Media";
      itemsHost.appendChild(h);
    }
    const mg = document.createElement("div");
    mg.className = "grid";
    if (backAction && !iconItems.length) {
      const backCard = document.createElement("div");
      backCard.className = "card back-card";
      backCard.innerHTML =
        '<div class="icon-art">' + iconSvg("back", 48) + '</div>' +
        '<div class="icon-name">..</div>' +
        '<div class="icon-sub">Back to folders</div>';
      backCard.addEventListener("click", backAction.go);
      mg.appendChild(backCard);
    }
    visualMedia.forEach(item => {
      mg.appendChild(buildMediaCard(item, () => openItem(item), false));
    });
    itemsHost.appendChild(mg);
  }

  if (!shown.length && backAction) {
    const d = document.createElement("div");
    d.className = "empty";
    d.textContent = "No matching items";
    itemsHost.appendChild(d);
  }
}

/* Navigation */
function applySmartDefaultView() {
  if (userPickedView) return;
  if (isMediaTab() && mediaGroupByFolder && mediaFolder === null) {
    viewMode = "grid";
  } else if (mode === "videos" || mode === "images" || mode === "browse") {
    viewMode = "grid";
  } else if (mode === "audio" || mode === "downloads") {
    viewMode = "list";
  }
  $("gridBtn").classList.toggle("active", viewMode === "grid");
  $("listBtn").classList.toggle("active", viewMode === "list");
}

function apiFetch(url) {
  return fetch(url).then(r => {
    if (r.status === 401) { location.href = "/login"; throw new Error("auth"); }
    if (r.status === 403) { throw new Error("Access denied (outside root)"); }
    if (!r.ok) { throw new Error("Request failed (" + r.status + ")"); }
    return r.json();
  });
}

function navigateBrowse(dir) {
  mode = "browse";
  mediaFolder = null;
  currentDir = (dir || "").replace(/^\/+|\/+$/g, "");
  selectedPaths.clear();
  updateSelectUI();
  showNotice("");
  renderSidebar();
  renderBreadcrumbs();
  count.textContent = "Loading...";

  apiFetch("/api/browse?path=" + encodeURIComponent(currentDir))
    .then(data => {
      rawItems = data.items || [];
      applySmartDefaultView();
      renderCurrentView();
    })
    .catch(e => {
      if (e && e.message === "auth") return;
      showNotice(e.message || "Could not open folder");
      rawItems = [];
      renderCurrentView();
    });
}

function navigateTab(tab) {
  if (tab === "home") { navigateBrowse(""); return; }
  mode = tab;
  mediaFolder = null;
  $("search").value = "";
  selectedPaths.clear();
  updateSelectUI();
  showNotice("");
  renderSidebar();
  renderBreadcrumbs();
  count.textContent = "Scanning...";

  tabPlaylistToken = "";
  folderPlaylistTokens = {};
  apiFetch("/api/files?tab=" + encodeURIComponent(tab))
    .then(data => {
      rawItems = data.items || [];
      tabPlaylistToken = data.playlist_token || "";
      folderPlaylistTokens = data.folder_playlist_tokens || {};
      if (tab === "videos") allVideos = rawItems.slice();
      applySmartDefaultView();
      renderCurrentView();
    })
    .catch(e => {
      if (e && e.message === "auth") return;
      showNotice(e.message || "Could not load files");
      rawItems = [];
      renderCurrentView();
    });
}

/* Media Modal Viewer */
function openItem(item) {
  if (item.is_media_folder) {
    mediaFolder = item.path;
    $("search").value = "";
    selectedPaths.clear();
    updateSelectUI();
    renderBreadcrumbs();
    applySmartDefaultView();
    renderCurrentView();
    return;
  }
  if (item.is_dir) {
    navigateBrowse(item.path);
    return;
  }
  if (item.type === "video" || item.type === "image" || item.type === "audio") {
    const sameType = shown.filter(x => !x.is_dir && x.type === item.type);
    openPreviewFromList(sameType, item.path);
    return;
  }
  if (item.type === "pdf" || item.type === "code" || item.ext === ".txt" || item.ext === ".md") {
    window.open(fileUrl(item.path), "_blank", "noopener");
  } else {
    const a = document.createElement("a");
    a.href = fileUrl(item.path, true);
    a.download = item.name;
    document.body.appendChild(a);
    a.click();
    a.remove();
  }
}

function updateModalWatchBtn() {
  const btn = $("watchToggleBtn");
  const watched = !!(currentVideo && progress[currentVideo.path] && progress[currentVideo.path].watched);
  btn.textContent = watched ? "✓ Watched" : "Mark watched";
  btn.classList.toggle("active", watched);
}

function saveCurrentProgress(forceEnded, useBeacon) {
  if (!currentVideo) return;
  if (!forceEnded && !playerReady) return;
  const existing = progress[currentVideo.path];
  const dur = (player.duration && !isNaN(player.duration)) ? player.duration : ((existing && existing.duration) || 0);
  const t = player.currentTime || 0;
  const now = Math.floor(Date.now() / 1000);

  if (forceEnded || isNearEnd(t, dur)) {
    setProgress(currentVideo.path, { time: 0, duration: dur, watched: true, updated: now }, useBeacon);
  } else if (t >= 5) {
    setProgress(currentVideo.path, { time: Math.floor(t * 10) / 10, duration: dur, watched: false, updated: now }, useBeacon);
  } else if (existing && !existing.watched && existing.time >= 5) {
    setProgress(currentVideo.path, { clear: true }, useBeacon);
  }
  updateModalWatchBtn();
}

function clearPlayerTracks() {
  player.querySelectorAll("track").forEach(tr => tr.remove());
  $("subNote").textContent = "";
}

function stopMedia() {
  if (currentVideo && playerReady && !player.ended) {
    saveCurrentProgress(false, false);
  }
  player.pause();
  clearPlayerTracks();
  player.removeAttribute("src");
  player.load();
  player.style.display = "none";

  imgViewer.removeAttribute("src");
  imgViewer.style.display = "none";

  audioPlayer.pause();
  audioPlayer.removeAttribute("src");
  audioPlayer.load();
  audioStage.style.display = "none";

  currentVideo = null;
  currentModalItem = null;
  playerReady = false;
  pendingSeek = 0;
}

function openPreviewFromList(list, path) {
  const i = list.findIndex(x => x.path === path);
  if (i < 0) return;
  previewList = list;
  openPreviewIndex(i);
}

function openPreviewIndex(i) {
  if (i < 0 || i >= previewList.length) return;
  stopMedia();
  idx = i;
  const item = previewList[i];
  currentModalItem = item;

  $("title").textContent = item.path;
  $("modalDownloadBtn").href = fileUrl(item.path, true, item.token);
  $("modalDownloadBtn").download = item.name;
  $("prev").style.display = i > 0 ? "flex" : "none";
  $("next").style.display = i < previewList.length - 1 ? "flex" : "none";

  const isVid = item.type === "video";
  $("restartBtn").style.display = isVid ? "" : "none";
  $("watchToggleBtn").style.display = isVid ? "" : "none";
  $("resumeNote").textContent = "";
  $("subNote").textContent = "";

  if (isVid) {
    currentVideo = item;
    playerReady = false;
    lastSaveAt = 0;
    const entry = progress[item.path];
    pendingSeek = isContinue(entry) ? entry.time : 0;
    $("resumeNote").textContent = pendingSeek ? "Resumed at " + fmtTime(pendingSeek) : "";
    updateModalWatchBtn();
    player.style.display = "block";
    player.src = fileUrl(item.path);

    const reqPath = item.path;
    apiFetch("/api/subs?path=" + encodeURIComponent(reqPath))
      .then(data => {
        if (!currentVideo || currentVideo.path !== reqPath) return;
        const subs = (data && data.items) || [];
        if (!subs.length) return;
        subs.forEach((s, si) => {
          const tr = document.createElement("track");
          tr.kind = "subtitles";
          tr.label = s.label || "Subtitles";
          tr.src = subUrl(s.path, s.token);
          if (si === 0) tr.default = true;
          player.appendChild(tr);
        });
        $("subNote").textContent = subs.length === 1 ? "CC" : ("CC (" + subs.length + ")");
      })
      .catch(() => {});
  } else if (item.type === "image") {
    imgViewer.style.display = "block";
    imgViewer.src = fileUrl(item.path);
  } else if (item.type === "audio") {
    audioStage.style.display = "flex";
    audioPlayer.src = fileUrl(item.path);
  }

  modal.classList.add("active");
}

function closeModal() {
  stopMedia();
  modal.classList.remove("active");
  idx = -1;
  renderCurrentView();
}

player.addEventListener("loadedmetadata", () => {
  if (pendingSeek > 0) {
    if (!player.duration || pendingSeek < player.duration - 2) player.currentTime = pendingSeek;
    pendingSeek = 0;
  }
  playerReady = true;
});
player.addEventListener("timeupdate", () => {
  if (!playerReady || player.paused) return;
  const now = Date.now();
  if (now - lastSaveAt >= 3000) {
    lastSaveAt = now;
    saveCurrentProgress(false, false);
  }
});
player.addEventListener("pause", () => { if (playerReady && !player.ended) saveCurrentProgress(false, false); });
player.addEventListener("seeked", () => {
  if (playerReady && !player.ended) { lastSaveAt = Date.now(); saveCurrentProgress(false, false); }
});
player.addEventListener("ended", () => {
  if (!currentVideo) return;
  saveCurrentProgress(true, false);
  playerReady = false;
  if (idx + 1 < previewList.length) openPreviewIndex(idx + 1);
  else renderCurrentView();
});
audioPlayer.addEventListener("ended", () => {
  if (idx + 1 < previewList.length) openPreviewIndex(idx + 1);
});

$("restartBtn").onclick = () => {
  if (!currentVideo) return;
  pendingSeek = 0;
  player.currentTime = 0;
  $("resumeNote").textContent = "";
  setProgress(currentVideo.path, { clear: true });
  updateModalWatchBtn();
  player.play().catch(() => {});
};
$("watchToggleBtn").onclick = () => {
  if (!currentVideo) return;
  const entry = progress[currentVideo.path];
  const nextWatched = !(entry && entry.watched);
  const dur = (player.duration && !isNaN(player.duration)) ? player.duration : ((entry && entry.duration) || 0);
  if (nextWatched) {
    player.pause();
    setProgress(currentVideo.path, { time: 0, duration: dur, watched: true, updated: Math.floor(Date.now() / 1000) });
  } else {
    setProgress(currentVideo.path, { clear: true });
  }
  $("resumeNote").textContent = "";
  updateModalWatchBtn();
};

$("modalCopyBtn").onclick = () => copyItemLink(currentModalItem);
$("close").onclick = closeModal;
$("prev").onclick = () => openPreviewIndex(idx - 1);
$("next").onclick = () => openPreviewIndex(idx + 1);
modal.addEventListener("click", e => { if (e.target === modal) closeModal(); });

document.addEventListener("keydown", e => {
  if ($("actionDlg").classList.contains("open")) {
    if (e.key === "Escape") closeActionDlg();
    return;
  }
  if ($("moveDlg").classList.contains("open")) {
    if (e.key === "Escape") closeMoveDlg();
    return;
  }
  if (modal.classList.contains("active")) {
    if (e.key === "Escape") closeModal();
    else if (e.key === "ArrowRight" && (e.shiftKey || !currentVideo)) openPreviewIndex(idx + 1);
    else if (e.key === "ArrowLeft" && (e.shiftKey || !currentVideo)) openPreviewIndex(idx - 1);
    return;
  }
  const tag = (document.activeElement && document.activeElement.tagName) || "";
  if (e.key === "Backspace" && tag !== "INPUT" && tag !== "TEXTAREA") {
    const back = getBackAction();
    if (back) {
      e.preventDefault();
      back.go();
    }
  }
});
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden" && currentVideo && playerReady && !player.ended) saveCurrentProgress(false, true);
});
window.addEventListener("pagehide", () => {
  if (currentVideo && playerReady && !player.ended) saveCurrentProgress(false, true);
});

/* Resumable Chunked Upload Pipeline */
const UPLOAD_CHUNK_BYTES = 2 * 1024 * 1024;
const UPLOAD_CONCURRENCY = 2;
const UPLOAD_AUTO_RETRIES = 4;
const UPLOAD_PROBE_TIMEOUT_MS = 10000;
const UPLOAD_CHUNK_TIMEOUT_MS = 35000;
const UPLOAD_STALL_TIMEOUT_MS = 15000;
const uploadQueue = [];
const activeUploadJobs = new Map();
let uploadActive = 0;
let uploadNeedsRefresh = false;

function reloadAfterUploads() {
  refreshInfo();
  if (mode === "browse") {
    navigateBrowse(currentDir);
  } else {
    const keepFolder = mediaFolder;
    apiFetch("/api/files?tab=" + encodeURIComponent(mode) + "&refresh=1").then(data => {
      rawItems = data.items || [];
      tabPlaylistToken = data.playlist_token || "";
      folderPlaylistTokens = data.folder_playlist_tokens || {};
      if (mode === "videos") allVideos = rawItems.slice();
      mediaFolder = keepFolder;
      renderCurrentView();
    }).catch(() => {});
  }
}

function readBlobBytes(blob) {
  if (blob.arrayBuffer) {
    return blob.arrayBuffer().then(buf => new Uint8Array(buf));
  }
  return new Promise((resolve, reject) => {
    const fr = new FileReader();
    fr.onload = () => resolve(new Uint8Array(fr.result || new ArrayBuffer(0)));
    fr.onerror = () => reject(new Error("Read error"));
    fr.readAsArrayBuffer(blob);
  });
}

async function computeFileFingerprint(file) {
  try {
    const sz = Number(file.size || 0);
    const sample = 65536;
    const head = await readBlobBytes(file.slice(0, Math.min(sz, sample)));
    const tail = sz > sample ? await readBlobBytes(file.slice(Math.max(0, sz - sample), sz)) : new Uint8Array(0);
    let h1 = 0x811c9dc5 >>> 0;
    let h2 = 0x9e3779b9 >>> 0;
    const mix = arr => {
      for (let i = 0; i < arr.length; i++) {
        h1 ^= arr[i];
        h1 = Math.imul(h1, 0x01000193) >>> 0;
        h2 ^= arr[i];
        h2 = Math.imul(h2, 0x85ebca6b) >>> 0;
      }
    };
    mix(head);
    mix(tail);
    return h1.toString(16).padStart(8, "0") + h2.toString(16).padStart(8, "0");
  } catch (e) {
    return "sz" + String(file.size || 0);
  }
}

function uploadMetaQs(job) {
  return (
    "dir=" + encodeURIComponent(job.dir) +
    "&name=" + encodeURIComponent(job.file.name) +
    "&total=" + encodeURIComponent(String(job.total)) +
    "&fp=" + encodeURIComponent(job.fp)
  );
}

function probeUploadOffset(job) {
  const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
  job.probeCtrl = ctrl;
  let timedOut = false;
  const tid = setTimeout(() => {
    timedOut = true;
    if (ctrl) ctrl.abort();
  }, UPLOAD_PROBE_TIMEOUT_MS);

  return fetch("/api/upload/status?" + uploadMetaQs(job), {
    cache: "no-store",
    signal: ctrl ? ctrl.signal : undefined
  })
    .then(r => {
      if (r.status === 401) { location.href = "/login"; throw Object.assign(new Error("auth"), { fatal: true }); }
      if (r.status === 403 || r.status === 400 || r.status === 404) {
        return r.json().catch(() => ({})).then(d => {
          throw Object.assign(new Error((d && d.error) || ("HTTP " + r.status)), { fatal: true });
        });
      }
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    })
    .catch(err => {
      if (job.cancelled) throw Object.assign(new Error("Cancelled"), { cancelled: true });
      if (timedOut) throw new Error("Server timeout");
      if (err && err.fatal) throw err;
      throw new Error((err && err.message && err.message !== "Failed to fetch") ? err.message : "Network error");
    })
    .finally(() => {
      clearTimeout(tid);
      if (job.probeCtrl === ctrl) job.probeCtrl = null;
    });
}

function sendUploadChunk(job, offset, blob) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    job.xhr = xhr;
    let settled = false;
    let stalled = false;
    let stallTimer = null;

    const clearStall = () => {
      if (stallTimer) { clearTimeout(stallTimer); stallTimer = null; }
    };
    const bumpStall = () => {
      clearStall();
      stallTimer = setTimeout(() => {
        if (settled) return;
        stalled = true;
        try { xhr.abort(); } catch (e) {}
      }, UPLOAD_STALL_TIMEOUT_MS);
    };
    const finish = (fn, val) => {
      if (settled) return;
      settled = true;
      clearStall();
      if (job.xhr === xhr) job.xhr = null;
      fn(val);
    };

    const qs = uploadMetaQs(job) + "&offset=" + encodeURIComponent(String(offset));
    xhr.open("POST", "/api/upload?" + qs, true);
    xhr.timeout = UPLOAD_CHUNK_TIMEOUT_MS;
    bumpStall();

    xhr.upload.onprogress = e => {
      if (job.cancelled) return;
      bumpStall();
      if (job.total > 0) {
        const sent = Math.min(job.total, offset + (e.loaded || 0));
        job.task.pct = (sent / job.total) * 100;
        job.task.note = "";
        job.task.err = "";
        renderTasks();
      }
    };
    xhr.onload = () => {
      if (xhr.status === 401) {
        location.href = "/login";
        finish(reject, Object.assign(new Error("auth"), { fatal: true }));
        return;
      }
      let data = {};
      try { data = JSON.parse(xhr.responseText || "{}"); } catch (e) {}
      if (xhr.status >= 200 && xhr.status < 300) {
        finish(resolve, { ok: true, status: xhr.status, data });
        return;
      }
      if (xhr.status === 409 && typeof data.expected_offset === "number") {
        finish(resolve, { ok: false, mismatch: true, expected: data.expected_offset });
        return;
      }
      const err = new Error(data.error || ("HTTP " + xhr.status));
      if (xhr.status === 400 || xhr.status === 403 || xhr.status === 404 || xhr.status === 413) err.fatal = true;
      finish(reject, err);
    };
    xhr.ontimeout = () => finish(reject, new Error("Chunk timeout"));
    xhr.onerror = () => finish(reject, new Error("Network error"));
    xhr.onabort = () => {
      if (stalled && !job.cancelled) {
        finish(reject, new Error("Upload stalled"));
      } else {
        finish(reject, Object.assign(new Error("Cancelled"), { cancelled: true }));
      }
    };
    xhr.send(blob);
  });
}

async function runUploadJob(job) {
  const { task, file } = job;
  task.state = "running";
  task.err = "";
  task.note = "Checking...";
  renderTasks();

  let attempt = 0;
  let announcedResume = false;

  while (!job.cancelled) {
    try {
      task.note = attempt > 0 ? ("Reconnecting (" + attempt + "/" + UPLOAD_AUTO_RETRIES + ")...") : "Checking...";
      renderTasks();
      const st = await probeUploadOffset(job);
      if (job.cancelled) return;
      let offset = Math.max(0, Math.min(job.total, Number(st.uploaded || 0)));
      task.note = "";
      task.err = "";
      if (offset > 0 && job.total > 0) {
        task.pct = (offset / job.total) * 100;
        renderTasks();
        if (!announcedResume) {
          announcedResume = true;
          showToast("Resuming " + file.name + " from " + Math.round(task.pct) + "%");
        }
      } else {
        renderTasks();
      }

      if (job.total === 0) {
        const res = await sendUploadChunk(job, 0, file.slice(0, 0));
        if (!res.ok) throw new Error("Upload failed");
        task.pct = 100;
        task.state = "done";
        task.note = "";
        task.err = "";
        task.cancelFn = null;
        task.retryFn = null;
        activeUploadJobs.delete(job.dedupeKey);
        uploadNeedsRefresh = true;
        renderTasks();
        return;
      }

      while (offset < job.total && !job.cancelled) {
        const end = Math.min(job.total, offset + UPLOAD_CHUNK_BYTES);
        const res = await sendUploadChunk(job, offset, file.slice(offset, end));
        if (job.cancelled) return;
        if (res.mismatch) {
          offset = Math.max(0, Math.min(job.total, res.expected));
          task.pct = (offset / job.total) * 100;
          renderTasks();
          continue;
        }
        attempt = 0;
        offset = (res.data && typeof res.data.uploaded === "number") ? res.data.uploaded : end;
        task.pct = Math.min(100, (offset / job.total) * 100);
        task.note = "";
        task.err = "";
        renderTasks();
        if (res.data && res.data.done) {
          offset = job.total;
          break;
        }
      }

      if (!job.cancelled) {
        task.pct = 100;
        task.state = "done";
        task.note = "";
        task.err = "";
        task.cancelFn = null;
        task.retryFn = null;
        activeUploadJobs.delete(job.dedupeKey);
        uploadNeedsRefresh = true;
        renderTasks();
      }
      return;
    } catch (err) {
      if (job.cancelled || (err && err.cancelled)) return;
      if (err && err.message === "auth") return;
      const reason = (err && err.message) ? err.message : "Connection lost";
      if (err && err.fatal) {
        task.state = "error";
        task.err = reason;
        task.note = "";
        task.cancelFn = null;
        task.retryFn = null;
        activeUploadJobs.delete(job.dedupeKey);
        renderTasks();
        return;
      }
      attempt++;
      if (attempt <= UPLOAD_AUTO_RETRIES) {
        const waitMs = attempt === 1 ? 1000 : (attempt === 2 ? 2000 : (attempt === 3 ? 4000 : 6000));
        task.note = "Retry " + attempt + "/" + UPLOAD_AUTO_RETRIES;
        task.err = reason;
        renderTasks();
        await new Promise(r => setTimeout(r, waitMs));
        continue;
      }
      task.state = "paused";
      task.note = "";
      task.err = reason;
      renderTasks();
      return;
    }
  }
}

function pumpUploads() {
  while (uploadActive < UPLOAD_CONCURRENCY && uploadQueue.length) {
    const job = uploadQueue.shift();
    if (job.cancelled) continue;
    uploadActive++;
    runUploadJob(job).finally(() => {
      uploadActive--;
      if (uploadQueue.length) {
        pumpUploads();
      } else if (uploadActive === 0 && uploadNeedsRefresh) {
        uploadNeedsRefresh = false;
        reloadAfterUploads();
      }
      renderTasks();
    });
  }
}

function cancelUploadJob(job) {
  job.cancelled = true;
  if (job.probeCtrl) {
    try { job.probeCtrl.abort(); } catch (e) {}
  }
  if (job.xhr) {
    try { job.xhr.abort(); } catch (e) {}
  }
  const qi = uploadQueue.indexOf(job);
  if (qi > -1) uploadQueue.splice(qi, 1);
  activeUploadJobs.delete(job.dedupeKey);
  job.task.state = "error";
  job.task.err = "Cancelled";
  job.task.note = "";
  job.task.retryFn = null;
  job.task.cancelFn = null;
  fetch("/api/upload/cancel?" + uploadMetaQs(job), { method: "POST" }).catch(() => {});
  renderTasks();
}

async function uploadFiles(fileList) {
  if (serverInfo.upload === false) { showToast("Uploads are disabled"); return; }
  const files = Array.from(fileList || []);
  if (!files.length) return;
  const targetDir = mode === "browse" ? currentDir : (mediaFolder || "");
  $("tasksPopover").classList.add("open");

  for (const file of files) {
    const fp = await computeFileFingerprint(file);
    const dedupeKey = targetDir + "|" + file.name + "|" + Number(file.size || 0) + "|" + fp;
    const existing = activeUploadJobs.get(dedupeKey);
    if (existing && !existing.cancelled) {
      if (existing.task.state === "paused" && existing.task.retryFn) {
        showToast("Resuming " + file.name);
        existing.task.retryFn();
      } else if (existing.task.state === "running" || existing.task.state === "queued") {
        showToast(file.name + " is already uploading");
      }
      continue;
    }

    const task = { id: taskSeq++, name: "Upload: " + file.name, pct: 0, state: "queued", err: "", note: "" };
    const job = {
      file,
      dir: targetDir,
      total: Number(file.size || 0),
      fp,
      dedupeKey,
      task,
      xhr: null,
      probeCtrl: null,
      cancelled: false
    };
    activeUploadJobs.set(dedupeKey, job);
    task.retryFn = () => {
      if (job.cancelled || task.state === "running" || task.state === "queued") return;
      task.state = "queued";
      task.err = "";
      task.note = "";
      uploadQueue.push(job);
      renderTasks();
      pumpUploads();
    };
    task.cancelFn = () => cancelUploadJob(job);
    tasks.push(task);
    uploadQueue.push(job);
  }
  renderTasks();
  pumpUploads();
}


/* File Management (--rw) */
let actionDlgResolve = null;

function closeActionDlg() {
  $("actionDlg").classList.remove("open");
  actionDlgResolve = null;
}

function openActionDlg(opts) {
  $("actionDlgTitle").textContent = opts.title || "";
  $("actionDlgDesc").textContent = opts.desc || "";
  const inp = $("actionDlgInput");
  if (opts.input) {
    inp.style.display = "";
    inp.value = opts.value || "";
    inp.placeholder = opts.placeholder || "";
  } else {
    inp.style.display = "none";
    inp.value = "";
  }
  const listEl = $("actionDlgList");
  if (opts.previewLines && opts.previewLines.length) {
    listEl.style.display = "";
    listEl.textContent = opts.previewLines.join("\n");
  } else {
    listEl.style.display = "none";
    listEl.textContent = "";
  }
  const okBtn = $("actionDlgOk");
  okBtn.textContent = opts.okLabel || "Confirm";
  okBtn.className = "tool-btn " + (opts.danger ? "danger" : "primary");
  actionDlgResolve = opts.onConfirm || null;
  $("actionDlg").classList.add("open");
  if (opts.input) {
    setTimeout(() => {
      inp.focus();
      if (opts.selectStem) {
        const dot = inp.value.lastIndexOf(".");
        if (dot > 0) inp.setSelectionRange(0, dot);
        else inp.select();
      } else {
        inp.select();
      }
    }, 20);
  }
}

$("actionDlgCancel").onclick = closeActionDlg;
$("actionDlg").addEventListener("click", e => { if (e.target === $("actionDlg")) closeActionDlg(); });
$("actionDlgForm").addEventListener("submit", e => {
  e.preventDefault();
  const fn = actionDlgResolve;
  const val = $("actionDlgInput").value.trim();
  closeActionDlg();
  if (fn) fn(val);
});

function apiPostJson(url, payload) {
  return fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  }).then(r => {
    if (r.status === 401) { location.href = "/login"; throw new Error("auth"); }
    return r.json().catch(() => ({})).then(data => {
      if (!r.ok) throw new Error((data && data.error) || ("HTTP " + r.status));
      return data;
    });
  });
}

function reloadAfterMutation() {
  selectMode = false;
  selectedPaths.clear();
  updateSelectUI();
  apiFetch("/api/info?refresh=1").then(info => {
    serverInfo = info;
    renderSidebar();
  }).catch(() => {});
  if (mode === "browse") {
    navigateBrowse(currentDir);
  } else {
    const keepFolder = mediaFolder;
    apiFetch("/api/files?tab=" + encodeURIComponent(mode) + "&refresh=1").then(data => {
      rawItems = data.items || [];
      tabPlaylistToken = data.playlist_token || "";
      folderPlaylistTokens = data.folder_playlist_tokens || {};
      if (mode === "videos") allVideos = rawItems.slice();
      mediaFolder = keepFolder;
      renderCurrentView();
    }).catch(() => {});
  }
}

function openNewFolderDialog() {
  if (!serverInfo.read_write) { showToast("Read-only mode"); return; }
  const targetDir = mode === "browse" ? currentDir : (mediaFolder || "");
  openActionDlg({
    title: "New folder",
    desc: "Create inside: /" + (targetDir || ""),
    input: true,
    placeholder: "Folder name",
    okLabel: "Create",
    onConfirm: name => {
      if (!name) return;
      apiPostJson("/api/mkdir", { dir: targetDir, name })
        .then(res => {
          showToast("Created folder: " + (res.name || name));
          reloadAfterMutation();
        })
        .catch(e => { if (e.message !== "auth") showToast(e.message || "Could not create folder"); });
    }
  });
}

function openRenameDialog(item) {
  if (!serverInfo.read_write || !item || !item.path) return;
  openActionDlg({
    title: "Rename",
    desc: item.path,
    input: true,
    value: item.name,
    selectStem: !item.is_dir,
    okLabel: "Rename",
    onConfirm: newName => {
      if (!newName || newName === item.name) return;
      apiPostJson("/api/rename", { path: item.path, new_name: newName })
        .then(res => {
          if (progress[item.path] && res.path) {
            progress[res.path] = progress[item.path];
            delete progress[item.path];
            saveLocal();
          }
          showToast("Renamed to " + (res.name || newName));
          reloadAfterMutation();
        })
        .catch(e => { if (e.message !== "auth") showToast(e.message || "Rename failed"); });
    }
  });
}

function openDeleteDialog(items) {
  if (!serverInfo.read_write || !items || !items.length) return;
  const paths = items.map(x => x.path);
  const preview = items.slice(0, 8).map(x => (x.is_dir ? "[DIR] " : "") + x.name);
  if (items.length > 8) preview.push("...and " + (items.length - 8) + " more");
  openActionDlg({
    title: "Move to .trash/?",
    desc: "Selected " + items.length + (items.length === 1 ? " item will be moved to .trash/ (symlinks are unlinked without touching their targets)." : " items will be moved to .trash/ (symlinks are unlinked without touching their targets)."),
    input: false,
    previewLines: preview,
    okLabel: "Move to .trash/",
    danger: true,
    onConfirm: () => {
      apiPostJson("/api/delete", { paths })
        .then(res => {
          paths.forEach(p => { delete progress[p]; });
          saveLocal();
          const n = ((res.trashed && res.trashed.length) || 0) + ((res.unlinked && res.unlinked.length) || 0);
          showToast("Moved " + n + (n === 1 ? " item" : " items") + " to .trash/");
          reloadAfterMutation();
        })
        .catch(e => { if (e.message !== "auth") showToast(e.message || "Delete failed"); });
    }
  });
}

let moveState = { items: [], dirs: [], selectedDir: "" };

function closeMoveDlg() {
  $("moveDlg").classList.remove("open");
}

function isMoveTargetBlocked(dirPath) {
  return moveState.items.some(it => {
    if (!it.is_dir) return false;
    return dirPath === it.path || dirPath.startsWith(it.path + "/");
  });
}

function renderMoveDirList() {
  const q = $("moveDlgFilter").value.trim().toLowerCase();
  const listEl = $("moveDlgList");
  listEl.innerHTML = "";
  const filtered = moveState.dirs.filter(d => {
    const label = d ? "/" + d : "/ (Home)";
    return !q || label.toLowerCase().includes(q);
  });
  if (!filtered.length) {
    const empty = document.createElement("div");
    empty.className = "task-status";
    empty.style.padding = "10px";
    empty.textContent = "No matching folders";
    listEl.appendChild(empty);
    return;
  }
  filtered.forEach(d => {
    const btn = document.createElement("button");
    btn.type = "button";
    const blocked = isMoveTargetBlocked(d);
    btn.className = "dlg-dir-row" + (moveState.selectedDir === d ? " selected" : "");
    btn.disabled = blocked;
    btn.innerHTML = iconSvg("folder", 18) + '<span class="dlg-dir-path"></span>';
    btn.querySelector(".dlg-dir-path").textContent = d ? "/" + d : "/ (" + (serverInfo.root_name || "Home") + ")";
    btn.onclick = () => {
      moveState.selectedDir = d;
      renderMoveDirList();
    };
    listEl.appendChild(btn);
  });
}

function openMoveDialog(items) {
  if (!serverInfo.read_write || !items || !items.length) return;
  moveState.items = items;
  moveState.selectedDir = mode === "browse" ? currentDir : (mediaFolder || "");
  $("moveDlgTitle").textContent = "Move " + items.length + (items.length === 1 ? " item" : " items");
  $("moveDlgDesc").textContent = items.length === 1 ? items[0].name : (items.length + " selected items");
  $("moveDlgFilter").value = "";
  $("moveDlgList").innerHTML = '<div class="task-status" style="padding:10px">Loading folders...</div>';
  $("moveDlg").classList.add("open");
  apiFetch("/api/dirs")
    .then(data => {
      moveState.dirs = (data && data.dirs) || [""];
      if (isMoveTargetBlocked(moveState.selectedDir)) moveState.selectedDir = "";
      renderMoveDirList();
    })
    .catch(e => {
      if (e.message !== "auth") showToast(e.message || "Could not load folders");
      closeMoveDlg();
    });
}

$("moveDlgFilter").addEventListener("input", renderMoveDirList);
$("moveDlgCancel").onclick = closeMoveDlg;
$("moveDlg").addEventListener("click", e => { if (e.target === $("moveDlg")) closeMoveDlg(); });
$("moveDlgOk").onclick = () => {
  const targetDir = moveState.selectedDir;
  if (isMoveTargetBlocked(targetDir)) {
    showToast("Cannot move a folder into itself");
    return;
  }
  const paths = moveState.items.map(x => x.path);
  closeMoveDlg();
  apiPostJson("/api/move", { paths, target_dir: targetDir })
    .then(res => {
      (res.moved || []).forEach(m => {
        if (m.from && m.to && progress[m.from]) {
          progress[m.to] = progress[m.from];
          delete progress[m.from];
        }
      });
      saveLocal();
      const n = (res.moved && res.moved.length) || 0;
      const destLabel = targetDir ? "/" + targetDir : "/";
      showToast(n ? ("Moved " + n + (n === 1 ? " item" : " items") + " to " + destLabel) : "Already in " + destLabel);
      reloadAfterMutation();
    })
    .catch(e => { if (e.message !== "auth") showToast(e.message || "Move failed"); });
};

function getSelectedItemObjects() {
  return Array.from(selectedPaths)
    .map(p => shown.find(x => x.path === p) || rawItems.find(x => x.path === p))
    .filter(Boolean);
}

$("newFolderBtn").onclick = openNewFolderDialog;
$("bulkRenameBtn").onclick = () => {
  const sel = getSelectedItemObjects();
  if (sel.length === 1) openRenameDialog(sel[0]);
};
$("bulkMoveBtn").onclick = () => {
  const sel = getSelectedItemObjects();
  if (sel.length) openMoveDialog(sel);
};
$("bulkDeleteBtn").onclick = () => {
  const sel = getSelectedItemObjects();
  if (sel.length) openDeleteDialog(sel);
};

/* Controls & Events */
function closeSidebar() {
  $("sidebar").classList.remove("open");
  $("backdrop").classList.remove("open");
}
$("menuBtn").onclick = () => {
  $("sidebar").classList.toggle("open");
  $("backdrop").classList.toggle("open");
};
$("backdrop").onclick = closeSidebar;

document.querySelectorAll(".nav-item[data-tab]").forEach(btn => {
  btn.onclick = () => {
    closeSidebar();
    navigateTab(btn.dataset.tab);
  };
});

$("gridBtn").onclick = () => setViewMode("grid", true);
$("listBtn").onclick = () => setViewMode("list", true);
$("refreshBtn").onclick = () => {
  apiFetch("/api/info?refresh=1").then(info => {
    serverInfo = info;
    renderSidebar();
  }).catch(() => {});
  if (mode === "browse") {
    navigateBrowse(currentDir);
  } else {
    const keepFolder = mediaFolder;
    apiFetch("/api/files?tab=" + encodeURIComponent(mode) + "&refresh=1").then(data => {
      rawItems = data.items || [];
      tabPlaylistToken = data.playlist_token || "";
      folderPlaylistTokens = data.folder_playlist_tokens || {};
      if (mode === "videos") allVideos = rawItems.slice();
      mediaFolder = keepFolder;
      renderCurrentView();
      showToast("Refreshed");
    }).catch(() => {});
  }
};
$("blurBtn").onclick = () => {
  const next = !document.body.classList.contains("blur-on");
  applyBlurState(next);
  showToast(next ? "Blur enabled" : "Blur disabled");
};

$("grpFoldersBtn").onclick = () => {
  mediaGroupByFolder = true;
  mediaFolder = null;
  selectedPaths.clear();
  updateSelectUI();
  renderBreadcrumbs();
  applySmartDefaultView();
  renderCurrentView();
};
$("grpAllBtn").onclick = () => {
  mediaGroupByFolder = false;
  mediaFolder = null;
  selectedPaths.clear();
  updateSelectUI();
  renderBreadcrumbs();
  applySmartDefaultView();
  renderCurrentView();
};

$("sortBtn").onclick = e => {
  e.stopPropagation();
  $("tasksPopover").classList.remove("open");
  $("sortMenu").classList.toggle("open");
};
document.querySelectorAll("#sortMenu .drop-item").forEach(btn => {
  btn.onclick = () => setSort(btn.dataset.sort);
});

$("search").addEventListener("input", renderCurrentView);

$("selectModeBtn").onclick = () => {
  selectMode = !selectMode;
  if (!selectMode) selectedPaths.clear();
  updateSelectUI();
  renderCurrentView();
};
$("cancelSelectBtn").onclick = () => {
  selectMode = false;
  selectedPaths.clear();
  updateSelectUI();
  renderCurrentView();
};
$("selectAllBtn").onclick = () => {
  const selectable = shown.filter(isItemSelectable);
  const allChecked = selectable.length > 0 && selectable.every(x => selectedPaths.has(x.path));
  if (allChecked) selectedPaths.clear();
  else selectable.forEach(x => selectedPaths.add(x.path));
  updateSelectUI();
  renderCurrentView();
};
$("bulkWatchBtn").onclick = () => {
  const now = Math.floor(Date.now() / 1000);
  selectedPaths.forEach(p => {
    const it = shown.find(x => x.path === p);
    if (it && it.type === "video") {
      const cur = progress[p];
      setProgress(p, { time: 0, duration: (cur && cur.duration) || 0, watched: true, updated: now });
    }
  });
  showToast("Marked selected videos as watched");
  renderCurrentView();
};
$("zipDownloadBtn").onclick = () => {
  const paths = getSelectedItemObjects().filter(x => !x.is_dir).map(x => x.path);
  if (!paths.length) { showToast("Select at least one file to ZIP"); return; }
  const task = { id: taskSeq++, name: "ZIP (" + paths.length + " files)", pct: 40, state: "running", err: "" };
  tasks.push(task);
  renderTasks();
  fetch("/api/zip", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ paths })
  })
    .then(r => {
      if (r.status === 401) { location.href = "/login"; throw new Error("auth"); }
      if (!r.ok) throw new Error("ZIP failed");
      return r.blob();
    })
    .then(blob => {
      const u = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = u;
      a.download = "files.zip";
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(u), 5000);
      task.pct = 100;
      task.state = "done";
      renderTasks();
    })
    .catch(e => {
      if (e && e.message === "auth") return;
      task.state = "error";
      task.err = "Failed";
      renderTasks();
    });
};

$("m3uCopyBtn").onclick = () => {
  const rel = currentPlaylistUrl(false);
  if (!rel) return;
  const fullUrl = location.origin + rel;
  const msg = rel.includes("token=") ? "Signed M3U playlist link copied" : "M3U playlist link copied";
  copyTextWithToast(fullUrl, msg);
};

$("uploadBtn").onclick = () => {
  if (serverInfo.upload === false) { showToast("Uploads are disabled"); return; }
  $("uploadInput").click();
};
$("uploadInput").onchange = e => {
  uploadFiles(e.target.files);
  e.target.value = "";
};

const contentEl = $("content");
contentEl.addEventListener("dragover", e => {
  e.preventDefault();
  if (serverInfo.upload !== false) contentEl.classList.add("dragover");
});
contentEl.addEventListener("dragleave", e => { if (e.target === contentEl) contentEl.classList.remove("dragover"); });
contentEl.addEventListener("drop", e => {
  e.preventDefault();
  contentEl.classList.remove("dragover");
  if (serverInfo.upload === false) { showToast("Uploads are disabled"); return; }
  if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) uploadFiles(e.dataTransfer.files);
});

$("tasksBtn").onclick = e => {
  e.stopPropagation();
  $("sortMenu").classList.remove("open");
  $("tasksPopover").classList.toggle("open");
};
$("clearTasksBtn").onclick = () => {
  for (let i = tasks.length - 1; i >= 0; i--) {
    if (tasks[i].state === "done" || tasks[i].state === "error") tasks.splice(i, 1);
  }
  renderTasks();
};
document.addEventListener("click", e => {
  if (!$("tasksPopover").contains(e.target) && !e.target.closest("#tasksBtn")) {
    $("tasksPopover").classList.remove("open");
  }
  if (!$("sortMenu").contains(e.target) && !e.target.closest("#sortBtn")) {
    $("sortMenu").classList.remove("open");
  }
});

function refreshInfo() {
  return apiFetch("/api/info").then(info => {
    serverInfo = info;
    renderSidebar();
  }).catch(() => {});
}

setSort("new");

/* Bootstrap */
Promise.all([
  apiFetch("/api/info"),
  apiFetch("/api/progress").catch(() => ({ root: "local", items: {}, has_file: false })),
  apiFetch("/api/files?tab=videos").catch(() => ({ items: [] }))
]).then(([info, prog, vids]) => {
  serverInfo = info;
  rootId = prog.root || info.root_id || "local";
  if (prog.has_file || (prog.items && Object.keys(prog.items).length > 0)) {
    progress = prog.items || {};
    saveLocal();
  } else {
    progress = loadLocal();
  }
  allVideos = vids.items || [];
  renderSidebar();
  navigateBrowse("");
}).catch(e => {
  if (e && e.message === "auth") return;
  count.textContent = "Could not load files";
});
</script>
</body>
</html>
"""


def file_ext(name):
    return os.path.splitext(name)[1].lower()


def is_video(path):
    return file_ext(path) in VIDEO_EXTS


def is_audio(path):
    return file_ext(path) in AUDIO_EXTS


def is_image(path):
    return file_ext(path) in IMAGE_EXTS


def file_kind(name):
    ext = file_ext(name)
    if ext in VIDEO_EXTS:
        return "video"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in AUDIO_EXTS:
        return "audio"
    if ext == ".apk":
        return "apk"
    if ext == ".pdf":
        return "pdf"
    if ext in ARCHIVE_EXTS:
        return "archive"
    if ext in DOC_EXTS:
        return "doc"
    if ext in CODE_EXTS:
        return "code"
    return "file"


def inside_root(path):
    try:
        return os.path.commonpath([ROOT, path]) == ROOT
    except ValueError:
        return False


def resolve_safe(rel_path):
    """
    Root Lock (Security):
    Resolve requested_path against ROOT. If resolved escapes ROOT or touches
    hidden dot-files/folders (like .cache, .git, .gallery_progress.json),
    return (False, None) so the caller returns 403 Forbidden.
    """
    if rel_path is None or "\x00" in rel_path:
        return False, None
    cleaned = rel_path.replace("\\", "/").strip("/")
    parts = [p for p in cleaned.split("/") if p]
    for p in parts:
        if p in (".", "..") or p.startswith("."):
            return False, None
    candidate = os.path.join(ROOT, *parts) if parts else ROOT
    resolved = os.path.realpath(candidate)
    if not inside_root(resolved):
        return False, None
    return True, resolved


def validate_entry_name(raw_name):
    """Validate a single file/folder name for mkdir or rename (no slashes, no hidden dotfiles)."""
    if not isinstance(raw_name, str):
        return None
    name = raw_name.strip()
    if (
        not name
        or len(name) > 255
        or "/" in name
        or "\\" in name
        or "\x00" in name
        or name in (".", "..")
        or name.startswith(".")
    ):
        return None
    return name


def resolve_safe_entry(rel_path):
    """
    Root Lock for mutations (delete / rename / move):
    Validate the parent directory with realpath, but DO NOT dereference the leaf
    entry itself so symlink operations never follow and wipe/rename targets.
    Refuses ROOT, empty paths, traversal, and hidden dotfiles/folders.
    Returns (ok, raw_path, parent_real, rel_norm).
    """
    if not isinstance(rel_path, str) or "\x00" in rel_path:
        return False, None, None, None
    cleaned = rel_path.replace("\\", "/").strip("/")
    parts = [p for p in cleaned.split("/") if p]
    if not parts:
        return False, None, None, None
    for p in parts:
        if p in (".", "..") or p.startswith("."):
            return False, None, None, None
    parent_parts = parts[:-1]
    leaf = parts[-1]
    parent_cand = os.path.join(ROOT, *parent_parts) if parent_parts else ROOT
    parent_real = os.path.realpath(parent_cand)
    if not inside_root(parent_real) or not os.path.isdir(parent_real):
        return False, None, None, None
    raw_path = os.path.join(parent_real, leaf)
    rel_norm = os.path.relpath(raw_path, ROOT).replace(os.sep, "/")
    return True, raw_path, parent_real, rel_norm


def remap_progress_paths(old_rel, new_rel=None):
    """Update or clear watch-progress keys when a file or folder is renamed/moved/deleted."""
    with PROGRESS_LOCK:
        store = load_progress()
        if not store:
            return
        changed = False
        prefix = old_rel + "/"
        for k in list(store.keys()):
            if k == old_rel:
                val = store.pop(k)
                if new_rel:
                    store[new_rel] = val
                changed = True
            elif k.startswith(prefix):
                val = store.pop(k)
                if new_rel:
                    store[new_rel + "/" + k[len(prefix):]] = val
                changed = True
        if changed:
            save_progress(store)


def move_entry_safe(src_raw, dst_raw):
    """Move a file, folder, or symlink atomically without dereferencing symlinks."""
    try:
        os.rename(src_raw, dst_raw)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        if os.path.islink(src_raw):
            os.symlink(os.readlink(src_raw), dst_raw)
            os.unlink(src_raw)
        elif os.path.isdir(src_raw):
            shutil.copytree(src_raw, dst_raw, symlinks=True)
            shutil.rmtree(src_raw)
        else:
            shutil.copy2(src_raw, dst_raw)
            os.unlink(src_raw)


def trash_entry_path(name):
    trash_dir = os.path.join(ROOT, TRASH_REL)
    os.makedirs(trash_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = f"{stamp}-{name}"
    cand = os.path.join(trash_dir, base)
    if not os.path.lexists(cand):
        return cand, base
    stem, ext = os.path.splitext(name)
    for n in range(1, 10000):
        cand_name = f"{stamp}-{stem} ({n}){ext}"
        cand = os.path.join(trash_dir, cand_name)
        if not os.path.lexists(cand):
            return cand, cand_name
    return None, None


def list_all_dirs():
    """Return sorted relative directory paths inside ROOT (for the Move picker)."""
    dirs_out = [""]
    for d, dirs, _ in os.walk(ROOT):
        kept = []
        for name in dirs:
            if name.startswith("."):
                continue
            cand = os.path.join(d, name)
            if os.path.islink(cand):
                continue
            real = os.path.realpath(cand)
            if not inside_root(real):
                continue
            kept.append(name)
            rel = os.path.relpath(cand, ROOT).replace(os.sep, "/")
            dirs_out.append(rel)
        kept.sort(key=_nat_key)
        dirs[:] = kept
    dirs_out.sort(key=lambda p: (0 if p == "" else 1, _nat_key(p)))
    return dirs_out


def make_password():
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(8))


def check_password(candidate):
    if PASSWORD is None or not isinstance(candidate, str):
        return False
    return hmac.compare_digest(candidate.encode("utf-8"), PASSWORD.encode("utf-8"))


def make_session_token():
    nonce = secrets.token_urlsafe(24)
    sig = hmac.new(SESSION_KEY, nonce.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{nonce}.{sig}"


def verify_session_token(token):
    if not token or "." not in token:
        return False
    nonce, sig = token.split(".", 1)
    if not nonce or not sig:
        return False
    expected = hmac.new(SESSION_KEY, nonce.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig.encode("utf-8"), expected.encode("utf-8"))


def make_file_token(rel_path):
    return hmac.new(SESSION_KEY, ("file:" + rel_path).encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def verify_file_token(rel_path, token):
    if not token or not isinstance(token, str):
        return False
    expected = make_file_token(rel_path)
    return hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))


def make_playlist_token(tab, scope_dir=None):
    scope = "*" if scope_dir is None else scope_dir
    msg = f"playlist:{tab}:{scope}"
    return hmac.new(SESSION_KEY, msg.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def verify_playlist_token(tab, scope_dir, token):
    if not token or not isinstance(token, str):
        return False
    expected = make_playlist_token(tab, scope_dir)
    return hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))


def _nat_key(text):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", text)]


def build_m3u_playlist(items, base_url, sort_by="name"):
    ordered = list(items)
    if sort_by == "name_desc":
        ordered.sort(key=lambda x: _nat_key(x["name"]), reverse=True)
    elif sort_by == "new":
        ordered.sort(key=lambda x: x.get("mtime", 0), reverse=True)
    elif sort_by == "old":
        ordered.sort(key=lambda x: x.get("mtime", 0))
    elif sort_by == "big":
        ordered.sort(key=lambda x: x.get("size", 0), reverse=True)
    elif sort_by == "small":
        ordered.sort(key=lambda x: x.get("size", 0))
    else:
        ordered.sort(key=lambda x: (_nat_key(x["path"]), _nat_key(x["name"])))

    lines = ["#EXTM3U"]
    for item in ordered:
        dur = item.get("duration")
        dur_sec = int(round(dur)) if isinstance(dur, (int, float)) and dur > 0 else -1
        title = item["name"].replace("\r", " ").replace("\n", " ")
        encoded_path = "/".join(quote(seg, safe="") for seg in item["path"].split("/"))
        url = f"{base_url}/f/{encoded_path}"
        if PASSWORD is not None:
            url += "?token=" + quote(make_file_token(item["path"]), safe="")
        lines.append(f"#EXTINF:{dur_sec},{title}")
        lines.append(url)
    return ("\n".join(lines) + "\n").encode("utf-8")


def progress_path():
    return os.path.join(ROOT, PROGRESS_FILE)


def load_progress():
    try:
        with open(progress_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_progress(data):
    target = progress_path()
    tmp = target + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, separators=(",", ":"))
        os.replace(tmp, target)
        return True
    except OSError:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return False


def _ensure_dur_cache_loaded():
    global DUR_CACHE, DUR_CACHE_ROOT
    if DUR_CACHE_ROOT == ROOT:
        return
    DUR_CACHE_ROOT = ROOT
    DUR_CACHE = {}
    target = os.path.join(ROOT, DUR_CACHE_REL)
    try:
        with open(target, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            DUR_CACHE = data
    except (OSError, json.JSONDecodeError):
        pass


def _save_dur_cache():
    target = os.path.join(ROOT, DUR_CACHE_REL)
    tmp = target + f".{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(DUR_CACHE, f, separators=(",", ":"))
        os.replace(tmp, target)
    except OSError:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def get_cached_duration(rel_path, mtime):
    key = f"{rel_path}:{mtime}"
    with DUR_CACHE_LOCK:
        _ensure_dur_cache_loaded()
        val = DUR_CACHE.get(key)
    return val if isinstance(val, (int, float)) and val > 0 else None


def probe_video_duration(src_path, rel_path, mtime):
    cached = get_cached_duration(rel_path, mtime)
    if cached is not None:
        return cached
    if not FFPROBE_BIN:
        return None
    try:
        res = subprocess.run(
            [
                FFPROBE_BIN,
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                src_path,
            ],
            capture_output=True,
            text=True,
            timeout=8,
        )
        if res.returncode == 0:
            val = float((res.stdout or "").strip())
            if val > 0 and val < 86400 * 7:
                dur = round(val, 1)
                key = f"{rel_path}:{mtime}"
                with DUR_CACHE_LOCK:
                    _ensure_dur_cache_loaded()
                    DUR_CACHE[key] = dur
                    _save_dur_cache()
                return dur
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return None


def thumb_cache_path(rel_path, mtime):
    raw_key = f"{rel_path}:{mtime}"
    cache_key = hashlib.sha256(raw_key.encode("utf-8", "replace")).hexdigest()[:24]
    return os.path.join(ROOT, THUMB_CACHE_REL, cache_key + ".jpg")


def generate_thumb_ffmpeg(src_path, dst_path, kind, duration=None):
    """Generate a JPEG thumbnail into .cache/thumbs/<key>.jpg if ffmpeg is installed."""
    if not FFMPEG_BIN:
        return False
    cache_dir = os.path.dirname(dst_path)
    try:
        os.makedirs(cache_dir, exist_ok=True)
    except OSError:
        return False

    tmp = dst_path + f".{os.getpid()}.{threading.get_ident()}.tmp.jpg"
    commands = []
    if kind == "video":
        seek_sec = 5
        if duration and duration > 1:
            seek_sec = min(15, max(1, int(duration * 0.12)))
        commands = [
            [FFMPEG_BIN, "-y", "-v", "error", "-ss", str(seek_sec), "-i", src_path, "-vframes", "1", "-vf", "thumbnail=48,scale=320:-2", "-q:v", "5", tmp],
            [FFMPEG_BIN, "-y", "-v", "error", "-ss", "0.5", "-i", src_path, "-vframes", "1", "-vf", "scale=320:-2", "-q:v", "5", tmp],
            [FFMPEG_BIN, "-y", "-v", "error", "-i", src_path, "-vframes", "1", "-vf", "scale=320:-2", "-q:v", "5", tmp],
        ]
    elif kind == "image":
        commands = [
            [FFMPEG_BIN, "-y", "-v", "error", "-i", src_path, "-vframes", "1", "-vf", "scale='min(320,iw)':-2", "-q:v", "5", tmp],
        ]
    else:
        return False

    with THUMB_SEM:
        if os.path.isfile(dst_path):
            return True
        try:
            for cmd in commands:
                res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
                if res.returncode == 0 and os.path.isfile(tmp) and os.path.getsize(tmp) > 0:
                    os.replace(tmp, dst_path)
                    return True
        except (OSError, subprocess.TimeoutExpired):
            pass
        finally:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
    return False


def find_subtitles(video_full_path):
    """Find matching sidecar .vtt or .srt subtitle files in the same folder."""
    parent = os.path.dirname(video_full_path)
    stem = os.path.splitext(os.path.basename(video_full_path))[0].lower()
    if not stem:
        return []
    found = []
    try:
        entries = list(os.scandir(parent))
    except OSError:
        return []
    for e in entries:
        if e.name.startswith("."):
            continue
        ext = file_ext(e.name)
        if ext not in SUB_EXTS:
            continue
        sub_stem = os.path.splitext(e.name)[0]
        sub_low = sub_stem.lower()
        if sub_low != stem and not sub_low.startswith(stem + "."):
            continue
        full = os.path.realpath(e.path)
        if not inside_root(full) or not os.path.isfile(full):
            continue
        rel = os.path.relpath(full, ROOT).replace(os.sep, "/")
        suffix = sub_stem[len(stem):].lstrip(".").strip()
        label = suffix if suffix else "Subtitles"
        item = {
            "path": rel,
            "label": label,
            "ext": ext,
        }
        if PASSWORD is not None:
            item["token"] = make_file_token(rel)
        found.append((0 if sub_low == stem else 1, 0 if ext == ".vtt" else 1, label.lower(), item))
    found.sort(key=lambda x: (x[0], x[1], x[2]))
    return [x[3] for x in found]


def srt_to_vtt(raw_bytes):
    """Convert .srt subtitle bytes to WebVTT bytes on the fly."""
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw_bytes.decode("latin-1", "replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"(\d{1,2}:\d{2}:\d{2}),(\d{3})", r"\1.\2", text)
    text = re.sub(r"(\d{1,2}:\d{2}),(\d{3})", r"\1.\2", text)
    return ("WEBVTT\n\n" + text.lstrip()).encode("utf-8")


def invalidate_scan_cache():
    with SCAN_CACHE_LOCK:
        SCAN_CACHE.clear()


def find_bookmark_dir(name):
    """Find a top-level folder under ROOT matching bookmark name (case-insensitive)."""
    try:
        entries = list(os.scandir(ROOT))
    except OSError:
        return None
    low = name.lower()
    alts = {low}
    if low == "download":
        alts.add("downloads")
    for e in entries:
        if e.name.startswith("."):
            continue
        if e.name.lower() in alts and e.is_dir():
            ok, resolved = resolve_safe(e.name)
            if ok and resolved:
                return e.name
    return None


def get_disk_info():
    try:
        du = shutil.disk_usage(ROOT)
        return {"total": du.total, "used": du.used, "free": du.free}
    except OSError:
        return None


def make_entry(full_path, name, is_dir, st, items_count=None, rel_override=None):
    rel = rel_override if rel_override is not None else os.path.relpath(full_path, ROOT).replace(os.sep, "/")
    if is_dir:
        return {
            "name": name,
            "path": rel,
            "is_dir": True,
            "type": "folder",
            "ext": "",
            "size": 0,
            "mtime": st.st_mtime,
            "items_count": items_count,
        }
    kind = file_kind(name)
    entry = {
        "name": name,
        "path": rel,
        "is_dir": False,
        "type": kind,
        "ext": file_ext(name),
        "size": st.st_size,
        "mtime": st.st_mtime,
    }
    if kind == "video":
        dur = get_cached_duration(rel, st.st_mtime)
        if dur is not None:
            entry["duration"] = dur
    if PASSWORD is not None:
        entry["token"] = make_file_token(rel)
    return entry


def browse_dir(full_dir):
    """Browse mode: show ALL non-hidden folders and files inside full_dir."""
    out = []
    try:
        entries = list(os.scandir(full_dir))
    except OSError:
        return out
    for e in entries:
        if e.name.startswith("."):
            continue
        entry_raw = os.path.join(full_dir, e.name)
        full = os.path.realpath(entry_raw)
        if not inside_root(full):
            continue
        try:
            st = os.stat(full)
            is_dir = os.path.isdir(full)
        except OSError:
            continue
        cnt = None
        if is_dir:
            try:
                cnt = sum(1 for c in os.scandir(full) if not c.name.startswith("."))
            except OSError:
                cnt = 0
        rel_own = os.path.relpath(entry_raw, ROOT).replace(os.sep, "/")
        out.append(make_entry(full, e.name, is_dir, st, items_count=cnt, rel_override=rel_own))
    return out


def scan_filtered(tab, force_refresh=False):
    """Virtual extension filters across ROOT (or Downloads folder), with short TTL cache."""
    cache_key = (ROOT, PASSWORD is not None, "tab", tab)
    now = time.monotonic()
    if not force_refresh:
        with SCAN_CACHE_LOCK:
            hit = SCAN_CACHE.get(cache_key)
            if hit and now - hit[0] < SCAN_CACHE_TTL:
                return hit[1]

    out = []
    start_dir = ROOT
    if tab == "downloads":
        dl = find_bookmark_dir("Download")
        if dl:
            start_dir = os.path.join(ROOT, dl)
        else:
            with SCAN_CACHE_LOCK:
                SCAN_CACHE[cache_key] = (now, out)
            return out

    ext_set = None
    if tab == "videos":
        ext_set = VIDEO_EXTS
    elif tab == "audio":
        ext_set = AUDIO_EXTS
    elif tab == "images":
        ext_set = IMAGE_EXTS

    for d, dirs, files in os.walk(start_dir):
        dirs[:] = [x for x in dirs if not x.startswith(".")]
        for f in files:
            if f.startswith("."):
                continue
            if ext_set is not None and file_ext(f) not in ext_set:
                continue
            p = os.path.realpath(os.path.join(d, f))
            if not inside_root(p):
                continue
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.append(make_entry(p, f, False, st))

    with SCAN_CACHE_LOCK:
        SCAN_CACHE[cache_key] = (time.monotonic(), out)
    return out


def compute_counts(force_refresh=False):
    cache_key = (ROOT, "counts")
    now = time.monotonic()
    if not force_refresh:
        with SCAN_CACHE_LOCK:
            hit = SCAN_CACHE.get(cache_key)
            if hit and now - hit[0] < SCAN_CACHE_TTL:
                return dict(hit[1])

    counts = {"videos": 0, "images": 0, "audio": 0, "downloads": 0}
    dl_dir = find_bookmark_dir("Download")
    dl_prefix = (dl_dir + "/") if dl_dir else None
    for d, dirs, files in os.walk(ROOT):
        dirs[:] = [x for x in dirs if not x.startswith(".")]
        rel_d = os.path.relpath(d, ROOT).replace(os.sep, "/")
        in_dl = bool(dl_dir and (rel_d == dl_dir or rel_d.startswith(dl_prefix)))
        for f in files:
            if f.startswith("."):
                continue
            ext = file_ext(f)
            if ext in VIDEO_EXTS:
                counts["videos"] += 1
            elif ext in IMAGE_EXTS:
                counts["images"] += 1
            elif ext in AUDIO_EXTS:
                counts["audio"] += 1
            if in_dl:
                counts["downloads"] += 1

    with SCAN_CACHE_LOCK:
        SCAN_CACHE[cache_key] = (time.monotonic(), dict(counts))
    return counts


def safe_upload_name(raw_name):
    base = os.path.basename((raw_name or "").replace("\\", "/")).strip()
    if not base or base in (".", "..") or base.startswith(".") or "\x00" in base:
        return None
    return base


def unique_target_path(directory, filename):
    target = os.path.join(directory, filename)
    if not os.path.exists(target):
        return target, filename
    stem, ext = os.path.splitext(filename)
    for n in range(1, 10000):
        cand_name = f"{stem} ({n}){ext}"
        cand = os.path.join(directory, cand_name)
        if not os.path.exists(cand):
            return cand, cand_name
    return None, None


def upload_part_key(target_dir, fname, total, mtime_tag):
    rel_dir = os.path.relpath(target_dir, ROOT).replace(os.sep, "/")
    if rel_dir == ".":
        rel_dir = ""
    raw = f"{rel_dir}|{fname}|{total}|{mtime_tag}"
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:32]


def upload_part_path(part_key):
    return os.path.join(ROOT, UPLOAD_CACHE_REL, part_key + ".part")


def get_upload_part_lock(part_key):
    with UPLOAD_LOCKS_GUARD:
        lk = UPLOAD_PART_LOCKS.get(part_key)
        if lk is None:
            lk = threading.Lock()
            UPLOAD_PART_LOCKS[part_key] = lk
        return lk


def release_upload_part_lock(part_key):
    with UPLOAD_LOCKS_GUARD:
        lk = UPLOAD_PART_LOCKS.get(part_key)
        if lk is not None and not lk.locked():
            UPLOAD_PART_LOCKS.pop(part_key, None)


def sweep_stale_upload_parts():
    global UPLOAD_CLEAN_LAST
    now_mono = time.monotonic()
    with UPLOAD_LOCKS_GUARD:
        if UPLOAD_CLEAN_LAST is not None and now_mono - UPLOAD_CLEAN_LAST < UPLOAD_CLEAN_INTERVAL:
            return
        UPLOAD_CLEAN_LAST = now_mono
    up_dir = os.path.join(ROOT, UPLOAD_CACHE_REL)
    if not os.path.isdir(up_dir):
        return
    cutoff = time.time() - UPLOAD_PART_TTL
    try:
        for e in os.scandir(up_dir):
            if not (e.name.endswith(".part") or e.name.endswith(".tmp")):
                continue
            try:
                if e.is_file() and e.stat().st_mtime < cutoff:
                    os.remove(e.path)
            except OSError:
                pass
    except OSError:
        pass


def finalize_upload_file(src_part, dst_path):
    try:
        os.replace(src_part, dst_path)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        dst_dir = os.path.dirname(dst_path)
        hidden_tmp = os.path.join(dst_dir, f".upload.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            shutil.copyfile(src_part, hidden_tmp)
            os.replace(hidden_tmp, dst_path)
        finally:
            try:
                if os.path.exists(hidden_tmp):
                    os.remove(hidden_tmp)
            except OSError:
                pass
        try:
            os.remove(src_part)
        except OSError:
            pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60
    disable_nagle_algorithm = True

    def log_message(self, *args):
        pass  # keep the terminal quiet

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError, socket.timeout):
            pass
        except OSError as exc:
            if "timed out" in str(exc).lower():
                return
            raise

    def is_authed(self):
        if PASSWORD is None:
            return True
        raw = self.headers.get("Cookie", "")
        if not raw:
            return False
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except CookieError:
            return False
        morsel = jar.get(SESSION_COOKIE)
        return bool(morsel and verify_session_token(morsel.value))

    def send_bytes(self, data, ctype, status=200, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if not (extra_headers and "Cache-Control" in extra_headers):
            self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if not getattr(self, "_head_only", False):
            self.wfile.write(data)

    def send_json(self, obj, status=200):
        self.send_bytes(json.dumps(obj).encode("utf-8"), "application/json", status=status)

    def send_redirect(self, location, status=302, extra_headers=None):
        self.send_response(status)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()

    def send_login(self, error="", status=200):
        err_html = f'<div class="err">{error}</div>' if error else ""
        html = LOGIN_PAGE.replace("__ERROR__", err_html)
        self.send_bytes(html.encode("utf-8"), "text/html; charset=utf-8", status=status)

    def send_unauth(self):
        self.send_json({"error": "Authentication required"}, status=401)

    def send_forbidden(self):
        self.send_json({"error": "Forbidden"}, status=403)

    def send_uploads_disabled(self):
        self.send_json({"error": "Uploads are disabled on this server."}, status=403)

    def send_readonly(self):
        self.send_json({"error": "File management is disabled. Start with --rw --password to enable."}, status=403)

    def read_json_body(self, max_bytes=262144):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_json({"error": "Invalid Content-Length"}, status=400)
            return None
        if length <= 0 or length > max_bytes:
            self.send_json({"error": "Invalid request body size"}, status=400)
            return None
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.send_json({"error": "Invalid JSON"}, status=400)
            return None
        if not isinstance(data, dict):
            self.send_json({"error": "Expected JSON object"}, status=400)
            return None
        return data

    def request_base_url(self):
        raw_host = (self.headers.get("Host") or "").strip()
        if raw_host and not any(c in raw_host for c in (" ", "\t", "\r", "\n", "/", "@")):
            return f"http://{raw_host}"
        ip = lan_ip() or "127.0.0.1"
        return f"http://{ip}:{self.server.server_port}" 

    def do_HEAD(self):
        self._head_only = True
        try:
            self.do_GET()
        finally:
            self._head_only = False

    def do_GET(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        qs = parse_qs(parsed.query, keep_blank_values=True)
        try:
            if PASSWORD is not None and path == "/login":
                if self.is_authed():
                    return self.send_redirect("/", status=302)
                return self.send_login()

            authed = self.is_authed()
            token = (qs.get("token") or [""])[0]

            if not authed:
                if path == "/":
                    return self.send_redirect("/login", status=302)
                if path.startswith("/f/") or path.startswith("/v/"):
                    raw_rel_t = path[3:].replace("\\", "/").strip("/")
                    ok_t, full_t = resolve_safe(raw_rel_t)
                    if ok_t and full_t:
                        rel_norm_t = os.path.relpath(full_t, ROOT).replace(os.sep, "/")
                        if verify_file_token(rel_norm_t, token) or verify_file_token(raw_rel_t, token):
                            authed = True
                elif path == "/api/sub":
                    ok_t, full_t = resolve_safe((qs.get("path") or [""])[0])
                    if ok_t and full_t:
                        rel_norm_t = os.path.relpath(full_t, ROOT).replace(os.sep, "/")
                        if verify_file_token(rel_norm_t, token):
                            authed = True
                elif path == "/api/playlist":
                    tab_t = (qs.get("tab") or [""])[0].lower()
                    if tab_t in ("videos", "audio"):
                        has_dir_t = "dir" in qs
                        if not has_dir_t:
                            if verify_playlist_token(tab_t, None, token):
                                authed = True
                        else:
                            ok_t, full_t = resolve_safe((qs.get("dir") or [""])[0])
                            if ok_t and full_t:
                                rel_d_t = os.path.relpath(full_t, ROOT).replace(os.sep, "/")
                                if rel_d_t == ".":
                                    rel_d_t = ""
                                if verify_playlist_token(tab_t, rel_d_t, token):
                                    authed = True
                if not authed:
                    return self.send_unauth()

            if path == "/":
                return self.send_bytes(PAGE.encode("utf-8"), "text/html; charset=utf-8")

            force_refresh = (qs.get("refresh") or ["0"])[0] == "1"

            if path == "/api/info":
                bookmarks = []
                for bm in BOOKMARK_NAMES:
                    found = find_bookmark_dir(bm)
                    bookmarks.append({"name": bm, "path": found or bm, "exists": bool(found)})
                return self.send_json({
                    "root_id": ROOT_ID,
                    "root_name": os.path.basename(ROOT) or ROOT,
                    "has_ffmpeg": bool(FFMPEG_BIN),
                    "bookmarks": bookmarks,
                    "counts": compute_counts(force_refresh=force_refresh),
                    "disk": get_disk_info(),
                    "upload": UPLOAD_ENABLED,
                    "read_write": READ_WRITE,
                })

            if path == "/api/dirs":
                return self.send_json({"dirs": list_all_dirs()})

            if path == "/api/browse":
                rel = (qs.get("path") or [""])[0]
                ok, full = resolve_safe(rel)
                if not ok:
                    return self.send_forbidden()
                if not os.path.isdir(full):
                    return self.send_json({"error": "Folder not found"}, status=404)
                return self.send_json({"path": rel.strip("/"), "items": browse_dir(full)})

            if path == "/api/files":
                tab = (qs.get("tab") or ["videos"])[0].lower()
                if tab not in ("videos", "images", "audio", "downloads"):
                    return self.send_json({"error": "Invalid tab"}, status=400)
                items = scan_filtered(tab, force_refresh=force_refresh)
                payload = {"tab": tab, "items": items}
                if PASSWORD is not None and tab in ("videos", "audio"):
                    payload["playlist_token"] = make_playlist_token(tab, None)
                    folders = {
                        (it["path"].rsplit("/", 1)[0] if "/" in it["path"] else "")
                        for it in items
                    }
                    payload["folder_playlist_tokens"] = {
                        fp: make_playlist_token(tab, fp) for fp in folders
                    }
                return self.send_json(payload)

            if path == "/api/playlist":
                tab = (qs.get("tab") or [""])[0].lower()
                if tab not in ("videos", "audio"):
                    return self.send_json({"error": "Playlist supports videos or audio only"}, status=400)
                items = scan_filtered(tab, force_refresh=force_refresh)
                fname_base = tab
                if "dir" in qs:
                    rel_dir = (qs.get("dir") or [""])[0]
                    ok, full_dir = resolve_safe(rel_dir)
                    if not ok:
                        return self.send_forbidden()
                    if not os.path.isdir(full_dir):
                        return self.send_json({"error": "Folder not found"}, status=404)
                    rel_norm = os.path.relpath(full_dir, ROOT).replace(os.sep, "/")
                    if rel_norm == ".":
                        rel_norm = ""
                    items = [
                        it for it in items
                        if (it["path"].rsplit("/", 1)[0] if "/" in it["path"] else "") == rel_norm
                    ]
                    fname_base = os.path.basename(full_dir) if rel_norm else (os.path.basename(ROOT) or tab)
                sort_by = (qs.get("sort") or ["name"])[0].lower()
                m3u_bytes = build_m3u_playlist(items, self.request_base_url(), sort_by=sort_by)
                safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", fname_base).strip("_") or tab
                as_dl = (qs.get("download") or ["0"])[0] == "1"
                extra = {"X-Content-Type-Options": "nosniff"}
                if as_dl:
                    extra["Content-Disposition"] = f'attachment; filename="{safe_name}.m3u"'
                return self.send_bytes(m3u_bytes, "audio/x-mpegurl; charset=utf-8", extra_headers=extra)

            if path == "/api/videos":
                return self.send_json(scan_filtered("videos", force_refresh=force_refresh))

            if path == "/api/upload/status":
                if not UPLOAD_ENABLED:
                    return self.send_uploads_disabled()
                rel_dir = (qs.get("dir") or [""])[0]
                raw_name = (qs.get("name") or [""])[0]
                ok, target_dir = resolve_safe(rel_dir)
                if not ok:
                    return self.send_forbidden()
                if not os.path.isdir(target_dir):
                    return self.send_json({"error": "Target folder not found"}, status=404)
                fname = safe_upload_name(raw_name)
                if not fname:
                    return self.send_json({"error": "Invalid filename"}, status=400)
                try:
                    total = int((qs.get("total") or ["-1"])[0])
                except ValueError:
                    return self.send_json({"error": "Invalid total size"}, status=400)
                if total < 0:
                    return self.send_json({"error": "Invalid total size"}, status=400)
                fp_tag = ((qs.get("fp") or qs.get("mtime") or ["0"])[0])[:64]
                sweep_stale_upload_parts()
                pkey = upload_part_key(target_dir, fname, total, fp_tag)
                ppath = upload_part_path(pkey)
                uploaded = 0
                exists = False
                with get_upload_part_lock(pkey):
                    if os.path.isfile(ppath):
                        try:
                            cur = os.path.getsize(ppath)
                            if 0 <= cur <= total:
                                uploaded = cur
                                exists = cur > 0
                            else:
                                os.remove(ppath)
                        except OSError:
                            uploaded = 0
                            exists = False
                return self.send_json({"exists": exists, "uploaded": uploaded, "total": total})

            if path == "/api/progress":
                with PROGRESS_LOCK:
                    payload = {
                        "root": ROOT_ID,
                        "items": load_progress(),
                        "has_file": os.path.isfile(progress_path()),
                    }
                return self.send_json(payload)

            if path == "/api/subs":
                rel = (qs.get("path") or [""])[0]
                ok, full = resolve_safe(rel)
                if not ok:
                    return self.send_forbidden()
                if not os.path.isfile(full):
                    return self.send_json({"items": []})
                return self.send_json({"items": find_subtitles(full)})

            if path == "/api/sub":
                rel = (qs.get("path") or [""])[0]
                ok, full = resolve_safe(rel)
                if not ok:
                    return self.send_forbidden()
                ext = file_ext(full)
                if ext not in SUB_EXTS or not os.path.isfile(full):
                    return self.send_error(404)
                try:
                    if os.path.getsize(full) > 10 * 1024 * 1024:
                        return self.send_error(413)
                    with open(full, "rb") as f:
                        raw = f.read()
                except OSError:
                    return self.send_error(404)
                vtt_bytes = srt_to_vtt(raw) if ext == ".srt" else raw
                extra = {"X-Content-Type-Options": "nosniff"}
                if PASSWORD is not None:
                    extra["Cache-Control"] = "private"
                return self.send_bytes(vtt_bytes, "text/vtt; charset=utf-8", extra_headers=extra)

            if path == "/api/thumb":
                rel = (qs.get("path") or [""])[0]
                ok, full = resolve_safe(rel)
                if not ok:
                    return self.send_forbidden()
                if not os.path.isfile(full):
                    return self.send_json({"error": "Not found"}, status=404)
                try:
                    st = os.stat(full)
                except OSError:
                    return self.send_json({"error": "Not found"}, status=404)

                rel_norm = os.path.relpath(full, ROOT).replace(os.sep, "/")
                kind = file_kind(full)
                dur = probe_video_duration(full, rel_norm, st.st_mtime) if kind == "video" else None
                cpath = thumb_cache_path(rel_norm, st.st_mtime)
                if not os.path.isfile(cpath):
                    generate_thumb_ffmpeg(full, cpath, kind, duration=dur)

                if os.path.isfile(cpath):
                    try:
                        with open(cpath, "rb") as f:
                            data = f.read()
                        cc = "private, max-age=86400" if PASSWORD is not None else "public, max-age=86400"
                        extra = {"Cache-Control": cc}
                        if dur is not None:
                            extra["X-Video-Duration"] = str(dur)
                        return self.send_bytes(data, "image/jpeg", extra_headers=extra)
                    except OSError:
                        pass
                extra = {}
                if dur is not None:
                    extra["X-Video-Duration"] = str(dur)
                return self.send_bytes(
                    json.dumps({"cached": False, "fallback": True}).encode("utf-8"),
                    "application/json",
                    status=404,
                    extra_headers=extra,
                )

            if path.startswith("/f/") or path.startswith("/v/"):
                rel = path[3:]
                ok, full = resolve_safe(rel)
                if not ok:
                    return self.send_forbidden()
                if not os.path.isfile(full):
                    return self.send_error(404)
                if path.startswith("/v/") and not is_video(full):
                    return self.send_error(404)
                as_download = (qs.get("download") or ["0"])[0] == "1"
                return self.send_file(full, as_download=as_download)

            self.send_error(404)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError, socket.timeout):
            pass

    def do_POST(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        qs = parse_qs(parsed.query, keep_blank_values=True)
        try:
            if PASSWORD is not None and path == "/login":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    return self.send_error(400)
                if length < 0 or length > 4096:
                    return self.send_error(400)
                body = self.rfile.read(length).decode("utf-8", "replace")
                form = parse_qs(body, keep_blank_values=True)
                guess = (form.get("password") or [""])[0]

                with LOGIN_LOCK:
                    ok = check_password(guess)
                    if not ok:
                        time.sleep(WRONG_DELAY)

                if not ok:
                    return self.send_login("Wrong password.", status=401)

                token = make_session_token()
                cookie = f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict"
                return self.send_redirect("/", status=303, extra_headers={"Set-Cookie": cookie})

            if not self.is_authed():
                self.close_connection = True
                return self.send_unauth()

            if path == "/api/progress":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    return self.send_error(400)
                if length <= 0 or length > 65536:
                    return self.send_error(400)
                try:
                    data = json.loads(self.rfile.read(length).decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    return self.send_error(400)

                rel = data.get("path") if isinstance(data, dict) else None
                if not isinstance(rel, str) or not rel:
                    return self.send_error(400)
                ok, full = resolve_safe(rel)
                if not ok:
                    return self.send_forbidden()
                valid_file = os.path.isfile(full) and is_video(full)

                with PROGRESS_LOCK:
                    store = load_progress()
                    if data.get("clear"):
                        store.pop(rel, None)
                    else:
                        if not valid_file:
                            return self.send_error(400)
                        try:
                            pos = max(0.0, float(data.get("time", 0)))
                            dur = max(0.0, float(data.get("duration", 0)))
                            upd = int(data.get("updated", time.time()))
                        except (TypeError, ValueError):
                            return self.send_error(400)
                        store[rel] = {
                            "time": round(pos, 1),
                            "duration": round(dur, 1),
                            "watched": bool(data.get("watched", False)),
                            "updated": upd,
                        }
                    saved = save_progress(store)
                return self.send_json({"ok": True, "saved": saved})

            if path == "/api/thumb":
                rel = (qs.get("path") or [""])[0]
                ok, full = resolve_safe(rel)
                if not ok:
                    return self.send_forbidden()
                if not os.path.isfile(full):
                    return self.send_json({"error": "Not found"}, status=404)
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    return self.send_error(400)
                if length <= 0 or length > 300000:
                    return self.send_error(400)
                blob = self.rfile.read(length)
                if not blob.startswith(b"\xff\xd8"):
                    return self.send_error(400)
                try:
                    st = os.stat(full)
                    rel_norm = os.path.relpath(full, ROOT).replace(os.sep, "/")
                    cpath = thumb_cache_path(rel_norm, st.st_mtime)
                    os.makedirs(os.path.dirname(cpath), exist_ok=True)
                    tmp = cpath + f".{os.getpid()}.{threading.get_ident()}.tmp"
                    with open(tmp, "wb") as f:
                        f.write(blob)
                    os.replace(tmp, cpath)
                    return self.send_json({"ok": True, "cached": True})
                except OSError:
                    return self.send_json({"ok": True, "cached": False})

            if path == "/api/upload/cancel":
                if not UPLOAD_ENABLED:
                    return self.send_uploads_disabled()
                rel_dir = (qs.get("dir") or [""])[0]
                raw_name = (qs.get("name") or [""])[0]
                ok, target_dir = resolve_safe(rel_dir)
                if not ok:
                    return self.send_forbidden()
                fname = safe_upload_name(raw_name)
                if not fname:
                    return self.send_json({"error": "Invalid filename"}, status=400)
                try:
                    total = int((qs.get("total") or ["-1"])[0])
                except ValueError:
                    return self.send_json({"error": "Invalid total size"}, status=400)
                if total < 0:
                    return self.send_json({"error": "Invalid total size"}, status=400)
                fp_tag = ((qs.get("fp") or qs.get("mtime") or ["0"])[0])[:64]
                pkey = upload_part_key(target_dir, fname, total, fp_tag)
                ppath = upload_part_path(pkey)
                removed = False
                with get_upload_part_lock(pkey):
                    try:
                        if os.path.isfile(ppath):
                            os.remove(ppath)
                            removed = True
                    except OSError:
                        pass
                release_upload_part_lock(pkey)
                return self.send_json({"ok": True, "removed": removed})

            if path == "/api/upload":
                if not UPLOAD_ENABLED:
                    return self.send_uploads_disabled()
                rel_dir = (qs.get("dir") or [""])[0]
                raw_name = (qs.get("name") or [""])[0]
                ok, target_dir = resolve_safe(rel_dir)
                if not ok:
                    return self.send_forbidden()
                if not os.path.isdir(target_dir):
                    return self.send_json({"error": "Target folder not found"}, status=404)
                fname = safe_upload_name(raw_name)
                if not fname:
                    return self.send_json({"error": "Invalid filename"}, status=400)
                try:
                    length = int(self.headers.get("Content-Length", "-1"))
                except ValueError:
                    return self.send_error(400)
                if length < 0:
                    return self.send_error(411)

                sweep_stale_upload_parts()
                is_chunked = ("offset" in qs) or ("total" in qs)

                if is_chunked:
                    try:
                        offset = int((qs.get("offset") or ["0"])[0])
                        total = int((qs.get("total") or ["-1"])[0])
                    except ValueError:
                        self.close_connection = True
                        return self.send_json({"error": "Invalid offset or total"}, status=400)
                    if offset < 0 or total < 0 or offset + length > total:
                        self.close_connection = True
                        return self.send_json({"error": "Invalid upload range"}, status=400)
                    if length > UPLOAD_CHUNK_MAX:
                        self.close_connection = True
                        return self.send_json({"error": "Chunk exceeds 16 MB limit"}, status=413)

                    # Read chunk body BEFORE taking the per-file lock so slow/stalled
                    # sockets never block /api/upload/status or retries, and 409 responses
                    # keep HTTP/1.1 Keep-Alive intact without a TCP RST.
                    buf = bytearray()
                    left = length
                    try:
                        while left > 0:
                            piece = self.rfile.read(min(1 << 16, left))
                            if not piece:
                                break
                            buf.extend(piece)
                            left -= len(piece)
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError, socket.timeout):
                        self.close_connection = True
                        return
                    except OSError:
                        self.close_connection = True
                        return
                    if left != 0:
                        self.close_connection = True
                        return

                    fp_tag = ((qs.get("fp") or qs.get("mtime") or ["0"])[0])[:64]
                    pkey = upload_part_key(target_dir, fname, total, fp_tag)
                    ppath = upload_part_path(pkey)

                    with get_upload_part_lock(pkey):
                        cur_size = 0
                        if os.path.isfile(ppath):
                            try:
                                cur_size = os.path.getsize(ppath)
                            except OSError:
                                cur_size = 0
                        if offset != cur_size:
                            return self.send_json(
                                {"error": "Offset mismatch", "expected_offset": cur_size},
                                status=409,
                            )

                        try:
                            os.makedirs(os.path.dirname(ppath), exist_ok=True)
                            mode_open = "wb" if offset == 0 else "ab"
                            with open(ppath, mode_open) as f:
                                if buf:
                                    f.write(buf)
                                f.flush()
                        except OSError as exc:
                            print(f"[upload] disk write failed for {fname}: {exc}")
                            return self.send_json({"error": "Disk write failed"}, status=500)

                        new_size = offset + len(buf)
                        if new_size < total:
                            return self.send_json(
                                {"ok": True, "done": False, "uploaded": new_size, "total": total},
                                status=200,
                            )

                        dst, final_name = unique_target_path(target_dir, fname)
                        if not dst:
                            return self.send_json({"error": "Cannot allocate filename"}, status=409)
                        try:
                            finalize_upload_file(ppath, dst)
                        except OSError as exc:
                            print(f"[upload] finalize failed for {fname}: {exc}")
                            return self.send_json({"error": "Could not finalize upload"}, status=500)

                    release_upload_part_lock(pkey)
                    invalidate_scan_cache()
                    rel_out = os.path.relpath(dst, ROOT).replace(os.sep, "/")
                    return self.send_json(
                        {"ok": True, "done": True, "path": rel_out, "name": final_name, "size": total, "uploaded": total},
                        status=201,
                    )

                # Single-shot upload fallback (e.g. curl) using hidden temp file inside .cache/uploads/
                up_dir = os.path.join(ROOT, UPLOAD_CACHE_REL)
                tmp = os.path.join(up_dir, f"single.{os.getpid()}.{threading.get_ident()}.{secrets.token_hex(6)}.tmp")
                try:
                    os.makedirs(up_dir, exist_ok=True)
                    left = length
                    with open(tmp, "wb") as f:
                        while left > 0:
                            chunk = self.rfile.read(min(1 << 16, left))
                            if not chunk:
                                break
                            f.write(chunk)
                            left -= len(chunk)
                    if left != 0:
                        raise OSError("Incomplete upload")
                    dst, final_name = unique_target_path(target_dir, fname)
                    if not dst:
                        raise OSError("Cannot allocate filename")
                    finalize_upload_file(tmp, dst)
                except OSError:
                    try:
                        if os.path.exists(tmp):
                            os.remove(tmp)
                    except OSError:
                        pass
                    return self.send_json({"error": "Upload failed"}, status=500)

                invalidate_scan_cache()
                rel_out = os.path.relpath(dst, ROOT).replace(os.sep, "/")
                return self.send_json({"ok": True, "done": True, "path": rel_out, "name": final_name, "size": length}, status=201)

            if path == "/api/mkdir":
                if not READ_WRITE:
                    return self.send_readonly()
                data = self.read_json_body(65536)
                if data is None:
                    return
                rel_dir = data.get("dir", "")
                if not isinstance(rel_dir, str):
                    return self.send_json({"error": "Invalid dir"}, status=400)
                ok, target_dir = resolve_safe(rel_dir)
                if not ok:
                    return self.send_forbidden()
                if not os.path.isdir(target_dir):
                    return self.send_json({"error": "Target folder not found"}, status=404)
                name = validate_entry_name(data.get("name"))
                if not name:
                    return self.send_json({"error": "Invalid folder name"}, status=400)
                dst = os.path.join(target_dir, name)
                if os.path.lexists(dst):
                    return self.send_json({"error": "An item with that name already exists"}, status=409)
                try:
                    os.mkdir(dst)
                except OSError as exc:
                    return self.send_json({"error": f"Could not create folder: {exc.strerror or exc}"}, status=500)
                invalidate_scan_cache()
                rel_out = os.path.relpath(dst, ROOT).replace(os.sep, "/")
                return self.send_json({"ok": True, "path": rel_out, "name": name}, status=201)

            if path == "/api/rename":
                if not READ_WRITE:
                    return self.send_readonly()
                data = self.read_json_body(65536)
                if data is None:
                    return
                ok, raw_path, parent_real, rel_norm = resolve_safe_entry(data.get("path"))
                if not ok:
                    return self.send_forbidden()
                if not os.path.lexists(raw_path):
                    return self.send_json({"error": "Not found"}, status=404)
                new_name = validate_entry_name(data.get("new_name"))
                if not new_name:
                    return self.send_json({"error": "Invalid name"}, status=400)
                if new_name == os.path.basename(raw_path):
                    return self.send_json({"ok": True, "path": rel_norm, "name": new_name})
                dst = os.path.join(parent_real, new_name)
                if os.path.lexists(dst):
                    return self.send_json({"error": "An item with that name already exists"}, status=409)
                try:
                    os.rename(raw_path, dst)
                except OSError as exc:
                    return self.send_json({"error": f"Rename failed: {exc.strerror or exc}"}, status=500)
                new_rel = os.path.relpath(dst, ROOT).replace(os.sep, "/")
                remap_progress_paths(rel_norm, new_rel)
                invalidate_scan_cache()
                return self.send_json({"ok": True, "path": new_rel, "name": new_name})

            if path == "/api/delete":
                if not READ_WRITE:
                    return self.send_readonly()
                data = self.read_json_body()
                if data is None:
                    return
                paths = data.get("paths")
                if not isinstance(paths, list) or not paths:
                    return self.send_json({"error": "No paths provided"}, status=400)
                if len(paths) > 500:
                    return self.send_json({"error": "Too many items (max 500)"}, status=400)

                resolved_entries = []
                for p in paths:
                    ok, raw_path, _, rel_norm = resolve_safe_entry(p)
                    if not ok:
                        return self.send_forbidden()
                    resolved_entries.append((raw_path, rel_norm))

                trashed = []
                unlinked = []
                errors = []
                for raw_path, rel_norm in resolved_entries:
                    if not os.path.lexists(raw_path):
                        continue
                    try:
                        if os.path.islink(raw_path):
                            os.unlink(raw_path)
                            unlinked.append(rel_norm)
                            remap_progress_paths(rel_norm, None)
                        else:
                            trash_dst, trash_name = trash_entry_path(os.path.basename(raw_path))
                            if not trash_dst:
                                errors.append({"path": rel_norm, "error": "Could not allocate trash name"})
                                continue
                            move_entry_safe(raw_path, trash_dst)
                            trashed.append({"path": rel_norm, "trash_name": trash_name})
                            remap_progress_paths(rel_norm, None)
                    except OSError as exc:
                        errors.append({"path": rel_norm, "error": exc.strerror or str(exc)})

                invalidate_scan_cache()
                if errors and not trashed and not unlinked:
                    return self.send_json({"ok": False, "error": errors[0]["error"], "errors": errors}, status=500)
                return self.send_json({"ok": True, "trashed": trashed, "unlinked": unlinked, "errors": errors})

            if path == "/api/move":
                if not READ_WRITE:
                    return self.send_readonly()
                data = self.read_json_body()
                if data is None:
                    return
                paths = data.get("paths")
                rel_target = data.get("target_dir", "")
                if not isinstance(paths, list) or not paths or not isinstance(rel_target, str):
                    return self.send_json({"error": "Invalid move request"}, status=400)
                if len(paths) > 500:
                    return self.send_json({"error": "Too many items (max 500)"}, status=400)
                ok_dst, dst_dir_real = resolve_safe(rel_target)
                if not ok_dst:
                    return self.send_forbidden()
                if not os.path.isdir(dst_dir_real):
                    return self.send_json({"error": "Destination folder not found"}, status=404)

                # Validate every item before moving anything
                plan = []
                seen_dst = set()
                for p in paths:
                    ok, raw_path, parent_real, rel_norm = resolve_safe_entry(p)
                    if not ok:
                        return self.send_forbidden()
                    if not os.path.lexists(raw_path):
                        return self.send_json({"error": f"Not found: {rel_norm}"}, status=404)
                    if parent_real == dst_dir_real:
                        continue
                    is_link = os.path.islink(raw_path)
                    if not is_link and os.path.isdir(raw_path):
                        src_real = os.path.realpath(raw_path)
                        try:
                            if os.path.commonpath([src_real, dst_dir_real]) == src_real:
                                return self.send_json({"error": "Cannot move a folder into itself or a subfolder"}, status=400)
                        except ValueError:
                            pass
                    if is_link:
                        link_val = os.readlink(raw_path)
                        target_after = os.path.realpath(
                            link_val if os.path.isabs(link_val) else os.path.join(dst_dir_real, link_val)
                        )
                        if not inside_root(target_after):
                            return self.send_json({"error": "Cannot move symlink to point outside root"}, status=403)
                    name = os.path.basename(raw_path)
                    dst_raw = os.path.join(dst_dir_real, name)
                    if os.path.lexists(dst_raw) or dst_raw in seen_dst:
                        return self.send_json({"error": f"Already exists in destination: {name}"}, status=409)
                    seen_dst.add(dst_raw)
                    plan.append((raw_path, dst_raw, rel_norm))

                moved = []
                for raw_path, dst_raw, rel_norm in plan:
                    try:
                        move_entry_safe(raw_path, dst_raw)
                    except OSError as exc:
                        invalidate_scan_cache()
                        return self.send_json({"error": f"Move failed: {exc.strerror or exc}", "moved": moved}, status=500)
                    new_rel = os.path.relpath(dst_raw, ROOT).replace(os.sep, "/")
                    remap_progress_paths(rel_norm, new_rel)
                    moved.append({"from": rel_norm, "to": new_rel})

                if moved:
                    invalidate_scan_cache()
                return self.send_json({"ok": True, "moved": moved})

            if path == "/api/zip":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    return self.send_error(400)
                if length <= 0 or length > 262144:
                    return self.send_error(400)
                try:
                    data = json.loads(self.rfile.read(length).decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    return self.send_error(400)
                paths = data.get("paths") if isinstance(data, dict) else None
                if not isinstance(paths, list) or not paths:
                    return self.send_error(400)

                resolved_files = []
                for p in paths[:500]:
                    if not isinstance(p, str):
                        return self.send_error(400)
                    ok, full = resolve_safe(p)
                    if not ok:
                        return self.send_forbidden()
                    if os.path.isfile(full):
                        resolved_files.append((full, os.path.relpath(full, ROOT).replace(os.sep, "/")))

                if not resolved_files:
                    return self.send_json({"error": "No valid files"}, status=404)

                with tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024) as spooled:
                    with zipfile.ZipFile(spooled, "w", compression=zipfile.ZIP_STORED) as zf:
                        for full, arcname in resolved_files:
                            zf.write(full, arcname=arcname)
                    spooled.seek(0, os.SEEK_END)
                    total = spooled.tell()
                    spooled.seek(0)
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Disposition", 'attachment; filename="files.zip"')
                    self.send_header("Content-Length", str(total))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    while True:
                        chunk = spooled.read(1 << 16)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                return

            self.send_error(404)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError, socket.timeout):
            pass

    def send_file(self, path, as_download=False):
        """Serve a file with Range and HEAD support so seeking works in players."""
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

        length = max(0, end - start + 1) if size > 0 else 0
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self.send_header("X-Content-Type-Options", "nosniff")
        if file_ext(path) in (".html", ".htm", ".xhtml", ".svg", ".xml"):
            self.send_header("Content-Security-Policy", "sandbox")
        if as_download:
            fname = os.path.basename(path)
            safe_ascii = re.sub(r'[^\x20-\x7e]', "_", fname).replace('"', "'")
            self.send_header("Content-Disposition", f"attachment; filename=\"{safe_ascii}\"; filename*=UTF-8''{quote(fname)}")
        if PASSWORD is not None:
            self.send_header("Cache-Control", "private")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if getattr(self, "_head_only", False) or length == 0:
            return

        self.wfile.flush()
        prev_timeout = self.connection.gettimeout()
        self.connection.settimeout(None)
        try:
            with open(path, "rb") as f:
                used_sendfile = False
                if hasattr(os, "sendfile"):
                    sent_any = False
                    try:
                        out_fd = self.connection.fileno()
                        in_fd = f.fileno()
                        offset = start
                        left = length
                        while left > 0:
                            try:
                                sent = os.sendfile(out_fd, in_fd, offset, min(1 << 20, left))
                            except InterruptedError:
                                continue
                            if sent == 0:
                                break
                            sent_any = True
                            offset += sent
                            left -= sent
                        used_sendfile = True
                    except (BrokenPipeError, ConnectionResetError):
                        raise
                    except (AttributeError, OSError):
                        if sent_any:
                            raise
                if not used_sendfile:
                    f.seek(start)
                    left = length
                    while left > 0:
                        chunk = f.read(min(1 << 18, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
        finally:
            try:
                self.connection.settimeout(prev_timeout)
            except OSError:
                pass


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
    global ROOT, ROOT_ID, PASSWORD, UPLOAD_ENABLED, READ_WRITE
    ap = argparse.ArgumentParser(description="Local file server & media browser for any folder")
    ap.add_argument("folder", nargs="?", default=".", help="root folder to serve (default: current)")
    ap.add_argument("-p", "--port", type=int, default=8000)
    ap.add_argument("--lan", action="store_true", help="let other devices on your network open it")
    ap.add_argument("--open", action="store_true", help="open the browser automatically (desktop only)")
    ap.add_argument(
        "--password",
        nargs="?",
        const="",
        default=None,
        help="require a password (omit value to generate a random code; or set GALLERY_PASSWORD)",
    )
    ap.add_argument(
        "--no-upload",
        action="store_true",
        help="disable file uploads (browse, stream, and download only)",
    )
    ap.add_argument(
        "--rw",
        action="store_true",
        help="enable file management (new folder, rename, move, delete to .trash/); requires --password",
    )
    args = ap.parse_args()

    ROOT = os.path.realpath(args.folder)
    if not os.path.isdir(ROOT):
        raise SystemExit(f"Not a folder: {ROOT}")
    ROOT_ID = hashlib.sha1(ROOT.encode("utf-8", "replace")).hexdigest()[:12]

    env_pw = os.environ.get("GALLERY_PASSWORD")
    generated_pw = False
    if args.password is not None:
        if args.password == "":
            PASSWORD = make_password()
            generated_pw = True
        else:
            PASSWORD = args.password
    elif env_pw:
        PASSWORD = env_pw
    else:
        PASSWORD = None

    if args.rw and PASSWORD is None:
        raise SystemExit(
            "Refusing to start with --rw without a password. "
            "Pass --password (or set GALLERY_PASSWORD)."
        )

    READ_WRITE = bool(args.rw)
    UPLOAD_ENABLED = not args.no_upload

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

    print(f"Serving files from: {ROOT}")
    print(f"Open:  http://localhost:{port}")
    if args.lan:
        ip = lan_ip()
        if ip:
            print(f"Other devices: http://{ip}:{port}")
    if generated_pw:
        print(f"Password: {PASSWORD}")
    elif PASSWORD is not None:
        print("Password protection: enabled")
    if READ_WRITE:
        print("Mode: read-write (--rw enabled; delete moves items to .trash/)")
    if not UPLOAD_ENABLED:
        print("Uploads: disabled (--no-upload)")
    if args.lan and PASSWORD is None:
        if UPLOAD_ENABLED:
            print("WARNING: --lan without a password. Anyone on this network can browse,")
            print("         download and UPLOAD files. Only use it on a network you trust.")
        else:
            print("WARNING: --lan without a password. Anyone on this network can browse and download.")
            print("         Only use it on a network you trust.")
    if FFMPEG_BIN:
        print("Thumbnails: server-side ffmpeg cache enabled (.cache/thumbs)")
    else:
        print("Thumbnails: browser fallback + disk cache (.cache/thumbs)")
    print("Press Ctrl+C to stop.")

    if args.open:
        threading.Thread(target=webbrowser.open, args=(f"http://localhost:{port}",), daemon=True).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
