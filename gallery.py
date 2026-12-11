#!/usr/bin/env python3
"""
Video gallery that works in ANY folder.

Usage:
    python3 gallery.py                     # use the folder you are in
    python3 gallery.py /path/to/videos     # use another folder
    python3 gallery.py -p 9000             # different port
    python3 gallery.py --lan               # also reachable from other devices on your Wi-Fi
    python3 gallery.py --password          # require a generated random password
    python3 gallery.py --password=secret   # require a specific password (or set GALLERY_PASSWORD)

Then open the address it prints (usually http://localhost:8000).
Only needs Python 3, nothing to install.
"""
import argparse
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import socket
import threading
import time
import webbrowser
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote

EXTS = (".mp4", ".webm", ".mov", ".mkv", ".m4v", ".ogv", ".ogg", ".avi", ".3gp")
mimetypes.add_type("video/x-matroska", ".mkv")
mimetypes.add_type("video/mp4", ".m4v")

ROOT = os.getcwd()
ROOT_ID = hashlib.sha1(ROOT.encode("utf-8", "replace")).hexdigest()[:12]
PROGRESS_FILE = ".gallery_progress.json"
PROGRESS_LOCK = threading.Lock()

PASSWORD = None
SESSION_COOKIE = "gallery_session"
SESSION_KEY = secrets.token_bytes(32)
LOGIN_LOCK = threading.Lock()
WRONG_DELAY = 1.5

