#!/usr/bin/env python3
"""Tests for the Plex M3U exporter. No real Plex server is required."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from contextlib import redirect_stderr, redirect_stdout

import plex_m3u_export as exporter

TOKEN = "test-token"
PLAYLISTS = [
    {
        "ratingKey": "11",
        "title": "Friday/House",
        "playlistType": "audio",
        "leafCount": 3,
        "smart": "0",
    },
    {
        "ratingKey": "12",
        "title": "Road",
        "playlistType": "audio",
        "leafCount": 1,
        "smart": "0",
    },
    {
        "ratingKey": "13",
        "title": "Clips",
        "playlistType": "video",
        "leafCount": 1,
        "smart": "1",
    },
]
ITEMS = {
    "11": [
        {"ratingKey": "t1", "Media": [{"Part": [{"file": "/music/Artist/Album/01 Track.flac"}]}]},
        {"ratingKey": "t2", "Media": [{"Part": [{"file": "/music/Artist/Album/02 Track.flac"}]}]},
        {"ratingKey": "t3", "Media": [{"Part": [{"file": "/downloads/nope.mp3"}]}]},
    ],
    "12": [
        {"ratingKey": "t4", "Media": [{"Part": [{"file": "/music/Road/song.mp3"}]}]},
    ],
    "13": [
        {"ratingKey": "t5", "Media": [{"Part": [{"file": "/video/clip.mkv"}]}]},
    ],
}


class PlexHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("X-Plex-Token") != TOKEN:
            self._send(401, {"MediaContainer": {}})
            return
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        parts = [part for part in parsed.path.split("/") if part]
        if parts == ["playlists"]:
            wanted = (query.get("playlistType") or [None])[0]
            rows = PLAYLISTS
            if wanted:
                rows = [row for row in rows if row["playlistType"] == wanted]
            self._send(200, {"MediaContainer": {"size": len(rows), "Metadata": rows}})
            return
        if len(parts) == 3 and parts[0] == "playlists" and parts[2] == "items":
            rows = ITEMS.get(parts[1], [])
            start = int((query.get("X-Plex-Container-Start") or ["0"])[0])
            size = int((query.get("X-Plex-Container-Size") or [str(len(rows) or 1)])[0])
            page = rows[start : start + size]
            self._send(
                200,
                {
                    "MediaContainer": {
                        "totalSize": len(rows),
                        "size": len(page),
                        "Metadata": page,
                    }
                },
            )
            return
        self._send(404, {"MediaContainer": {}})

    def _send(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        return


class PlexServer:
    def __enter__(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), PlexHandler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address
        self.url = f"http://{host}:{port}"
        return self

    def __exit__(self, exc_type, exc, tb):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


class LogicTests(unittest.TestCase):
    def test_path_rewrite_matches_original_script(self):
        self.assertEqual(
            exporter.rewrite_path("/music/Artist/Album/01 Track.flac", "/music/", "../"),
            "../Artist/Album/01 Track.flac",
        )
        self.assertIsNone(exporter.rewrite_path("/downloads/nope.mp3", "/music/", "../"))
        self.assertEqual(exporter.rewrite_path("/anywhere/file.mp3", "", "../"), "/anywhere/file.mp3")

    def test_m3u_skips_paths_outside_the_prefix(self):
        lines, skipped = exporter.build_m3u(ITEMS["11"], "/music/", "../")
        self.assertEqual(
            lines,
            [
                "#EXTM3U",
                "../Artist/Album/01 Track.flac",
                "../Artist/Album/02 Track.flac",
            ],
        )
        self.assertEqual(skipped, 1)

    def test_filename_sanitizing(self):
        self.assertEqual(exporter.sanitize_filename('Friday/House:Live?*"'), "Friday_House_Live___")
        self.assertEqual(exporter.sanitize_filename("   "), "playlist")

    def test_selection_syntax(self):
        self.assertEqual(exporter.parse_selection("1,3-4", 5), [0, 2, 3])
        self.assertEqual(exporter.parse_selection("4-2", 5), [1, 2, 3])
        self.assertEqual(exporter.parse_selection("1,1,2", 5), [0, 1])
        self.assertEqual(exporter.parse_selection("all", 2), [0, 1])
        self.assertEqual(exporter.parse_selection("", 2), [0, 1])
        self.assertIsNone(exporter.parse_selection("q", 2))
        with self.assertRaises(ValueError):
            exporter.parse_selection("0", 2)
        with self.assertRaises(ValueError):
            exporter.parse_selection("nope", 2)

    def test_missing_track_file_is_skipped(self):
        lines, skipped = exporter.build_m3u([{"title": "gone"}], "/music/", "../")
        self.assertEqual(lines, ["#EXTM3U"])
        self.assertEqual(skipped, 1)


class ServerTests(unittest.TestCase):
    def test_exports_only_the_selected_playlists(self):
        with PlexServer() as server, tempfile.TemporaryDirectory() as tmp:
            extra = os.path.join(tmp, "Music", "Playlists")
            output = os.path.join(tmp, "Playlists")
            stdout = StringIO()
            with redirect_stdout(stdout):
                code = exporter.main(
                    [
                        "--url",
                        server.url,
                        "--token",
                        TOKEN,
                        "--output",
                        output,
                        "--prefix",
                        "/music/",
                        "--replace",
                        "../",
                        "--extra-dir",
                        extra,
                        "--playlists",
                        "1",
                    ],
                    env={},
                    stdin_tty=False,
                )
            self.assertEqual(code, 0)
            written = os.listdir(output)
            self.assertEqual(written, ["Friday_House.m3u8"])
            with open(os.path.join(output, "Friday_House.m3u8"), encoding="utf-8") as handle:
                self.assertEqual(
                    handle.read(),
                    "#EXTM3U\n../Artist/Album/01 Track.flac\n../Artist/Album/02 Track.flac\n",
                )
            self.assertTrue(os.path.isdir(extra))
            self.assertEqual(os.listdir(extra), [])
            self.assertIn("2 tracks, skipped 1", stdout.getvalue())
            self.assertNotIn(TOKEN, stdout.getvalue())

    def test_pagination_and_multiple_selection(self):
        with PlexServer() as server, tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "out")
            code = exporter.main(
                [
                    "--url",
                    server.url,
                    "--token",
                    TOKEN,
                    "--output",
                    output,
                    "--playlists",
                    "1-2",
                ],
                env={},
                stdin_tty=False,
            )
            self.assertEqual(code, 0)
            self.assertEqual(sorted(os.listdir(output)), ["Friday_House.m3u8", "Road.m3u8"])
            tracks = exporter.playlist_tracks(server.url, TOKEN, "11", page_size=1)
            self.assertEqual([track["ratingKey"] for track in tracks], ["t1", "t2", "t3"])

    def test_list_and_dry_run_do_not_write_playlists(self):
        with PlexServer() as server, tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "out")
            stdout = StringIO()
            with redirect_stdout(stdout):
                code = exporter.main(
                    ["--url", server.url, "--token", TOKEN, "--list"],
                    env={},
                    stdin_tty=False,
                )
            self.assertEqual(code, 0)
            self.assertIn("Friday/House", stdout.getvalue())
            self.assertNotIn("Clips", stdout.getvalue())
            self.assertFalse(os.path.exists(output))

            stdout = StringIO()
            with redirect_stdout(stdout):
                code = exporter.main(
                    [
                        "--url",
                        server.url,
                        "--token",
                        TOKEN,
                        "--output",
                        output,
                        "--playlists",
                        "all",
                        "--dry-run",
                    ],
                    env={},
                    stdin_tty=False,
                )
            self.assertEqual(code, 0)
            self.assertFalse(os.path.exists(output))
            self.assertIn("dry run", stdout.getvalue())

    def test_bad_token_and_missing_arguments(self):
        with PlexServer() as server:
            stderr = StringIO()
            with redirect_stderr(stderr):
                code = exporter.main(
                    ["--url", server.url, "--token", "SECRET-TOKEN-VALUE", "--list"],
                    env={},
                    stdin_tty=False,
                )
            self.assertEqual(code, 1)
            self.assertIn("401", stderr.getvalue())
            self.assertNotIn("SECRET-TOKEN-VALUE", stderr.getvalue())

        stderr = StringIO()
        with redirect_stderr(stderr):
            code = exporter.main(["--list"], env={}, stdin_tty=False)
        self.assertEqual(code, 1)
        self.assertIn("Missing", stderr.getvalue())

    def test_interactive_prompts_then_exports_the_choice(self):
        with PlexServer() as server, tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "Playlists")
            extra = os.path.join(tmp, "Music", "Playlists")
            queued = iter(
                [
                    server.url,
                    output,
                    "",  # prefix default /music/
                    "",  # replacement default ../
                    extra,
                    "",  # type default audio
                    "2",
                ]
            )

            def fake_input(prompt):
                return next(queued)

            def fake_password(prompt):
                return TOKEN

            stdout = StringIO()
            with redirect_stdout(stdout):
                code = exporter.main(
                    [],
                    input_fn=fake_input,
                    password_fn=fake_password,
                    env={},
                    stdin_tty=True,
                )
            self.assertEqual(code, 0, stdout.getvalue())
            with open(os.path.join(output, "Road.m3u8"), encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "#EXTM3U\n../Road/song.mp3\n")
            self.assertTrue(os.path.isdir(extra))
            self.assertNotIn(TOKEN, stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
