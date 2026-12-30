#!/usr/bin/env python3
"""Local graphical window for the Plex M3U exporter.

Works on macOS and Windows with the Python you already have. It does not
need Tk. The page is served only on this computer, and the token is not
written to disk by this program.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from itertools import count

import plex_m3u_export as exporter

HOST = "127.0.0.1"
PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Plex M3U Export</title>
<style>
  :root {
    color-scheme: dark;
    --bg: #12110f;
    --panel: #1c1a16;
    --ink: #f4f0e6;
    --muted: #b3a898;
    --line: #343028;
    --accent: #e0a23a;
    --accent-ink: #1a1408;
    --danger: #ffd2cb;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: var(--bg);
    color: var(--ink);
    font: 15px/1.45 "Segoe UI", "Avenir Next", "Helvetica Neue", sans-serif;
  }
  main { max-width: 920px; margin: 0 auto; padding: 28px 20px 56px; }
  h1 { font-size: 28px; letter-spacing: -0.03em; margin: 0 0 6px; font-weight: 650; }
  .lede { color: var(--muted); margin: 0 0 18px; }
  section {
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 14px;
    padding: 16px;
    margin-bottom: 14px;
  }
  h2 {
    font-size: 12px;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--muted);
    margin: 0 0 12px;
  }
  .field { display: block; margin-bottom: 10px; }
  .field > span, .check span { color: var(--muted); }
  .field > span { display: block; margin-bottom: 4px; font-size: 13px; }
  input[type="text"], input[type="password"], select {
    width: 100%;
    background: #100e0c;
    color: var(--ink);
    border: 1px solid var(--line);
    border-radius: 8px;
    padding: 9px 10px;
    font: inherit;
  }
  .row { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
  .split { display: grid; grid-template-columns: 1fr auto; gap: 8px; align-items: center; }
  button {
    background: #2a261f;
    color: var(--ink);
    border: 1px solid var(--line);
    border-radius: 8px;
    padding: 9px 12px;
    font: inherit;
    cursor: pointer;
  }
  button.primary { background: var(--accent); color: var(--accent-ink); border-color: transparent; font-weight: 650; }
  button:disabled { opacity: 0.55; cursor: wait; }
  .toolbar { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  #list { display: flex; flex-direction: column; gap: 6px; max-height: 280px; overflow: auto; }
  #list label {
    display: grid;
    grid-template-columns: auto 1fr auto;
    gap: 10px;
    align-items: center;
    padding: 8px 10px;
    border-radius: 8px;
    background: #14120f;
  }
  #list .meta { color: var(--muted); font-size: 13px; }
  #log {
    min-height: 140px;
    max-height: 260px;
    overflow: auto;
    background: #100e0c;
    border-radius: 8px;
    padding: 10px 12px;
    font: 12px/1.5 ui-monospace, "Cascadia Mono", "SFMono-Regular", Consolas, monospace;
    white-space: pre-wrap;
  }
  .banner { display: none; margin: 0 0 12px; padding: 10px 12px; border-radius: 8px; background: #3a221d; color: var(--danger); }
  .hint { color: var(--muted); font-size: 13px; margin: 4px 0 0; }
  .check { display: flex; gap: 8px; align-items: center; margin: 8px 0; }
  @media (max-width: 700px) { .row { grid-template-columns: 1fr; } }
</style>
</head>
<body>
<main>
  <h1>Plex M3U Export</h1>
  <p class="lede">Writes the playlists you pick, and can download every track in them. The token stays on this computer.</p>
  <p class="banner" id="banner"></p>

  <section>
    <h2>Server</h2>
    <label class="field"><span>Plex server URL</span><input id="url" type="text" placeholder="http://192.168.1.10:32400" autocomplete="off"></label>
    <div class="row">
      <label class="field"><span>Plex token</span><input id="token" type="password" autocomplete="off"></label>
      <label class="field"><span>Playlist type</span>
        <select id="type"><option value="audio">audio</option><option value="all">all</option></select>
      </label>
    </div>
    <label class="check"><input id="showToken" type="checkbox"><span>Show token</span></label>
    <label class="check"><input id="remember" type="checkbox"><span>Remember token on this computer</span></label>
    <button id="load" type="button">Load playlists</button>
  </section>

  <section>
    <h2>Playlists</h2>
    <div class="toolbar">
      <button id="all" type="button">Select all</button>
      <button id="none" type="button">Select none</button>
      <span class="hint" id="count">None loaded</span>
    </div>
    <div id="list"></div>
  </section>

  <section>
    <h2>Save</h2>
    <label class="field"><span>Output folder for the .m3u8 files</span>
      <span class="split"><input id="output" type="text" placeholder="/Users/you/Playlists"><button type="button" data-browse="output">Browse</button></span>
    </label>
    <div class="row">
      <label class="field"><span>Plex path prefix</span><input id="prefix" type="text" value="/music/"></label>
      <label class="field"><span>Replace that prefix with</span><input id="replace" type="text" value="../"></label>
    </div>
    <label class="field"><span>Extra folder to create, optional</span>
      <span class="split"><input id="extra" type="text"><button type="button" data-browse="extra">Browse</button></span>
    </label>
    <label class="check"><input id="download" type="checkbox"><span>Download the tracks in the selected playlists</span></label>
    <div id="downloadFields" hidden>
      <label class="field"><span>Download folder</span>
        <span class="split"><input id="downloadDir" type="text"><button type="button" data-browse="downloadDir">Browse</button></span>
      </label>
      <label class="field"><span>Local music folder, optional</span>
        <span class="split"><input id="library" type="text" placeholder="Leave empty to download from Plex"><button type="button" data-browse="library">Browse</button></span>
      </label>
      <p class="hint">If this computer has the files Plex calls /music/, choose that folder and the tracks are copied. On a Mac or Windows PC, leave it empty.</p>
    </div>
  </section>

  <section>
    <div class="toolbar">
      <button id="export" class="primary" type="button">Export</button>
      <button id="quit" type="button">Quit</button>
    </div>
    <div id="log" aria-live="polite"></div>
  </section>
</main>
<script>
const $ = (id) => document.getElementById(id);
const fields = ["url", "token", "type", "output", "prefix", "replace", "extra", "downloadDir", "library"];

function showError(message) {
  const banner = $("banner");
  banner.textContent = message || "";
  banner.style.display = message ? "block" : "none";
}

function log(line) {
  const box = $("log");
  box.textContent += (box.textContent ? "\\n" : "") + line;
  box.scrollTop = box.scrollHeight;
}

function selectedKeys() {
  return [...document.querySelectorAll("#list input:checked")].map((input) => input.dataset.key);
}

function updateCount() {
  const total = document.querySelectorAll("#list input").length;
  const picked = selectedKeys().length;
  $("count").textContent = total ? picked + " of " + total + " selected" : "None loaded";
  $("export").textContent = picked ? "Export " + picked + " playlist" + (picked === 1 ? "" : "s") : "Export";
}

function toggleDownload() {
  $("downloadFields").hidden = !$("download").checked;
}

function saveSettings() {
  const data = {
    url: $("url").value.trim(),
    type: $("type").value,
    output: $("output").value.trim(),
    prefix: $("prefix").value,
    replace: $("replace").value,
    extra: $("extra").value.trim(),
    downloadDir: $("downloadDir").value.trim(),
    library: $("library").value.trim(),
    download: $("download").checked,
    remember: $("remember").checked
  };
  if (data.remember) data.token = $("token").value;
  localStorage.setItem("plex-m3u-export", JSON.stringify(data));
}

function loadSettings() {
  try {
    const data = JSON.parse(localStorage.getItem("plex-m3u-export") || "{}");
    ["url", "type", "output", "prefix", "replace", "extra", "downloadDir", "library"].forEach((id) => {
      if (data[id]) $(id).value = data[id];
    });
    $("download").checked = !!data.download;
    $("remember").checked = !!data.remember;
    if (data.remember && data.token) $("token").value = data.token;
  } catch (error) {}
  toggleDownload();
}

function renderPlaylists(rows) {
  const list = $("list");
  list.replaceChildren();
  rows.forEach((row) => {
    const label = document.createElement("label");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = true;
    input.dataset.key = row.ratingKey;
    input.addEventListener("change", updateCount);
    const title = document.createElement("span");
    title.textContent = row.title;
    const meta = document.createElement("span");
    meta.className = "meta";
    meta.textContent = row.tracks + (row.smart ? " smart" : "") + (row.type && row.type !== "audio" ? " " + row.type : "");
    label.append(input, title, meta);
    list.append(label);
  });
  updateCount();
}

async function post(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body || {})
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Request failed");
  return data;
}

async function watch(job) {
  let since = 0;
  for (;;) {
    const response = await fetch("/api/jobs/" + job + "?since=" + since);
    const data = await response.json();
    (data.lines || []).forEach(log);
    since = data.next || since;
    if (data.done) {
      log(data.code === 0 ? "Finished." : "Finished with errors.");
      return data.code;
    }
    await new Promise((resolve) => setTimeout(resolve, 400));
  }
}

$("showToken").addEventListener("change", () => {
  $("token").type = $("showToken").checked ? "text" : "password";
});
$("download").addEventListener("change", toggleDownload);
$("all").addEventListener("click", () => {
  document.querySelectorAll("#list input").forEach((input) => { input.checked = true; });
  updateCount();
});
$("none").addEventListener("click", () => {
  document.querySelectorAll("#list input").forEach((input) => { input.checked = false; });
  updateCount();
});
document.querySelectorAll("[data-browse]").forEach((button) => {
  button.addEventListener("click", async () => {
    showError("");
    try {
      const data = await post("/api/browse");
      if (data.path) $(button.dataset.browse).value = data.path;
      else showError("The folder picker was cancelled. You can type the path instead.");
    } catch (error) {
      showError(error.message);
    }
  });
});
$("load").addEventListener("click", async () => {
  showError("");
  saveSettings();
  $("load").disabled = true;
  try {
    const data = await post("/api/playlists", {
      url: $("url").value.trim(),
      token: $("token").value,
      playlist_type: $("type").value
    });
    renderPlaylists(data.playlists || []);
    if (!data.playlists || !data.playlists.length) showError("No playlists matched.");
  } catch (error) {
    showError(error.message);
  } finally {
    $("load").disabled = false;
  }
});
$("export").addEventListener("click", async () => {
  showError("");
  const keys = selectedKeys();
  if (!keys.length) {
    showError("Select at least one playlist.");
    return;
  }
  if ($("download").checked && !$("downloadDir").value.trim()) {
    showError("Choose a download folder, or turn off track download.");
    return;
  }
  saveSettings();
  $("export").disabled = true;
  $("log").textContent = "";
  try {
    const data = await post("/api/export", {
      url: $("url").value.trim(),
      token: $("token").value,
      playlist_type: $("type").value,
      output: $("output").value.trim(),
      prefix: $("prefix").value,
      replace: $("replace").value,
      extra_dir: $("extra").value.trim(),
      download: $("download").checked,
      download_dir: $("downloadDir").value.trim(),
      library_root: $("library").value.trim(),
      rating_keys: keys
    });
    await watch(data.job);
  } catch (error) {
    showError(error.message);
  } finally {
    $("export").disabled = false;
  }
});
$("quit").addEventListener("click", async () => {
  try { await post("/api/shutdown"); } catch (error) {}
  document.body.innerHTML = "<main><h1>Closed</h1><p class=\"lede\">You can close this tab.</p></main>";
});
loadSettings();
updateCount();
</script>
</body>
</html>
"""