LOGIN_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Sign in - Videos</title>
<style>
  * { box-sizing: border-box; }
  body { font-family: system-ui, -apple-system, sans-serif; background: #121212; color: #fff; margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center; padding: 20px; }
  .box { width: 100%; max-width: 340px; background: #1e1e1e; border: 1px solid #2e2e2e; border-radius: 12px; padding: 24px; }
  h1 { font-size: 1.25rem; margin: 0 0 8px; }
  p { color: #999; font-size: 0.9rem; margin: 0 0 18px; }
  input { width: 100%; background: #121212; color: #fff; border: 1px solid #3a3a3a; border-radius: 8px; padding: 10px 12px; font-size: 1rem; margin-bottom: 12px; }
  button { width: 100%; background: #fff; color: #000; border: none; border-radius: 8px; padding: 10px 12px; font-size: 0.95rem; font-weight: 600; cursor: pointer; }
  button:hover { background: #e6e6e6; }
  .err { color: #ff6b6b; font-size: 0.85rem; margin: 0 0 12px; }
</style>
</head>
<body>
  <form class="box" method="post" action="/login">
    <h1>Videos</h1>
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
  .continue-wrap { display: none; margin-bottom: 24px; padding-bottom: 16px; border-bottom: 1px solid #262626; }
  .continue-wrap.active { display: block; }
  .section-title { font-size: 1rem; font-weight: 600; color: #ddd; margin: 0 0 12px; }
  .continue-row { display: flex; gap: 14px; overflow-x: auto; padding-bottom: 6px; -webkit-overflow-scrolling: touch; }
  .continue-row .card { flex: 0 0 220px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 16px; }
  .card { background: #1e1e1e; border-radius: 10px; overflow: hidden; cursor: pointer; transition: transform .2s, box-shadow .2s; }
  .card:hover { transform: translateY(-4px); box-shadow: 0 8px 20px rgba(0,0,0,.5); }
  .thumb { position: relative; width: 100%; aspect-ratio: 16/9; background: #000; display: flex; align-items: center; justify-content: center; }
  .thumb img { width: 100%; height: 100%; object-fit: cover; display: none; }
  .card.watched .thumb img { opacity: .65; }
  .loader { font-size: .8rem; color: #777; }
  .duration { position: absolute; bottom: 8px; right: 8px; background: rgba(0,0,0,.8); padding: 2px 6px; border-radius: 4px; font-size: .75rem; display: none; }
  .prog-track { position: absolute; left: 0; right: 0; bottom: 0; height: 4px; background: rgba(255,255,255,.22); display: none; }
  .prog-fill { height: 100%; background: #4ea1ff; width: 0%; }
  .watch-btn { position: absolute; top: 8px; left: 8px; background: rgba(0,0,0,.72); color: #ccc; border: 1px solid rgba(255,255,255,.2); border-radius: 999px; padding: 3px 8px; font-size: .72rem; cursor: pointer; opacity: .8; transition: opacity .15s, background .15s; }
  .watch-btn:hover { opacity: 1; background: rgba(0,0,0,.92); }
  .card.watched .watch-btn { background: #1f7a3e; border-color: #2ea043; color: #fff; opacity: 1; }
  .dismiss-btn { position: absolute; top: 8px; right: 8px; background: rgba(0,0,0,.72); color: #ddd; border: 1px solid rgba(255,255,255,.2); border-radius: 50%; width: 24px; height: 24px; line-height: 20px; text-align: center; font-size: .85rem; cursor: pointer; padding: 0; }
  .dismiss-btn:hover { background: rgba(190,45,45,.92); color: #fff; }
  .meta { padding: 10px 12px; font-size: .85rem; color: #ccc; }
  .name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .sub { color: #777; font-size: .75rem; margin-top: 3px; display: flex; justify-content: space-between; gap: 8px; }
  .sub span:first-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .empty { color: #888; padding: 40px 0; text-align: center; }
  .modal { display: none; position: fixed; inset: 0; background: rgba(0,0,0,.94); flex-direction: column; align-items: center; justify-content: center; z-index: 1000; padding: 12px; }
  .modal.active { display: flex; }
  .modal video { max-width: 95vw; max-height: 78vh; border-radius: 8px; background: #000; }
  .modal-bar { margin-top: 12px; display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 8px 14px; max-width: 95vw; }
  .title { color: #ccc; font-size: .9rem; max-width: 65vw; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .modal-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; justify-content: center; }
  .resume-note { color: #7fb8ff; font-size: .8rem; }
  .pill-btn { background: #262626; color: #eee; border: 1px solid #444; border-radius: 999px; padding: 5px 12px; font-size: .8rem; cursor: pointer; }
  .pill-btn:hover { background: #333; }
  .pill-btn.active { background: #1f7a3e; border-color: #2ea043; color: #fff; }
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

  <div class="continue-wrap" id="continueWrap">
    <h2 class="section-title">Continue watching</h2>
    <div class="continue-row" id="continueRow"></div>
  </div>

  <div class="grid" id="grid"></div>

  <div class="modal" id="modal">
    <button class="close" id="close">&times;</button>
    <button class="nav prev" id="prev">&#8249;</button>
    <button class="nav next" id="next">&#8250;</button>
    <video id="player" controls autoplay playsinline></video>
    <div class="modal-bar">
      <div class="title" id="title"></div>
      <div class="modal-actions">
        <span class="resume-note" id="resumeNote"></span>
        <button class="pill-btn" id="restartBtn" type="button">Restart</button>
        <button class="pill-btn" id="watchToggleBtn" type="button">Mark watched</button>
      </div>
    </div>
  </div>

<script>
const $ = id => document.getElementById(id);
const grid = $("grid"), count = $("count"), modal = $("modal"), player = $("player");
const continueWrap = $("continueWrap"), continueRow = $("continueRow");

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
let rootId = "local", progress = {};
let currentVideo = null, playerReady = false, pendingSeek = 0, lastSaveAt = 0;
const thumbCache = new Map();

const url = v => "/v/" + v.path.split("/").map(encodeURIComponent).join("/");
const fmtTime = s => {
  if (!s || isNaN(s)) return "";
  const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), sec = Math.floor(s % 60);
  return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(sec).padStart(2, "0");
};
const fmtSize = b => b > 1e9 ? (b / 1e9).toFixed(1) + " GB" : (b / 1e6).toFixed(1) + " MB";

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
  }).then(r => {
    if (r.status === 401) location.href = "/login";
  }).catch(() => {});
}

// Thumbnails are made 3 at a time so big folders don't freeze the page
const queue = []; let active = 0;
function enqueue(job) { queue.push(job); pump(); }
function pump() {
  while (active < 3 && queue.length) {
    active++;
    queue.shift()(() => { active--; pump(); });
  }
}

function applyThumb(cached, img, loader, dur) {
  if (cached.img) {
    img.src = cached.img;
    img.style.display = "block";
    loader.style.display = "none";
  } else {
    loader.textContent = "No preview";
  }
  if (cached.dur) {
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
  } catch (e) {
    return false;
  }
}

function makeThumb(v, img, loader, dur) {
  return done => {
    const cached = thumbCache.get(v.path);
    if (cached) {
      applyThumb(cached, img, loader, dur);
      done();
      return;
    }
    const t = document.createElement("video");
    t.muted = true;
    t.defaultMuted = true;
    t.playsInline = true;
    t.preload = "auto";
    t.style.cssText = "position:fixed;left:-9999px;top:0;width:160px;height:90px;opacity:0;pointer-events:none;";
    document.body.appendChild(t);

    let finished = false;
    let points = [];
    let attempt = 0;
    let lastDataUrl = "";

    const finish = msg => {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      if (msg) {
        loader.textContent = msg;
        thumbCache.set(v.path, { img: "", dur: t.duration || 0 });
      }
      t.pause();
      t.removeAttribute("src");
      t.load();
      t.remove();
      done();
    };

    const timer = setTimeout(() => {
      if (lastDataUrl) {
        thumbCache.set(v.path, { img: lastDataUrl, dur: t.duration || 0 });
        applyThumb(thumbCache.get(v.path), img, loader, dur);
        finish();
      } else {
        finish("No preview");
      }
    }, 15000);

    function seekNext() {
      if (finished) return;
      if (attempt >= points.length) {
        if (lastDataUrl) {
          thumbCache.set(v.path, { img: lastDataUrl, dur: t.duration || 0 });
          applyThumb(thumbCache.get(v.path), img, loader, dur);
          finish();
        } else {
          finish("No preview");
        }
        return;
      }
      t.currentTime = points[attempt++];
    }

    function captureFrame() {
      if (finished) return;
      try {
        const vw = t.videoWidth || 320;
        const vh = t.videoHeight || 180;
        const c = document.createElement("canvas");
        c.width = 320;
        c.height = Math.max(1, Math.round(320 * vh / vw));
        const ctx = c.getContext("2d");
        ctx.drawImage(t, 0, 0, c.width, c.height);
        const dark = isDarkFrame(ctx, c.width, c.height);
        const dataUrl = c.toDataURL("image/jpeg", 0.7);
        lastDataUrl = dataUrl;
        if (dark && attempt < points.length) {
          seekNext();
          return;
        }
        thumbCache.set(v.path, { img: dataUrl, dur: t.duration || 0 });
        applyThumb(thumbCache.get(v.path), img, loader, dur);
        finish();
      } catch (e) {
        finish("No preview");
      }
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
          t.requestVideoFrameCallback(() => {
            clearTimeout(fallback);
            donePaint();
          });
        } else {
          requestAnimationFrame(() => requestAnimationFrame(() => {
            clearTimeout(fallback);
            donePaint();
          }));
        }
      };
      const p = t.play();
      if (p && typeof p.then === "function") {
        p.then(afterPlay).catch(() => {
          requestAnimationFrame(() => captureFrame());
        });
      } else {
        afterPlay();
      }
    }

    t.addEventListener("loadedmetadata", () => {
      if (finished) return;
      const d = t.duration;
      if (d && !isNaN(d) && isFinite(d) && d > 0) {
        dur.textContent = fmtTime(d);
        dur.style.display = "block";
        points = d > 4
          ? [d * 0.1, d * 0.25, d * 0.5]
          : [d * 0.25];
      } else {
        points = [0.5];
      }
      seekNext();
    });

    t.addEventListener("seeked", () => {
      if (finished) return;
      if (t.readyState >= 2) {
        waitForPaint();
      } else {
        t.addEventListener("canplay", waitForPaint, { once: true });
      }
    });

    t.addEventListener("error", () => finish("No preview"));
    t.src = url(v);
  };
}

function buildCard(v, onOpen, isContinueCard) {
  const slash = v.path.lastIndexOf("/");
  const base = v.path.slice(slash + 1);
  const folder = slash > -1 ? v.path.slice(0, slash) : "";
  const entry = progress[v.path];
  const cached = thumbCache.get(v.path);

  const card = document.createElement("div");
  card.className = "card" + (entry && entry.watched ? " watched" : "");
  card.title = v.path;
  card.innerHTML =
    '<div class="thumb">' +
      '<span class="loader">Loading...</span>' +
      '<img alt="">' +
      '<button class="watch-btn" type="button"></button>' +
      (isContinueCard ? '<button class="dismiss-btn" type="button" title="Remove from Continue watching">&times;</button>' : '') +
      '<span class="duration"></span>' +
      '<div class="prog-track"><div class="prog-fill"></div></div>' +
    '</div>' +
    '<div class="meta"><div class="name"></div><div class="sub"><span></span><span></span></div></div>';

  card.querySelector(".name").textContent = base;
  const subs = card.querySelectorAll(".sub span");
  if (isContinueCard && entry) {
    subs[0].textContent = entry.duration
      ? fmtTime(entry.time) + " / " + fmtTime(entry.duration)
      : "At " + fmtTime(entry.time);
  } else {
    subs[0].textContent = folder || "";
  }
  subs[1].textContent = fmtSize(v.size);

  const watchBtn = card.querySelector(".watch-btn");
  watchBtn.textContent = entry && entry.watched ? "✓ Watched" : "✓";
  watchBtn.title = entry && entry.watched ? "Mark as unwatched" : "Mark as watched";
  watchBtn.addEventListener("click", e => {
    e.stopPropagation();
    const cur = progress[v.path];
    if (cur && cur.watched) {
      setProgress(v.path, { clear: true });
    } else {
      const dur = (cur && cur.duration) || (cached && cached.dur) || 0;
      setProgress(v.path, { time: 0, duration: dur, watched: true, updated: Math.floor(Date.now() / 1000) });
    }
    render();
  });

  if (isContinueCard) {
    card.querySelector(".dismiss-btn").addEventListener("click", e => {
      e.stopPropagation();
      setProgress(v.path, { clear: true });
      render();
    });
  }

  const progTrack = card.querySelector(".prog-track");
  const progFill = card.querySelector(".prog-fill");
  if (isContinue(entry)) {
    const durVal = entry.duration || (cached && cached.dur) || 0;
    const pct = durVal > 0 ? Math.min(100, Math.max(2, (entry.time / durVal) * 100)) : 20;
    progTrack.style.display = "block";
    progFill.style.width = pct.toFixed(1) + "%";
  }

  const img = card.querySelector("img");
  const loader = card.querySelector(".loader");
  const dur = card.querySelector(".duration");
  if (cached) {
    applyThumb(cached, img, loader, dur);
  } else {
    if (entry && entry.duration) {
      dur.textContent = fmtTime(entry.duration);
      dur.style.display = "block";
    }
    card._start = () => enqueue(makeThumb(v, img, loader, dur));
    observer.observe(card);
  }

  card.addEventListener("click", onOpen);
  return card;
}

function renderContinue(q) {
  continueRow.innerHTML = "";
  if (q || cat !== ALL) {
    continueWrap.classList.remove("active");
    return;
  }
  const items = videos
    .filter(v => isContinue(progress[v.path]))
    .sort((a, b) => (progress[b.path].updated || 0) - (progress[a.path].updated || 0));

  if (!items.length) {
    continueWrap.classList.remove("active");
    return;
  }
  continueWrap.classList.add("active");
  items.forEach(v => {
    const targetIdx = shown.findIndex(x => x.path === v.path);
    const card = buildCard(v, () => {
      if (targetIdx > -1) openPlayer(targetIdx);
    }, true);
    continueRow.appendChild(card);
  });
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
        if (e.target._start) e.target._start();
      }
    });
  }, { rootMargin: "300px" });

  renderContinue(q);

  grid.innerHTML = "";
  if (!shown.length) {
    const d = document.createElement("div");
    d.className = "empty";
    d.textContent = videos.length ? "No matches" : "No videos found in this folder";
    grid.appendChild(d);
    return;
  }

  shown.forEach((v, i) => {
    grid.appendChild(buildCard(v, () => openPlayer(i), false));
  });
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

function openPlayer(i) {
  if (i < 0 || i >= shown.length) return;
  if (currentVideo && playerReady && !player.ended) {
    saveCurrentProgress(false, false);
  }
  idx = i;
  currentVideo = shown[i];
  playerReady = false;
  lastSaveAt = 0;

  const entry = progress[currentVideo.path];
  pendingSeek = isContinue(entry) ? entry.time : 0;
  $("resumeNote").textContent = pendingSeek ? "Resumed at " + fmtTime(pendingSeek) : "";
  updateModalWatchBtn();

  player.src = url(currentVideo);
  $("title").textContent = currentVideo.path;
  modal.classList.add("active");
}

function closePlayer() {
  if (currentVideo && playerReady && !player.ended) {
    saveCurrentProgress(false, false);
  }
  modal.classList.remove("active");
  player.pause();
  player.removeAttribute("src");
  player.load();
  idx = -1;
  currentVideo = null;
  playerReady = false;
  pendingSeek = 0;
  render();
}

player.addEventListener("loadedmetadata", () => {
  if (pendingSeek > 0) {
    if (!player.duration || pendingSeek < player.duration - 2) {
      player.currentTime = pendingSeek;
    }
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
player.addEventListener("pause", () => {
  if (playerReady && !player.ended) saveCurrentProgress(false, false);
});
player.addEventListener("seeked", () => {
  if (playerReady && !player.ended) {
    lastSaveAt = Date.now();
    saveCurrentProgress(false, false);
  }
});
player.addEventListener("ended", () => {
  if (!currentVideo) return;
  saveCurrentProgress(true, false);
  playerReady = false;
  if (idx + 1 < shown.length) openPlayer(idx + 1);
  else render();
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

$("close").onclick = closePlayer;
$("prev").onclick = () => openPlayer(idx - 1);
$("next").onclick = () => openPlayer(idx + 1);
modal.addEventListener("click", e => { if (e.target === modal) closePlayer(); });
document.addEventListener("keydown", e => {
  if (!modal.classList.contains("active")) return;
  if (e.key === "Escape") closePlayer();
  else if (e.key === "ArrowRight" && e.shiftKey) openPlayer(idx + 1);
  else if (e.key === "ArrowLeft" && e.shiftKey) openPlayer(idx - 1);
});
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden" && currentVideo && playerReady && !player.ended) {
    saveCurrentProgress(false, true);
  }
});
window.addEventListener("pagehide", () => {
  if (currentVideo && playerReady && !player.ended) {
    saveCurrentProgress(false, true);
  }
});
$("search").addEventListener("input", render);
$("sort").addEventListener("change", render);

Promise.all([
  fetch("/api/videos").then(r => {
    if (r.status === 401) { location.href = "/login"; throw new Error("auth"); }
    if (!r.ok) throw new Error("load");
    return r.json();
  }),
  fetch("/api/progress").then(r => {
    if (r.status === 401) { location.href = "/login"; throw new Error("auth"); }
    if (!r.ok) throw new Error("load");
    return r.json();
  }).catch(() => ({ root: "local", items: {}, has_file: false }))
]).then(([list, prog]) => {
  videos = list;
  rootId = prog.root || "local";
  if (prog.has_file || (prog.items && Object.keys(prog.items).length > 0)) {
    progress = prog.items || {};
    saveLocal();
  } else {
    progress = loadLocal();
  }
  renderCats();
  render();
}).catch(e => {
  if (e && e.message === "auth") return;
  count.textContent = "Could not load the video list";
});
</script>
</body>
</html>
"""


def is_video(path):
    return path.lower().endswith(EXTS)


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
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if not getattr(self, "_head_only", False):
            self.wfile.write(data)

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
        self.send_bytes(
            json.dumps({"error": "Authentication required"}).encode("utf-8"),
            "application/json",
            status=401,
        )

    def do_HEAD(self):
        self._head_only = True
        try:
            self.do_GET()
        finally:
            self._head_only = False

    def do_GET(self):
        path = unquote(self.path.split("?", 1)[0])
        try:
            if PASSWORD is not None and path == "/login":
                if self.is_authed():
                    return self.send_redirect("/", status=302)
                return self.send_login()

            if not self.is_authed():
                if path == "/":
                    return self.send_redirect("/login", status=302)
                return self.send_unauth()

            if path == "/":
                return self.send_bytes(PAGE.encode("utf-8"), "text/html; charset=utf-8")
            if path == "/api/videos":
                return self.send_bytes(json.dumps(scan()).encode("utf-8"), "application/json")
            if path == "/api/progress":
                with PROGRESS_LOCK:
                    payload = {
                        "root": ROOT_ID,
                        "items": load_progress(),
                        "has_file": os.path.isfile(progress_path()),
                    }
                return self.send_bytes(json.dumps(payload).encode("utf-8"), "application/json")
            if path.startswith("/v/"):
                full = os.path.realpath(os.path.join(ROOT, path[3:]))
                if full.startswith(ROOT + os.sep) and os.path.isfile(full) and is_video(full):
                    return self.send_file(full)
            self.send_error(404)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        path = unquote(self.path.split("?", 1)[0])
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

            if path != "/api/progress":
                return self.send_error(404)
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
            if not isinstance(rel, str) or not rel or rel.startswith("/"):
                return self.send_error(400)

            full = os.path.realpath(os.path.join(ROOT, rel))
            valid_file = full.startswith(ROOT + os.sep) and os.path.isfile(full) and is_video(full)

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

            self.send_bytes(json.dumps({"ok": True, "saved": saved}).encode("utf-8"), "application/json")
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
        if PASSWORD is not None:
            self.send_header("Cache-Control", "private")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if getattr(self, "_head_only", False):
            return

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
    global ROOT, ROOT_ID, PASSWORD
    ap = argparse.ArgumentParser(description="Video gallery for any folder")
    ap.add_argument("folder", nargs="?", default=".", help="folder with videos (default: current)")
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
    if generated_pw:
        print(f"Password: {PASSWORD}")
    elif PASSWORD is not None:
        print("Password protection: enabled")
    print("Press Ctrl+C to stop.")

    if args.open:
        threading.Thread(target=webbrowser.open, args=(f"http://localhost:{port}",), daemon=True).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
