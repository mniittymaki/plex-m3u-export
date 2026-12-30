#!/usr/bin/env python3
"""Export selected Plex audio playlists to M3U8 files.

Start it with no arguments and it asks for the Plex URL, token, folders,
and which playlists to write. Nothing is stored, and the token is never
written to the playlist files.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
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
    page_size: int = PAGE_SIZE,
) -> list[str]:
    if extra_dir and not dry_run:
        os.makedirs(extra_dir, exist_ok=True)
    if not dry_run:
        os.makedirs(output_dir, exist_ok=True)

    selected = [playlists[index] for index in indexes]
    names = unique_names(selected)
    written: list[str] = []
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
    return written


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Export selected Plex playlists to M3U8 files. "
        "Run with no arguments to be prompted for the server, token, and folders."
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
        written = export_playlists(
            base_url=settings["url"],
            token=settings["token"],
            playlists=playlists,
            indexes=indexes,
            output_dir=settings["output"],
            prefix=settings["prefix"],
            replacement=settings["replace"],
            extra_dir=settings["extra_dir"],
            dry_run=args.dry_run,
        )
    except PlexError as exc:
        print(exc, file=sys.stderr)
        return 1

    if settings["extra_dir"] and not args.dry_run:
        print(f"Created extra folder (no playlist files written there): {settings['extra_dir']}")
    print(f"Done. {len(written)} playlist(s).")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        sys.exit(130)
