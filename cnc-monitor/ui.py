#!/usr/bin/env python3
"""Web UI for the CNC Monitor add-on, served through HA ingress.

Ingress means Home Assistant proxies this panel behind its own auth, so no
port is exposed on the LAN. All paths in the page must be relative - HA
serves it under a generated prefix that changes.
"""
import hashlib
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import monitor

PORT = int(os.environ.get("INGRESS_PORT", "8099"))
# Home Assistant's ingress proxy. Shutdown and uploads are taken from nowhere else.
INGRESS_PEER = "172.30.32.2"
PIECE_MAX = 256 * 1024  # one request's worth of a file, not a limit on the file
PREVIEW_MAX = 10 * 1024 * 1024  # bytes; a browser struggles to draw more
FILE_NAME = re.compile(r"\w[\w .()+-]{0,120}\.(ngc|nc|gcode)", re.IGNORECASE)
_hashes = {}  # upload id -> checksum of the pieces the machine has confirmed
# Box for the 3D view until the machine reports its limits, in mm.
TRAVEL = [float(os.environ.get(f"TRAVEL_{a}") or d) for a, d in (("X", 300), ("Y", 300), ("Z", 100))]
HERE = Path(__file__).parent
# The installer's own logo, used instead of the bundled one when present.
CUSTOM_LOGO = Path("/share/cnc-monitor/logo.svg")

# Served from their own routes. osifont is LGPL v3 with font exception:
# https://github.com/hikikomori82/osifont
ASSETS = {
    "/gcode.js": ("gcode.js", "text/javascript; charset=utf-8"),
    "/upload.js": ("upload.js", "text/javascript; charset=utf-8"),
    "/view.js": ("view.js", "text/javascript; charset=utf-8"),
    "/font.woff": ("osifont-lgpl3fe.woff", "font/woff"),
}

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CNC Monitor</title>
<style>
@font-face { font-family: 'osifont'; src: url(./font.woff) format('woff'); font-display: swap; }
:root { color-scheme: light dark; --bg: #f4f5f7; --card: #fff; --text: #1c2430; --muted: #5d6878; --line: #dde1e8; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #111418; --card: #1a1f26; --text: #e8ebf0; --muted: #9aa5b5; --line: #2b323c; }
}
body { margin: 0; padding: 16px; background: var(--bg); color: var(--text);
       font-family: system-ui, -apple-system, "Segoe UI", sans-serif; }
h1 { margin: 0; font-family: 'osifont', system-ui, sans-serif; font-size: 1.25rem; white-space: nowrap; }
.title img { display: block; width: 100%; max-height: 220px; object-fit: contain; margin-bottom: 12px; }
.title div { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 4px 12px; }
/* Status and files on the left, the 3D view over the log on the right; one column when narrow. */
main { display: grid; gap: 16px; grid-template-columns: minmax(320px, 440px) minmax(0, 1fr);
       grid-template-rows: auto 1fr 220px;
       grid-template-areas: "status position" "files position" "files log";
       min-height: calc(100vh - 32px); }
@media (max-width: 900px) {
  main { grid-template-columns: minmax(0, 1fr); grid-template-rows: auto;
         grid-template-areas: "status" "files" "position" "log"; min-height: 0; }
}
section { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 16px; }
#status-card { grid-area: status; }
#position-card { grid-area: position; display: flex; flex-direction: column; }
#files-card { grid-area: files; display: flex; flex-direction: column; min-height: 240px; }
/* The whole panel takes dropped files; the icon opens the file picker. */
#files-card.over { border: 1px dashed #38bdf8; box-shadow: inset 0 0 0 1px #38bdf8; }
.head { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 6px; }
.head h2 { margin: 0; }
#pick { display: flex; padding: 4px; border: 1px solid var(--line); border-radius: 6px; cursor: pointer; }
#pick:hover, #pick:focus-within { border-color: #38bdf8; }
/* Out of sight but still reachable with the keyboard. */
#pick input { position: absolute; width: 1px; height: 1px; opacity: 0; }
#upload-state { display: block; margin-bottom: 8px; white-space: pre-line; overflow-wrap: anywhere; }
/* A zero basis, so many files scroll instead of stretching the page. */
#files-box { flex: 1 1 0; min-height: 0; overflow: auto; margin-top: 8px; }
#files { display: grid; gap: 8px; grid-template-columns: minmax(0, 1fr); }
#files button { display: flex; flex-direction: column; gap: 4px; margin: 0; padding: 8px 10px; text-align: left;
                border: 1px solid var(--line); border-radius: 8px; background: var(--bg); color: var(--text); font: inherit; }