SERVER = None
GUARD = threading.Lock()
JOBS = {}
RUNNING = {"id": None}
JOB_IDS = count(1)


class LineLog(StringIO):
    def __init__(self, sink):
        super().__init__()
        self.sink = sink
        self.pending = ""

    def write(self, text):
        self.pending += text
        while "\n" in self.pending:
            line, self.pending = self.pending.split("\n", 1)
            if line.strip():
                self.sink.append(line)
        return len(text)

    def flush(self):
        if self.pending.strip():
            self.sink.append(self.pending.strip())
        self.pending = ""


def public_error(exc: BaseException, token: str = "") -> str:
    message = str(exc) or exc.__class__.__name__
    if token and token in message:
        message = message.replace(token, "[token]")
    return message


def connection(payload: dict) -> tuple[str, str]:
    url = str(payload.get("url") or "").strip().rstrip("/")
    token = str(payload.get("token") or "").strip()
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Plex URL must start with http:// or https://.")
    if not token:
        raise ValueError("Plex token is required.")
    return url, token


def pick_folder(platform: str | None = None, runner=None) -> str:
    """Open the operating system's folder picker. Empty string means cancelled."""
    system = sys.platform if platform is None else platform
    run = runner or subprocess.run
    try:
        if system == "darwin":
            completed = run(
                ["osascript", "-e", 'POSIX path of (choose folder with prompt "Choose a folder")'],
                capture_output=True,
                text=True,
                timeout=300,
            )
        elif system == "win32":
            command = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$dialog = New-Object System.Windows.Forms.FolderBrowserDialog; "
                "if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) "
                "{ Write-Output $dialog.SelectedPath }"
            )
            completed = run(
                ["powershell", "-NoProfile", "-STA", "-Command", command],
                capture_output=True,
                text=True,
                timeout=300,
            )
        else:
            completed = None
            for command in (
                ["zenity", "--file-selection", "--directory"],
                ["kdialog", "--getexistingdirectory"],
            ):
                try:
                    completed = run(command, capture_output=True, text=True, timeout=300)
                except OSError:
                    continue
                if completed.returncode == 0 and (completed.stdout or "").strip():
                    return completed.stdout.strip()
            return ""
        if getattr(completed, "returncode", 1) != 0:
            return ""
        return (completed.stdout or "").strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def api_playlists(payload: dict) -> tuple[int, dict]:
    try:
        url, token = connection(payload)
    except ValueError as exc:
        return 400, {"error": str(exc)}
    try:
        rows = exporter.list_playlists(url, token, str(payload.get("playlist_type") or "audio"))
    except exporter.PlexError as exc:
        return 502, {"error": public_error(exc, token)}
    playlists = []
    for item in rows:
        playlists.append(
            {
                "ratingKey": str(item.get("ratingKey") or ""),
                "title": str(item.get("title") or "(untitled)"),
                "tracks": item.get("leafCount", "?"),
                "type": str(item.get("playlistType") or ""),
                "smart": str(item.get("smart")) in {"1", "true", "True"},
            }
        )
    return 200, {"playlists": playlists}


