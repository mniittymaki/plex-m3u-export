#!/usr/bin/env python3
"""Export selected Plex audio playlists to M3U8 files.

Start it with no arguments and it asks for the Plex URL, token, folders,
and which playlists to write. It can also copy or download every track in
the selected playlists. Nothing is stored, and the token is never written
to the playlist files.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_PREFIX = "/music/"
DEFAULT_REPLACE = "../"
DEFAULT_TYPE = "audio"
INVALID_FILENAME = re.compile(r'[\\/:*?"<>|]')
PAGE_SIZE = 200


class PlexError(Exception):
    """The Plex server could not be queried."""


def sanitize_filename(title: str) -> str:
    cleaned = INVALID_FILENAME.sub("_", title).strip().strip(".")
    return cleaned or "playlist"


def track_file(track: dict) -> str | None:
    try:
        return track["Media"][0]["Part"][0]["file"]
    except (KeyError, IndexError, TypeError):
        return None


def rewrite_path(file_path: str, prefix: str, replacement: str) -> str | None:
    """Return the playlist path, or None when the file is outside prefix."""
    if not prefix:
        return file_path
    if file_path.startswith(prefix):
        return replacement + file_path[len(prefix) :]
    return None


def build_m3u(tracks: list[dict], prefix: str, replacement: str) -> tuple[list[str], int]:
    lines = ["#EXTM3U"]
    skipped = 0
    for track in tracks:
        file_path = track_file(track)
        rewritten = rewrite_path(file_path, prefix, replacement) if file_path else None
        if rewritten is None:
            skipped += 1
            continue
        lines.append(rewritten)
    return lines, skipped


def parse_selection(text: str, count: int) -> list[int] | None:
    """Parse 'all', '1,3-5', or 'q'. Returns indexes, or None to cancel."""
    raw = text.strip().lower()
    if raw in {"q", "quit", "exit"}:
        return None
    if raw in {"", "all", "*"}:
        return list(range(count))
    if count < 1:
        raise ValueError("There are no playlists to select.")

    chosen: list[int] = []
    for part in raw.split(","):
        piece = part.strip()
        if not piece:
            continue
        if "-" in piece:
            start_text, end_text = piece.split("-", 1)
            start, end = int(start_text), int(end_text)
            if start > end:
                start, end = end, start
            numbers = range(start, end + 1)
        else:
            numbers = (int(piece),)
        for number in numbers:
            if number < 1 or number > count:
                raise ValueError(f"{number} is outside 1-{count}.")
            index = number - 1
            if index not in chosen:
                chosen.append(index)
    if not chosen:
        raise ValueError("Choose at least one playlist, or 'all'.")
    return chosen


def fetch_container(base_url: str, token: str, path: str, timeout: float = 60) -> dict:
    url = base_url.rstrip("/") + path
    request = urllib.request.Request(
        url,
        headers={
            "X-Plex-Token": token,
            "Accept": "application/json",
            "X-Plex-Client-Identifier": "plex-m3u-export",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise PlexError("Plex rejected the token (HTTP 401).") from exc
        raise PlexError(f"Plex returned HTTP {exc.code} for {path.split('?', 1)[0]}.") from exc
    except urllib.error.URLError as exc:
        raise PlexError(f"Could not reach the Plex server: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise PlexError("Plex did not return JSON. Check the server URL.") from exc
    except TimeoutError as exc:
        raise PlexError("The Plex server timed out.") from exc
    if not isinstance(payload, dict):
        raise PlexError("Plex returned an unexpected response.")
    container = payload.get("MediaContainer")
    if not isinstance(container, dict):
        raise PlexError("Plex returned an unexpected response.")
    return container


def list_playlists(base_url: str, token: str, playlist_type: str) -> list[dict]:
    path = "/playlists"
    if playlist_type and playlist_type.lower() != "all":
        path += "?" + urllib.parse.urlencode({"playlistType": playlist_type})
    metadata = fetch_container(base_url, token, path).get("Metadata") or []
    return [item for item in metadata if isinstance(item, dict)]


def playlist_tracks(
    base_url: str, token: str, rating_key: object, page_size: int = PAGE_SIZE
) -> list[dict]:
    key = urllib.parse.quote(str(rating_key), safe="")
    tracks: list[dict] = []
    start = 0
    first_key = None
    while True:
        query = urllib.parse.urlencode(
            {"X-Plex-Container-Start": start, "X-Plex-Container-Size": page_size}
        )
        container = fetch_container(base_url, token, f"/playlists/{key}/items?{query}")
        batch = [item for item in (container.get("Metadata") or []) if isinstance(item, dict)]
        if not batch:
            break
        marker = batch[0].get("ratingKey")
        if start > 0 and marker == first_key:
            break
        if start == 0:
            first_key = marker
        tracks.extend(batch)
        total = container.get("totalSize")
        try:
            total_count = int(total) if total is not None else None
        except (TypeError, ValueError):
            total_count = None
        start += len(batch)
        if total_count is not None and start >= total_count:
            break
        if len(batch) < page_size:
            break
    return tracks


def unique_names(playlists: list[dict]) -> list[str]:
    used: dict[str, object] = {}
    names: list[str] = []
    for playlist in playlists:
        base = sanitize_filename(str(playlist.get("title") or "playlist"))
        rating_key = playlist.get("ratingKey")
        if base not in used:
            used[base] = rating_key
            names.append(base)
        else:
            names.append(f"{base}-{rating_key}")
    return names


def format_playlist_table(playlists: list[dict]) -> str:
    rows = []
    width = max(5, len(str(len(playlists))))
    for index, playlist in enumerate(playlists, start=1):
        title = str(playlist.get("title") or "(untitled)")
        count = playlist.get("leafCount", "?")
        kind = str(playlist.get("playlistType") or "")
        smart = str(playlist.get("smart")) in {"1", "true", "True"}
        notes = []
        if kind and kind != "audio":
            notes.append(kind)
        if smart:
            notes.append("smart")
        suffix = f" ({', '.join(notes)})" if notes else ""
        rows.append(f"{index:>{width}}  {str(count):>6}  {title}{suffix}")
    header = f"{'#':>{width}}  {'Tracks':>6}  Title"
    return "\n".join([header, *rows])


def write_m3u(path: str, lines: list[str]) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")


def safe_component(name: str) -> str:
    cleaned = INVALID_FILENAME.sub("_", name).strip().strip(".")
    if cleaned in ("", ".", ".."):
        return "_"
    return cleaned


def relative_track_path(file_path: str, prefix: str, part: dict) -> str:
    """Path under the download folder. Never absolute and never empty."""
    relative = ""
    if file_path and prefix and file_path.startswith(prefix):
        relative = file_path[len(prefix) :].lstrip("/\\")
    elif file_path:
        relative = os.path.basename(file_path.replace("\\", "/"))
    if not relative:
        key = str(part.get("key") or "").split("?", 1)[0]
        relative = os.path.basename(key.rstrip("/"))
        if not relative or relative == "file":
            relative = f"track-{part.get('id', 'unknown')}"
    parts = []
    for piece in relative.replace("\\", "/").split("/"):
        if piece in ("", "."):
            continue
        if piece == "..":
            raise ValueError("track path escapes the download folder")
        parts.append(safe_component(piece))
    if not parts:
        raise ValueError("track has no file name")
    return "/".join(parts)


def inside_directory(root: str, path: str) -> bool:
    root_real = os.path.realpath(root)
    path_real = os.path.realpath(path)
    return path_real == root_real or path_real.startswith(root_real + os.sep)


def download_destination(download_dir: str, relative: str) -> str:
    destination = os.path.abspath(os.path.join(download_dir, *relative.split("/")))
    if not inside_directory(download_dir, destination):
        raise ValueError("track path escapes the download folder")
    return destination


def local_source(file_path: str, prefix: str, library_root: str) -> str | None:
    """Map a Plex path onto a local file, or return None."""
    if not library_root or not file_path or not prefix or not file_path.startswith(prefix):
        return None
    relative = file_path[len(prefix) :].replace("\\", "/").lstrip("/")
    if not relative or ".." in relative.split("/"):
        return None
    source = os.path.abspath(os.path.join(library_root, *relative.split("/")))
    try:
        if not inside_directory(library_root, source) or not os.path.isfile(source):
            return None
    except OSError:
        return None
    return source


def part_resource(part: dict) -> str | None:
    key = str(part.get("key") or "")
    parsed = urllib.parse.urlparse(key)
    if parsed.scheme or parsed.netloc:
        return None
    path = parsed.path or ""
    if not path.startswith("/library/") or ".." in path.split("/"):
        path = ""
    if not path and part.get("id"):
        path = f"/library/parts/{part['id']}/file"
    if not path.startswith("/library/") or ".." in path.split("/"):
        return None
    return path


def same_size(path: str, size: object) -> bool:
    try:
        expected = int(size) if size is not None else None
    except (TypeError, ValueError):
        expected = None
    try:
        actual = os.path.getsize(path)
    except OSError:
        return False
    if expected is None:
        return actual > 0
    return actual == expected


def stream_download(base_url: str, token: str, resource: str, destination: str, timeout: float = 300) -> None:
    separator = "&" if "?" in resource else "?"
    url = base_url.rstrip("/") + resource + separator + "download=1"
    request = urllib.request.Request(
        url,
        headers={
            "X-Plex-Token": token,
            "Accept": "*/*",
            "X-Plex-Client-Identifier": "plex-m3u-export",
        },
    )
    temporary = destination + ".part"
    os.makedirs(os.path.dirname(destination) or ".", exist_ok=True)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response, open(temporary, "wb") as handle:
            shutil.copyfileobj(response, handle, length=1024 * 1024)
        os.replace(temporary, destination)
    except urllib.error.HTTPError as exc:
        raise PlexError(f"Plex returned HTTP {exc.code} while downloading") from exc
    except urllib.error.URLError as exc:
        raise PlexError(f"download failed: {exc.reason}") from exc
    except TimeoutError as exc:
        raise PlexError("download timed out") from exc
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def track_parts(track: dict) -> list[dict]:
    parts: list[dict] = []
    for media in track.get("Media") or []:
        if isinstance(media, dict):
            for part in media.get("Part") or []:
                if isinstance(part, dict):
                    parts.append(part)
    return parts


def save_tracks(
    *,
    base_url: str,
    token: str,
    tracks: list[dict],
    playlist_dir: str,
    prefix: str,
    library_root: str,
    dry_run: bool,
) -> dict[str, int]:
    """Copy or download every part. Returns counts for the summary line."""
    stats = {"copied": 0, "downloaded": 0, "exists": 0, "failed": 0}
    saved: list[str] = []
    for track in tracks:
        parts = track_parts(track) or [{}]
        for part in parts:
            file_path = str(part.get("file") or "")
            try:
                relative = relative_track_path(file_path, prefix, part)
                destination = download_destination(playlist_dir, relative)
            except ValueError as exc:
                stats["failed"] += 1
                print(f"  failed: {exc}")
                continue
            source = local_source(file_path, prefix, library_root)
            try:
                if os.path.isfile(destination) and (
                    same_size(destination, os.path.getsize(source) if source else part.get("size"))
                ):
                    stats["exists"] += 1
                    saved.append(relative)
                    print(f"  exists {relative}")
                    continue
                if dry_run:
                    action = "copy" if source else "download"
                    print(f"  would {action} {relative}")
                    stats["copied" if source else "downloaded"] += 1
                    continue
                os.makedirs(os.path.dirname(destination) or ".", exist_ok=True)
                if source:
                    shutil.copy2(source, destination)
                    stats["copied"] += 1
                    print(f"  copied {relative}")
                else:
                    resource = part_resource(part)
                    if not resource:
                        raise PlexError("no downloadable Plex part")
                    stream_download(base_url, token, resource, destination)
                    stats["downloaded"] += 1
                    print(f"  downloaded {relative}")
                saved.append(relative)
            except (OSError, PlexError, ValueError) as exc:
                stats["failed"] += 1
                print(f"  failed {relative}: {exc}")
    if saved and not dry_run:
        playlist_name = os.path.basename(playlist_dir.rstrip("/"))
        write_m3u(os.path.join(playlist_dir, f"{playlist_name}.m3u8"), ["#EXTM3U", *saved])
    return stats


def format_download_stats(stats: dict[str, int]) -> str:
    return (
        f"copied {stats['copied']}, downloaded {stats['downloaded']}, "
        f"already there {stats['exists']}, failed {stats['failed']}"
    )


def export_playlists(
    *,
    base_url: str,
    token: str,
    playlists: list[dict],
    indexes: list[int],
    output_dir: str,
    prefix: str,
    replacement: str,
    extra_dir: str,
    dry_run: bool,
    download_dir: str = "",
    library_root: str = "",
    page_size: int = PAGE_SIZE,
) -> tuple[list[str], dict[str, int]]:
    if extra_dir and not dry_run:
        os.makedirs(extra_dir, exist_ok=True)
    if not dry_run:
        os.makedirs(output_dir, exist_ok=True)

    selected = [playlists[index] for index in indexes]
    names = unique_names(selected)
    written: list[str] = []
    totals = {"copied": 0, "downloaded": 0, "exists": 0, "failed": 0}
    for playlist, name in zip(selected, names):
        tracks = playlist_tracks(base_url, token, playlist.get("ratingKey"), page_size)
        lines, skipped = build_m3u(tracks, prefix, replacement)
        destination = os.path.join(output_dir, f"{name}.m3u8")
        kept = len(lines) - 1
        title = playlist.get("title") or name
        if dry_run:
            print(f"{title}: {kept} tracks, skipped {skipped} (dry run, not written)")
        else:
            write_m3u(destination, lines)
            print(f"{title}: {kept} tracks, skipped {skipped}")
            print(f"  wrote {destination}")
        written.append(destination)
        if download_dir:
            playlist_dir = os.path.join(download_dir, name)
            stats = save_tracks(
                base_url=base_url,
                token=token,
                tracks=tracks,
                playlist_dir=playlist_dir,
                prefix=prefix,
                library_root=library_root,
                dry_run=dry_run,
            )
            for key in totals:
                totals[key] += stats[key]
            print(f"  {format_download_stats(stats)}")
            if not dry_run:
                print(f"  files in {playlist_dir}")
    return written, totals


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Export selected Plex playlists to M3U8 files. "
        "Run with no arguments to be prompted for the server, token, and folders. "
        "Use --gui for the Mac and Windows window."
    )
    parser.add_argument("--url", help="Plex server URL, for example http://192.168.1.10:32400")
    parser.add_argument(
        "--token",
        help="Plex token. Prefer the prompt or the PLEX_TOKEN environment variable.",
    )
    parser.add_argument("--output", help="Folder where the .m3u8 files are written")
    parser.add_argument(
        "--prefix",
        help=f"Plex file-path prefix to rewrite (default {DEFAULT_PREFIX}). "
        "Empty string keeps the original Plex paths.",
    )
    parser.add_argument(
        "--replace",
        help=f"Text that replaces the prefix inside the playlist (default {DEFAULT_REPLACE}).",
    )
    parser.add_argument(
        "--extra-dir",
        help="Optional extra folder to create, such as a Navidrome playlist mount. Not written to.",
    )
    parser.add_argument(
        "--type",
        dest="playlist_type",
        help=f"Playlist type to list (default {DEFAULT_TYPE}). Use 'all' for every type.",
    )
    parser.add_argument(
        "--playlists",
        help="Which playlists to export: all, or numbers such as 1,3-5. Asked when omitted.",
    )
    parser.add_argument("--list", action="store_true", help="List matching playlists and exit")
    parser.add_argument("--dry-run", action="store_true", help="Show the result without writing files")
    parser.add_argument(
        "--gui",
        action="store_true",
        help="Open the graphical window. Works on macOS and Windows, and only on this computer.",
    )
    parser.add_argument(
        "--download",
        help="Also save every track from the selected playlists into this folder",
    )
    parser.add_argument(
        "--library-root",
        help="Local folder that the Plex path prefix maps to. Tracks are copied from here "
        "instead of downloaded over HTTP. Example: the AUDIO directory behind /music/.",
    )
    return parser


def _from_env(env: dict[str, str], name: str) -> str:
    return (env.get(name) or "").strip()


def ask_text(input_fn, label: str, default: str = "", required: bool = True) -> str:
    while True:
        hint = f" [{default}]" if default else ""
        entered = input_fn(f"{label}{hint}: ").strip()
        if entered:
            return entered
        if default or not required:
            return default
        print(f"{label} is required.")


def ask_secret(password_fn, label: str, default: str = "") -> str:
    while True:
        hint = " [press Enter to keep the current value]" if default else ""
        entered = password_fn(f"{label}{hint}: ")
        if entered:
            return entered.strip()
        if default:
            return default
        print(f"{label} is required.")


def ask_optional(input_fn, label: str, default: str = "") -> str:
    hint = f" [{default}]" if default else " [press Enter to skip]"
    entered = input_fn(f"{label}{hint}: ").strip()
    if entered == "-":
        return ""
    if entered:
        return entered
    return default


def ask_yes(input_fn, label: str, default: bool = False) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        entered = input_fn(f"{label} [{hint}]: ").strip().lower()
        if not entered:
            return default
        if entered in {"y", "yes", "k", "kylla", "kyllä"}:
            return True
        if entered in {"n", "no", "e", "ei"}:
            return False
        print("Please answer y or n.")


def resolve_download(args, env: dict[str, str], interactive: bool, input_fn) -> tuple[str, str]:
    """Return (download folder, local library root). Both may be empty."""
    download_dir = args.download or ""
    library_root = args.library_root
    if not download_dir and not interactive:
        download_dir = _from_env(env, "PLEX_M3U_DOWNLOAD")
    if download_dir:
        if library_root is None:
            if interactive and args.download:
                library_root = ask_optional(
                    input_fn,
                    "Local music folder matching the Plex prefix (Enter downloads from Plex)",
                    _from_env(env, "PLEX_LIBRARY_ROOT"),
                )
            else:
                library_root = _from_env(env, "PLEX_LIBRARY_ROOT")
        return download_dir, library_root or ""
    if not interactive:
        return "", ""
    if not ask_yes(input_fn, "Download the tracks in the selected playlists?"):
        return "", ""
    download_dir = ask_text(input_fn, "Download folder", _from_env(env, "PLEX_M3U_DOWNLOAD"))
    if library_root is None:
        library_root = ask_optional(
            input_fn,
            "Local music folder matching the Plex prefix (Enter downloads from Plex)",
            _from_env(env, "PLEX_LIBRARY_ROOT"),
        )
    return download_dir, library_root or ""


def resolve_settings(args, env: dict[str, str], interactive: bool, input_fn, password_fn):
    url = args.url or ("" if interactive else _from_env(env, "PLEX_URL"))
    token = args.token or ("" if interactive else _from_env(env, "PLEX_TOKEN"))
    output = args.output or ("" if interactive else _from_env(env, "PLEX_M3U_OUTPUT"))
    prefix = args.prefix
    replace = args.replace
    extra_dir = args.extra_dir
    playlist_type = args.playlist_type

    if interactive:
        if not args.url:
            url = ask_text(input_fn, "Plex server URL", _from_env(env, "PLEX_URL") or url)
        if not args.token:
            token = ask_secret(password_fn, "Plex token", _from_env(env, "PLEX_TOKEN"))
        if not args.output:
            output = ask_text(input_fn, "Output folder", _from_env(env, "PLEX_M3U_OUTPUT"))
        if args.prefix is None:
            prefix = ask_text(
                input_fn,
                "Plex path prefix (- keeps the original Plex paths)",
                _from_env(env, "PLEX_PATH_PREFIX") or DEFAULT_PREFIX,
                required=False,
            )
            if prefix == "-":
                prefix = ""
        if args.replace is None:
            replace = ask_text(
                input_fn,
                "Replace that prefix with",
                _from_env(env, "PLEX_PATH_REPLACE") or DEFAULT_REPLACE,
                required=False,
            )
        if args.extra_dir is None:
            extra_dir = ask_optional(
                input_fn,
                "Extra folder to create (type - to skip)",
                _from_env(env, "PLEX_EXTRA_DIR"),
            )
        if args.playlist_type is None:
            playlist_type = ask_text(
                input_fn,
                "Playlist type",
                _from_env(env, "PLEX_PLAYLIST_TYPE") or DEFAULT_TYPE,
            )
    else:
        if prefix is None:
            prefix = _from_env(env, "PLEX_PATH_PREFIX") or DEFAULT_PREFIX
        if replace is None:
            replace = _from_env(env, "PLEX_PATH_REPLACE") or DEFAULT_REPLACE
        if extra_dir is None:
            extra_dir = _from_env(env, "PLEX_EXTRA_DIR")
        if playlist_type is None:
            playlist_type = _from_env(env, "PLEX_PLAYLIST_TYPE") or DEFAULT_TYPE

    missing = []
    if not url:
        missing.append("--url or PLEX_URL")
    if not token:
        missing.append("--token or PLEX_TOKEN")
    if not output and not args.list:
        missing.append("--output or PLEX_M3U_OUTPUT")
    if missing:
        joined = ", ".join(missing)
        raise SystemExit(
            f"Missing {joined}. Run the script in a terminal to be prompted, or pass the flags."
        )
    return {
        "url": url.rstrip("/"),
        "token": token,
        "output": output,
        "prefix": prefix,
        "replace": replace,
        "extra_dir": extra_dir or "",
        "playlist_type": playlist_type or DEFAULT_TYPE,
    }


def choose_indexes(playlists: list[dict], requested: str | None, interactive: bool, input_fn) -> list[int] | None:
    print()
    if not playlists:
        print("No playlists matched.")
        return []
    print(format_playlist_table(playlists))
    print()
    if requested is not None:
        return parse_selection(requested, len(playlists))
    if not interactive:
        raise SystemExit("Missing --playlists. Use all, or numbers such as 1,3-5.")
    while True:
        try:
            entered = input_fn("Select playlists to export (for example 1,3-5 or all): ")
            return parse_selection(entered, len(playlists))
        except ValueError as exc:
            print(exc)


def main(argv: list[str] | None = None, input_fn=None, password_fn=None, env=None, stdin_tty=None) -> int:
    args = build_parser().parse_args(argv)
    if args.gui:
        from plex_m3u_gui import run

        return run()
    env = os.environ if env is None else env
    tty = sys.stdin.isatty() if stdin_tty is None else stdin_tty
    # Prompt when a terminal is attached and the user did not supply a
    # complete non-interactive command. A complete command has url, token,
    # output (unless --list), and --playlists or --list.
    complete = bool(args.url and args.token and (args.output or args.list) and (args.playlists or args.list))
    interactive = bool(tty and not complete)
    input_fn = input_fn or input
    password_fn = password_fn or getpass.getpass
    try:
        settings = resolve_settings(args, env, interactive, input_fn, password_fn)
        print(f"Connecting to {settings['url']} ...")
        playlists = list_playlists(settings["url"], settings["token"], settings["playlist_type"])
    except PlexError as exc:
        print(exc, file=sys.stderr)
        return 1
    except EOFError:
        print("\nCancelled.", file=sys.stderr)
        return 130
    except SystemExit as exc:
        message = exc.code if isinstance(exc.code, str) else "Missing required settings."
        print(message, file=sys.stderr)
        return 1

    if args.list:
        if playlists:
            print(format_playlist_table(playlists))
        else:
            print("No playlists matched.")
        return 0

    try:
        indexes = choose_indexes(playlists, args.playlists, interactive, input_fn)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    except EOFError:
        print("\nCancelled.", file=sys.stderr)
        return 130
    except SystemExit as exc:
        message = exc.code if isinstance(exc.code, str) else "Missing required settings."
        print(message, file=sys.stderr)
        return 1
    if indexes is None:
        print("Cancelled.")
        return 130
    if not indexes:
        print("Nothing to export.")
        return 0

    try:
        download_dir, library_root = resolve_download(args, env, interactive, input_fn)
    except EOFError:
        print("\nCancelled.", file=sys.stderr)
        return 130

    try:
        written, stats = export_playlists(
            base_url=settings["url"],
            token=settings["token"],
            playlists=playlists,
            indexes=indexes,
            output_dir=settings["output"],
            prefix=settings["prefix"],
            replacement=settings["replace"],
            extra_dir=settings["extra_dir"],
            dry_run=args.dry_run,
            download_dir=download_dir,
            library_root=library_root,
        )
    except PlexError as exc:
        print(exc, file=sys.stderr)
        return 1

    if settings["extra_dir"] and not args.dry_run:
        print(f"Created extra folder (no playlist files written there): {settings['extra_dir']}")
    print(f"Done. {len(written)} playlist(s).")
    if download_dir and stats["failed"] and not (stats["copied"] or stats["downloaded"] or stats["exists"]):
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        sys.exit(130)