#files button:hover, #files button.selected { border-color: #38bdf8; }
#files strong { font-size: 0.85rem; overflow-wrap: anywhere; }
#log-card { grid-area: log; display: flex; flex-direction: column; }
h2 { margin: 0 0 6px; font-family: 'osifont', system-ui, sans-serif; font-size: 1.25rem; }
#position-card button[aria-pressed="true"] { border-color: #38bdf8; color: #38bdf8; }
.tabs { margin-bottom: 8px; border-bottom: 1px solid var(--line); }
#preview-info { display: block; white-space: pre-line; overflow-wrap: anywhere; }
p { margin: 0; color: var(--muted); }
/* The same status dot as Trade Analyst. */
#summary { color: var(--text); display: flex; align-items: center; gap: 6px; }
#summary::before { content: ""; width: 8px; height: 8px; flex-shrink: 0; border-radius: 50%; background: #e53935; }
#summary.online::before { background: #43a047; }
dl { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin: 16px 0; }
dt { color: var(--muted); font-size: 0.85rem; }
dd { margin: 0; font-size: 1.5rem; font-variant-numeric: tabular-nums; }
small { color: var(--muted); }
#shutdown { margin: 16px 12px 0 0; border: 1px solid color-mix(in srgb, var(--muted) 60%, transparent); border-radius: 6px; padding: 4px 12px;
            background: none; color: var(--muted); font-size: 0.85rem;
            display: inline-flex; align-items: center; gap: 6px; vertical-align: middle; }