def _run_export(job_id: str, payload: dict) -> None:
    job = JOBS[job_id]
    token = str(payload.get("token") or "")
    log = LineLog(job["lines"])
    code = 1
    try:
        url, token = connection(payload)
        output = str(payload.get("output") or "").strip()
        if not output:
            raise ValueError("Output folder is required.")
        download = bool(payload.get("download"))
        download_dir = str(payload.get("download_dir") or "").strip()
        if download and not download_dir:
            raise ValueError("Download folder is required.")
        wanted = [str(key) for key in payload.get("rating_keys") or [] if str(key)]
        if not wanted:
            raise ValueError("Select at least one playlist.")
        with redirect_stdout(log):
            print(f"Connecting to {url} ...")
            rows = exporter.list_playlists(url, token, str(payload.get("playlist_type") or "audio"))
            indexes = [index for index, item in enumerate(rows) if str(item.get("ratingKey") or "") in wanted]
            if not indexes:
                raise exporter.PlexError("None of the selected playlists are on the server anymore.")
            _written, stats = exporter.export_playlists(
                base_url=url,
                token=token,
                playlists=rows,
                indexes=indexes,
                output_dir=output,
                prefix=str(payload.get("prefix") if payload.get("prefix") is not None else "/music/"),
                replacement=str(payload.get("replace") if payload.get("replace") is not None else "../"),
                extra_dir=str(payload.get("extra_dir") or ""),
                dry_run=bool(payload.get("dry_run")),
                download_dir=download_dir if download else "",
                library_root=str(payload.get("library_root") or ""),
            )
            print(f"Done. {len(indexes)} playlist(s).")
        log.flush()
        failed = stats["failed"] and not (stats["copied"] or stats["downloaded"] or stats["exists"])
        code = 1 if download and failed else 0
    except (exporter.PlexError, ValueError, OSError) as exc:
        log.write(public_error(exc, token) + "\n")
        log.flush()
        code = 1
    finally:
        job["code"] = code
        job["done"] = True
        with GUARD:
            if RUNNING["id"] == job_id:
                RUNNING["id"] = None


