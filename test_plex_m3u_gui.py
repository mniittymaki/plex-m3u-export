#!/usr/bin/env python3
"""Tests for the local Mac/Windows window. No browser is opened."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
import urllib.request

import plex_m3u_gui
from test_plex_m3u_export import TOKEN, PlexServer


class Completed:
    def __init__(self, code, stdout=""):
        self.returncode = code
        self.stdout = stdout


class PickerTests(unittest.TestCase):
    def test_mac_picker_returns_the_chosen_folder(self):
        def runner(command, **kwargs):
            self.assertEqual(command[0], "osascript")
            return Completed(0, "/Users/me/Music/\n")

        self.assertEqual(plex_m3u_gui.pick_folder("darwin", runner), "/Users/me/Music/")

    def test_windows_cancel_is_empty(self):
        def runner(command, **kwargs):
            self.assertEqual(command[0], "powershell")
            return Completed(1, "")

        self.assertEqual(plex_m3u_gui.pick_folder("win32", runner), "")

    def test_missing_linux_picker_is_empty(self):
        def runner(command, **kwargs):
            raise OSError("not installed")

        self.assertEqual(plex_m3u_gui.pick_folder("linux", runner), "")


class WindowTests(unittest.TestCase):
    def test_gui_flag_is_available(self):
        args = plex_m3u_gui.exporter.build_parser().parse_args(["--gui"])
        self.assertTrue(args.gui)

    def test_page_lists_and_exports_without_leaking_the_token(self):
        with PlexServer() as plex, tempfile.TemporaryDirectory() as tmp:
            server = plex_m3u_gui.serve("127.0.0.1", 0)
            try:
                base = f"http://127.0.0.1:{server.server_address[1]}"
                page = urllib.request.urlopen(base + "/", timeout=5).read().decode("utf-8")
                self.assertIn("Plex M3U Export", page)
                self.assertIn("Download the tracks", page)
                self.assertNotIn(TOKEN, page)

                status, body = plex_m3u_gui.api_playlists(
                    {"url": plex.url, "token": TOKEN, "playlist_type": "audio"}
                )
                self.assertEqual(status, 200)
                self.assertEqual([item["title"] for item in body["playlists"]], ["Friday/House", "Road"])

                secret = "SECRET-TOKEN-VALUE"
                status, body = plex_m3u_gui.api_playlists({"url": plex.url, "token": secret})
                self.assertEqual(status, 502)
                self.assertNotIn(secret, body["error"])

                status, body = plex_m3u_gui.api_playlists({"url": "file:///tmp/plex", "token": TOKEN})
                self.assertEqual(status, 400)

                download = os.path.join(tmp, "taken")
                status, started = plex_m3u_gui.api_export(
                    {
                        "url": plex.url,
                        "token": TOKEN,
                        "output": os.path.join(tmp, "playlists"),
                        "download": True,
                        "download_dir": download,
                        "rating_keys": ["12"],
                    }
                )
                self.assertEqual(status, 202)
                code, lines = _wait(started["job"])
                self.assertEqual(code, 0, lines)
                song = os.path.join(download, "Road", "Road", "song.mp3")
                with open(song, "rb") as handle:
                    self.assertEqual(handle.read(), b"AUDIO-ROAD")
                self.assertNotIn(TOKEN, "\n".join(lines))

                browse = json.load(urllib.request.urlopen(
                    urllib.request.Request(base + "/api/browse", data=b"{}", method="POST"),
                    timeout=5,
                ))
                self.assertIn("path", browse)
            finally:
                server.shutdown()
                server.server_close()


def _wait(job_id):
    since = 0
    lines = []
    deadline = time.time() + 5
    while time.time() < deadline:
        _status, body = plex_m3u_gui.api_job(job_id, since)
        lines.extend(body["lines"])
        since = body["next"]
        if body["done"]:
            return body["code"], lines
        time.sleep(0.02)
    raise AssertionError(lines)


if __name__ == "__main__":
    unittest.main()