#shutdown:hover:enabled, #shutdown:focus-visible { border-color: #e53935; color: #e53935; }
#shutdown:disabled { opacity: 0.4; cursor: default; }
canvas { display: block; flex: 1 1 0; width: 100%; min-height: 420px; touch-action: none; cursor: grab; }
/* A zero basis, so a long log scrolls instead of stretching the page. */
pre { flex: 1 1 0; min-height: 0; overflow: auto; margin: 0; font-size: 0.8rem; white-space: pre-wrap; }
@media (max-width: 900px) { canvas { flex: none; height: 420px; } pre, #files-box { flex: none; max-height: 320px; } }
button { margin: 0 6px 8px 0; padding: 4px 12px; border: 1px solid var(--line); border-radius: 6px;
         background: var(--bg); color: var(--text); cursor: pointer; }
</style>
</head>
<body>
<main>
  <section id="status-card">
    <div class="title">
      <img src="./logo.svg?v=__LOGO__" alt="Logo">
      <div>
        <h1>CNC Monitor</h1>
        <p id="summary">Loading…</p>
      </div>
    </div>
    <dl>
      <div><dt>State</dt><dd id="state">–</dd></div>
      <div><dt>Program</dt><dd id="interp">–</dd></div>
      <div></div>
      <div><dt>X (mm)</dt><dd id="x">–</dd></div>
      <div><dt>Y (mm)</dt><dd id="y">–</dd></div>
      <div><dt>Z (mm)</dt><dd id="z">–</dd></div>
    </dl>
    <small>Positions are machine coordinates and mean something only after homing.
    This is a display, not a safety signal.</small>
    <div><button id="shutdown" disabled>
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"
           stroke-linecap="round" aria-hidden="true"><path d="M12 3v9M7 6.3a8 8 0 1 0 10 0"/></svg>
      Shut down Pi</button><small id="answer"></small></div>
  </section>
  <section id="files-card">
    <div class="head">
      <h2>Files on the Pi</h2>
      <label id="pick" title="Upload G-code">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
             stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M12 16V4M7 9l5-5 5 5M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"/></svg>
        <input type="file" id="file" accept=".ngc,.nc,.gcode" multiple aria-label="Upload G-code"></label>
    </div>
    <small id="upload-state">Drop G-code on this panel. Files are saved, not run.</small>
    <div id="files-box"><div id="files"></div></div>
    <small id="files-state">No file list received.</small>
  </section>
  <section id="position-card">
    <h2>3D View</h2>
    <div class="tabs">
      <button id="tab-live" aria-pressed="true">Live</button><button id="tab-preview" aria-pressed="false">Preview</button>
    </div>
    <div>
      <button data-view="iso">3D</button><button data-view="top">Top</button>
      <button data-view="front">Front</button><button data-view="side">Side</button>
      <button id="clear">Clear trail</button>
    </div>
    <canvas id="view"></canvas>
    <small id="preview-info" hidden></small>
    <small>Drag to rotate, scroll to zoom.</small>
  </section>
  <section id="log-card">
    <h2>Log</h2>
    <pre id="log">No log received.</pre>
  </section>
</main>
<script src="./gcode.js"></script>
<script src="./view.js"></script>
<script src="./upload.js"></script>
<script>
const STATES = {estop: "E-stop", estop_reset: "E-stop reset", off: "Off", on: "On"};
const INTERP = {idle: "Idle", reading: "Running", paused: "Paused", waiting: "Running"};
const BROKER = {"not configured": "No MQTT broker configured", connecting: "Connecting to the MQTT broker…",
                refused: "The MQTT broker refused the login"};
const view = createView(document.getElementById("view"));
for (const b of document.querySelectorAll("[data-view]")) b.onclick = () => view.look(b.dataset.view);
document.getElementById("clear").onclick = () => fetch("./clear", {method: "POST"});
let epoch = "", seq = 0;
const shutdown = document.getElementById("shutdown");
shutdown.onclick = async () => {
  if (!confirm("Shut down the machine's Pi?\\n\\nIt can only be started again at the machine.")) return;
  answered = false;  // so the next refresh does not wipe this text
  show("answer", "Sending…");
  const sent = await fetch("./shutdown", {method: "POST", headers: {"X-Requested-With": "cnc-monitor"}})
    .then(r => r.ok, () => false);
  show("answer", sent ? "Sent. Waiting for the machine…" : "Could not send the request.");
  if (sent) setTimeout(() => {
    if (document.getElementById("answer").textContent.startsWith("Sent"))
      show("answer", "No answer from the machine.");
  }, 10000);
};
let answered = false;  // the text beside the button came from the machine
// One file at a time; files added meanwhile join the queue.
const queue = [], failed = [];
let uploading = false, saved = 0;
async function addFiles(files) {
  queue.push(...files);
  if (uploading) return;
  uploading = true;
  while (queue.length) {
    const file = queue.shift();
    show("upload-state", `Uploading ${file.name}…`);
    const reply = await uploadFile(file, {
      progress: part => show("upload-state", `Uploading ${file.name}… ${Math.floor(part * 100)}%`),
      confirmOverwrite: name => confirm(`${name} is already on the Pi. Replace it?`),
    });
    if (reply.ok) saved++;
    else failed.push(`${file.name}: ${reply.message || "Upload failed."}`);
  }
  const done = saved ? [`Saved ${saved} ${saved === 1 ? "file" : "files"}.`] : [];
  show("upload-state", [...done, ...failed].join("\\n"));
  uploading = false;
  saved = failed.length = 0;
}
const picker = document.getElementById("file"), card = document.getElementById("files-card");
picker.onchange = () => {
  addFiles(picker.files);
  picker.value = "";  // so the same file can be chosen again
};
const hasFiles = e => e.dataTransfer.types.includes("Files");
// A file dropped beside the panel must not make the browser open it.
for (const type of ["dragover", "drop"])
  window.addEventListener(type, e => { if (hasFiles(e)) e.preventDefault(); });
card.addEventListener("dragover", e => { if (hasFiles(e)) card.classList.add("over"); });
card.addEventListener("dragleave", e => { if (!card.contains(e.relatedTarget)) card.classList.remove("over"); });
card.addEventListener("drop", e => {
  card.classList.remove("over");
  addFiles(e.dataTransfer.files);
});
function show(id, text) { document.getElementById(id).textContent = text ?? "–"; }
async function refresh() {
  try {
    const d = await (await fetch(`./status?epoch=${epoch}&seq=${seq}`, {cache: "no-store"})).json();
    const s = d.status;
    show("summary", BROKER[d.broker] ?? (d.online ? "Machine online" : "Machine offline"));
    document.getElementById("summary").classList.toggle("online", d.broker === "connected" && d.online);
    // Stays usable while LinuxCNC is closed: the Pi may still be on.
    shutdown.disabled = d.broker !== "connected";
    if (d.result) show("answer", d.result.message || (d.result.ok ? "Shutting down." : "Refused."));
    else if (answered) show("answer", "");
    answered = Boolean(d.result);
    show("state", STATES[s.state]);
    show("interp", INTERP[s.interp]);
    for (const axis of ["x", "y", "z"])
      show(axis, typeof s[axis] === "number" ? s[axis].toFixed(2) : null);
    const t = d.trail, at = [s.x, s.y, s.z];
    ({epoch, seq} = t);
    const changed = JSON.stringify([offsets, travel]);
    offsets = s.offsets ?? offsets;  // the last known, also while offline
    travel = d.limits;
    if (tab === "preview" && changed !== JSON.stringify([offsets, travel])) showPreview();
    view.update(d.limits, t.points, t.reset, at.every(v => typeof v === "number") ? at : null);
  } catch (e) {
    show("summary", "Cannot reach the add-on");
    document.getElementById("summary").classList.remove("online");
    shutdown.disabled = true;
    for (const id of ["state", "interp", "x", "y", "z"]) show(id, null);
  }
  setTimeout(refresh, 500);
}
async function refreshLog() {
  try {
    const lines = await (await fetch("./log", {cache: "no-store"})).json();
    const box = document.getElementById("log");
    const text = lines.map(([time, line]) => time === null ? line : `${stamp(time)}  ${line}`)
                      .join("\\n") || "No log received.";
    if (box.textContent !== text) {
      // Follow new lines unless the reader has scrolled up.
      const atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 20;
      box.textContent = text;
      if (atEnd) box.scrollTop = box.scrollHeight;
    }
  } catch (e) {}
  setTimeout(refreshLog, 5000);
}
let tab = "live", selected = null, job = null, jobNote = "Select a file in the list to preview it.";
let offsets = null, travel = null, loading = 0;
function showPreview() {
  const info = document.getElementById("preview-info");
  info.hidden = tab !== "preview";
  document.getElementById("clear").hidden = tab !== "live";
  for (const name of ["live", "preview"])
    document.getElementById(`tab-${name}`).setAttribute("aria-pressed", tab === name);
  if (tab === "live") return view.preview(null);
  if (!job) {
    info.textContent = jobNote;
    return view.preview({rapid: [], feed: []});
  }
  const map = path => path.map(p => p && toMachine(p, offsets));
  const paths = {rapid: map(job.rapid), feed: map(job.feed)};
  view.preview(paths);
  const size = extents(job.feed), all = extents(paths.rapid, paths.feed);
  const lines = [selected];
  if (size) lines.push("Cutting moves: " + size.map(([a, b], i) => `${"XYZ"[i]} ${a.toFixed(1)} to ${b.toFixed(1)}`).join(", ") + " mm");
  else lines.push("No cutting moves found.");
  if (!offsets) lines.push("The work offset is not known, so the path is drawn from machine zero.");
  else if (all && travel) {
    const out = [..."XYZ"].filter((_, i) => all[i][0] < travel[i][0] - 0.01 || all[i][1] > travel[i][1] + 0.01);
    lines.push(out.length ? `⚠ Goes outside the travel in ${out.join(", ")}.` : "Within the travel at the current work offset.");
  }
  info.textContent = [...lines, ...job.warnings.map(w => "⚠ " + w)].join("\\n");
}
async function openFile(name) {
  const mine = ++loading;
  [tab, selected, job, jobNote] = ["preview", name, null, `Loading ${name}…`];
  markSelected();
  showPreview();
  let result = null, note = "";
  const size = sizes.get(name) ?? 0, pieces = [];
  const id = Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
  try {
    for (let offset = 0, done = false; !done && mine === loading && !note;) {
      jobNote = `Loading ${name}… ${size ? Math.min(99, Math.floor(offset / size * 100)) : 0}%`;
      showPreview();
      const response = await fetch(`./file?${new URLSearchParams({name, id, offset})}`,
        {cache: "no-store", headers: {"X-Requested-With": "cnc-monitor"}});
      if (!response.ok) { note = (await response.json()).message; break; }
      const piece = await response.arrayBuffer();
      pieces.push(piece);
      offset += piece.byteLength;
      done = piece.byteLength < PIECE;  // the same size as an upload's pieces
    }
    if (!note && mine === loading) {
      jobNote = `Drawing ${name}… 100%`;
      showPreview();
      await new Promise(resolve => setTimeout(resolve, 30));  // let it show
      result = parseGcode(await new Blob(pieces).text());
    }
  } catch (e) {
    note = "Cannot reach the add-on";
  }
  if (mine !== loading) return;  // another file was chosen meanwhile
  [job, jobNote] = [result, note];
  showPreview();
}
function markSelected() {
  for (const tile of document.getElementById("files").children)
    tile.classList.toggle("selected", tile.firstChild.textContent === selected);
}
for (const name of ["live", "preview"])
  document.getElementById(`tab-${name}`).onclick = () => { tab = name; showPreview(); };
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const two = n => String(n).padStart(2, "0");
function stamp(seconds) {
  const d = new Date(seconds * 1000);
  return `${two(d.getDate())}-${MONTHS[d.getMonth()]}-${two(d.getFullYear() % 100)} ` +
         `${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())}`;
}
const fileSize = n => n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`;
let listed = "";
const sizes = new Map();
async function refreshFiles() {
  try {
    const files = await (await fetch("./files", {cache: "no-store"})).json();
    if (files && JSON.stringify(files) !== listed) {
      listed = JSON.stringify(files);
      for (const f of files) sizes.set(f.name, f.size);
      files.sort((a, b) => b.modified - a.modified || a.name.localeCompare(b.name));  // newest first
      document.getElementById("files").replaceChildren(...files.map(f => {
        const tile = document.createElement("button");
        const name = document.createElement("strong"), detail = document.createElement("small");
        name.textContent = f.name;
        detail.textContent = `${stamp(f.modified)} · ${fileSize(f.size)}`;
        tile.append(name, detail);
        tile.title = "Preview";
        tile.onclick = () => openFile(f.name);
        return tile;
      }));
      show("files-state", files.length ? "" : "The folder is empty.");
      markSelected();
    }
  } catch (e) {}
  setTimeout(refreshFiles, 5000);
}
refresh();
refreshLog();
refreshFiles();
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            # A new address for each file, so a browser cannot show an old logo.
            logo = CUSTOM_LOGO if CUSTOM_LOGO.is_file() else HERE / "logo.svg"
            version = str(logo.stat().st_mtime_ns)
            self._send(PAGE.replace("__LOGO__", version).encode(),
                       "text/html; charset=utf-8", "no-store")
        elif path == "/status":
            query = parse_qs(urlsplit(self.path).query)
            seq = query.get("seq", ["0"])[0]
            data = monitor.snapshot()
            x, y, z = TRAVEL  # X and Y from 0 upwards, Z from 0 downwards
            data["limits"] = monitor.limits() or [[0, x], [0, y], [-z, 0]]
            data["trail"] = monitor.trail_since(query.get("epoch", [""])[0],
                                                int(seq) if seq.isdigit() else 0)
            self._send(json.dumps(data).encode(), "application/json", "no-store")
        elif path == "/log":
            self._send(json.dumps(monitor.log_lines()).encode(), "application/json", "no-store")
        elif path == "/files":
            self._send(json.dumps(monitor.files()).encode(), "application/json", "no-store")
        elif path == "/file":
            self._send_file()
        elif path == "/logo.svg":
            logo = CUSTOM_LOGO if CUSTOM_LOGO.is_file() else HERE / "logo.svg"
            self._send(logo.read_bytes(), "image/svg+xml", "no-cache")
        elif path in ASSETS:
            name, content_type = ASSETS[path]
            self._send((HERE / name).read_bytes(), content_type, "no-cache")
        else:
            self.send_error(404)

    def _send_file(self):
        """One piece of a G-code file; the page asks for them in turn and shows how far it is."""
        query = parse_qs(urlsplit(self.path).query)
        name, read_id, offset = (query.get(key, [""])[0] for key in ("name", "id", "offset"))
        if not self._from_the_page():
            status, message = 403, "Refused"
        elif not (FILE_NAME.fullmatch(name) and re.fullmatch("[a-z0-9]{1,32}", read_id) and offset.isdigit()):
            status, message = 400, "This file name cannot be previewed"
        elif int(offset) >= PREVIEW_MAX:
            status, message = 413, "Too large to preview (over 10 MB)"
        else:
            ok, piece = monitor.read_piece(read_id, name, int(offset))
            if ok:
                return self._send(piece, "application/octet-stream", "no-store")
            status, message = 502, piece
        self._send(json.dumps({"message": message}).encode(), "application/json", "no-store", status)

    def _from_the_page(self):
        # The header cannot be set by another site's form.
        return (self.client_address[0] == INGRESS_PEER
                and self.headers.get("X-Requested-With") == "cnc-monitor")

    def _upload(self):
        query = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
        length = int(self.headers.get("Content-Length") or 0)
        upload_id, seq = query.get("id", ""), query.get("seq", "")
        if not (re.fullmatch("[a-z0-9]{1,32}", upload_id) and seq.isdigit() and 0 <= length <= PIECE_MAX):
            return self.send_error(400)
        body, op = self.rfile.read(length), query.get("op")
        if op == "start":
            name, size = query.get("name", ""), query.get("size", "")
            if not (FILE_NAME.fullmatch(name) and size.isdigit()):
                reply = {"ok": False, "message": "Only .ngc, .nc or .gcode files, with a plain name."}
            else:
                _hashes[upload_id] = hashlib.sha256()
                reply = monitor.upload_step(upload_id, int(seq), "start", json.dumps(
                    {"name": name, "size": int(size), "overwrite": query.get("overwrite") == "1"}))
        elif upload_id not in _hashes:
            reply = {"ok": False, "message": "The upload was interrupted. Try again."}
        elif op == "piece":
            reply = monitor.upload_step(upload_id, int(seq), "piece", body)
            if reply["ok"]:
                _hashes[upload_id].update(body)
        elif op == "end":
            reply = monitor.upload_step(upload_id, int(seq), "end", json.dumps(
                {"sha256": _hashes.pop(upload_id).hexdigest()}), timeout=120)
        else:
            return self.send_error(400)
        self._send(json.dumps(reply).encode(), "application/json", "no-store")

    def do_POST(self):
        if urlsplit(self.path).path == "/upload":
            if not self._from_the_page():
                self.send_error(403)
            else:
                self._upload()
        elif self.path == "/clear":
            monitor.clear_trail()  # the display only; nothing goes to the machine
            self._send(b"", "text/plain", "no-store")
        elif self.path == "/shutdown":
            if not self._from_the_page():
                self.send_error(403)
            elif monitor.request_shutdown():
                self._send(b"", "text/plain", "no-store")
            else:
                self.send_error(503)
        else:
            self.send_error(404)

    def _send(self, body, content_type, cache, status=200):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass  # one log line per page load is noise in the add-on log


if __name__ == "__main__":
    monitor.start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