def api_export(payload: dict) -> tuple[int, dict]:
    try:
        connection(payload)
    except ValueError as exc:
        return 400, {"error": str(exc)}
    job_id = f"job-{next(JOB_IDS)}"
    with GUARD:
        if RUNNING["id"] is not None:
            return 409, {"error": "An export is already running."}
        RUNNING["id"] = job_id
        JOBS[job_id] = {"lines": [], "done": False, "code": None}
    threading.Thread(target=_run_export, args=(job_id, payload), daemon=True).start()
    return 202, {"job": job_id}


def api_job(job_id: str, since: int) -> tuple[int, dict]:
    job = JOBS.get(job_id)
    if job is None:
        return 404, {"error": "Unknown job."}
    lines = job["lines"][since:]
    return 200, {"lines": lines, "next": since + len(lines), "done": job["done"], "code": job["code"]}


def api_shutdown() -> tuple[int, dict]:
    threading.Thread(target=_shutdown, daemon=True).start()
    return 200, {"ok": True}


def _shutdown() -> None:
    time.sleep(0.2)
    server = SERVER
    if server is not None:
        server.shutdown()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in {"/", "/index.html"}:
            body = PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path.startswith("/api/jobs/"):
            job_id = parsed.path.split("/")[-1]
            query = urllib.parse.parse_qs(parsed.query)
            try:
                since = int((query.get("since") or ["0"])[0])
            except ValueError:
                since = 0
            self._json(*api_job(job_id, since))
            return
        self._json(404, {"error": "Not found."})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("Content-Length") or "0")
        if length > 1_000_000:
            self._json(413, {"error": "Request is too large."})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._json(400, {"error": "Expected JSON."})
            return
        if not isinstance(payload, dict):
            self._json(400, {"error": "Expected a JSON object."})
            return
        if parsed.path == "/api/playlists":
            self._json(*api_playlists(payload))
        elif parsed.path == "/api/export":
            self._json(*api_export(payload))
        elif parsed.path == "/api/browse":
            self._json(200, {"path": pick_folder()})
        elif parsed.path == "/api/shutdown":
            self._json(*api_shutdown())
        else:
            self._json(404, {"error": "Not found."})

    def _json(self, status: int, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        return


def serve(host: str = HOST, port: int = 8765) -> ThreadingHTTPServer:
    global SERVER
    try:
        server = ThreadingHTTPServer((host, port), Handler)
    except OSError:
        server = ThreadingHTTPServer((host, 0), Handler)
    SERVER = server
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def run(host: str = HOST, port: int = 8765, open_browser: bool = True) -> int:
    server = serve(host, port)
    actual_host, actual_port = server.server_address
    url = f"http://{actual_host}:{actual_port}/"
    print(f"Plex M3U Export is open at {url}")
    print("It is only reachable on this computer. Press Ctrl+C to stop, or use Quit in the window.")
    if open_browser:
        webbrowser.open(url)
    try:
        while True:
            time.sleep(0.3)
    except KeyboardInterrupt:
        print("\nStopped.")
        server.shutdown()
        return 0


if __name__ == "__main__":
    try:
        sys.exit(run())
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(130)
