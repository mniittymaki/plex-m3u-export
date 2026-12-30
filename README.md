# Plex M3U Export

Export selected Plex audio playlists to `.m3u8` files. Paths that Plex reports
under a library prefix (usually `/music/`) are rewritten for another player,
such as Navidrome or Owntone.

The script only writes playlists. It does not copy audio files.

Python 3.9+ is enough. There are no third-party packages.

## Start it

```bash
python3 plex_m3u_export.py
```

It asks for:

| Prompt | Example |
| --- | --- |
| Plex server URL | `http://192.168.1.10:32400` |
| Plex token | hidden while you type |
| Output folder | `/srv/music/Playlists` |
| Plex path prefix | `/music/` |
| Replace that prefix with | `../` |
| Extra folder to create | `/srv/music/Music/Playlists` (Enter to skip) |
| Playlist type | `audio` |
| Which playlists | `1,3-5` or `all` |

Press Enter to accept the value in brackets. The token is not saved.

A file such as `/music/Artist/Album/01 Track.flac` is written as
`../Artist/Album/01 Track.flac`. Tracks outside the prefix are skipped and
counted. The extra folder is only created (for a Navidrome mount or symlink).
Playlist files go in the output folder.

```text
#   Tracks  Title
1       42  Friday House
2       18  Road

Select playlists to export (for example 1,3-5 or all): 1
Friday House: 40 tracks, skipped 2
  wrote /srv/music/Playlists/Friday House.m3u8
```

If the output folder is not writable, run the same command with `sudo`.

## Playlist selection

- `all` or Enter exports every playlist in the list
- `1,3,5` exports those numbers
- `2-6` exports an inclusive range
- `1,4-6` mixes both
- `q` cancels

## Without prompts

```bash
export PLEX_TOKEN="your-token"
python3 plex_m3u_export.py \
  --url http://192.168.1.10:32400 \
  --output /srv/music/Playlists \
  --prefix /music/ \
  --replace ../ \
  --extra-dir /srv/music/Music/Playlists \
  --playlists all
```

`--token` also works. Other environment variables, used when the matching flag
is omitted: `PLEX_URL`, `PLEX_M3U_OUTPUT`, `PLEX_PATH_PREFIX`,
`PLEX_PATH_REPLACE`, `PLEX_EXTRA_DIR`, `PLEX_PLAYLIST_TYPE`.

```bash
python3 plex_m3u_export.py --url http://192.168.1.10:32400 --list
python3 plex_m3u_export.py --url http://192.168.1.10:32400 --output ./playlists --playlists 1 --dry-run
```

Use `--type all` to include video and photo playlists. An empty `--prefix ""`
keeps the original Plex paths.

## Plex token

In Plex Web: Settings → Account → Authorized Devices, or see
[Finding an authentication token](https://support.plex.tv/articles/204059436-finding-an-authentication-token-x-plex-token/).

Do not put the token in the script, a shell history you share, or this git
repository. If a token has been pasted into a chat or committed, revoke it in
Plex and create a new one.

## Download the tracks

After you choose the playlists, the script can save every audio file, including
tracks that were skipped in the library playlist because they sit outside the
path prefix.

Say yes to the download question, or pass `--download`:

```bash
python3 plex_m3u_export.py \
  --url http://192.168.1.10:32400 \
  --output /srv/music/Playlists \
  --download /media/usb/House \
  --library-root /srv/music \
  --playlists 1,3
```

`--library-root` is the real folder that the Plex prefix maps to. Tracks are
copied from there. Leave it empty on a Mac or Windows PC and the files are
downloaded from the Plex server instead. Each playlist gets its own folder and
an `.m3u8` that points at the saved files. A file that is already there, with
the same size, is left alone.

## Graphical window

On macOS and Windows, open the local window:

```bash
python3 plex_m3u_gui.py
```

The same thing is `python3 plex_m3u_export.py --gui`. On Windows,
`pythonw plex_m3u_gui.pyw` opens it without a terminal.

The window runs only on that computer and opens in the browser. It does not
need Tk, which is often missing from Homebrew Python on a Mac. Use Browse for
folders, load the playlists, uncheck any you do not want, and turn on
**Download the tracks** when you want the audio too. Quit closes the program.
Leave the terminal open while you use it, unless you started it with `pythonw`.

The token is not stored unless you tick **Remember token on this computer**.
That saves it in the browser on this machine only.

## Tests

```bash
python3 -m unittest discover
```

The tests use a local fake Plex server.
