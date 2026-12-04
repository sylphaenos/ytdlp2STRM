# ytdlp2STRM (fork)

Fork of [fe80Grau/ytdlp2STRM](https://github.com/fe80Grau/ytdlp2STRM). Makes `.strm` and `.nfo` files for YouTube and Twitch channels, so you can watch them in Jellyfin or Emby without downloading the videos.

![ytdlp2STRM](https://github.com/fe80Grau/ytdlp2STRM/assets/6680464/cc31ee7c-5e4b-450b-9a3b-526f191d18d8)

## Changes in this fork
* Only YouTube and Twitch (no Crunchyroll, TV3, Telegram or Windows support). No YouTube subtitle download.
* All settings are in `config/`, with a Plugins page in the web UI. `ytdlp2strm_public_url` sets the address written into `.strm` files.
* New `nfo` mode, chapter images, and slower, rate-limit-aware scanning.
* Twitch has the same options as YouTube (bridge mode, quality, cookies, Jellyfin scan).

> Migrating from the original? See [MIGRATION.md](MIGRATION.md).

## Prerequisites
* **Python 3.10 or 3.11**
* **FFmpeg** on `PATH` (`ffmpeg -version` must work)
* **yt-dlp** on `PATH` as a binary (`yt-dlp --version` must work). If `pip` does not put it on `PATH`, use `sudo apt install yt-dlp` or `brew install yt-dlp`.

## Install (Linux)
```console
cd /opt && git clone https://github.com/sylphaenos/ytdlp2STRM.git ytdlp2STRM
cd /opt/ytdlp2STRM && pip install -r requirements.txt
sudo cp config/ytdlp2strm.service /etc/systemd/system/
sudo systemctl enable --now ytdlp2strm.service
```
The web UI is at http://localhost:5000/. The service file expects the app in `/opt/ytdlp2STRM`.

## Docker
The Docker Hub image is the original project, not this fork. Use [docker-compose.yml](docker-compose.yml) instead: it builds the image and mounts this folder as the app, so settings stay in `./config`.

```console
git clone https://github.com/sylphaenos/ytdlp2STRM.git ytdlp2STRM && cd ytdlp2STRM
# edit /path/to/media in docker-compose.yml
docker compose up -d --build
```
The web UI is at http://localhost:5000/. To use another host port, change the left side of `ports` in `docker-compose.yml`, and the port in `ytdlp2strm_public_url`.

## First setup
Edit the files in `config/` (or use the web UI). Each file has an `.example.json` next to it that shows all options.

1. `config/config.json`: set `ytdlp2strm_public_url` to the address Jellyfin uses to reach ytdlp2STRM, e.g. `http://192.168.1.10:5000`. It is written into every `.strm` file. Set `ytdlp2strm_host` to `0.0.0.0` if Jellyfin is on another machine (not needed in Docker). Optional: set `ytdlp2strm_web_username` and `ytdlp2strm_web_password` to protect the web UI.
2. `config/youtube/channel_list.json` and `config/twitch/channel_list.json`: add your channels. YouTube also accepts `list-<playlist id>`, `keyword-<words>` and the `extractaudio-` prefix for audio only.
3. `config/youtube/config.json` and `config/twitch/config.json`: set `strm_output_folder`. Set `cookies` and `cookie_value` if you need age-restricted or subscriber-only videos.
4. `config/crons.json`: when each scan runs.

To run a scan by hand:
```console
python3 cli.py --media youtube --params direct
```

## Modes
* `direct`: redirect to the stream. Fast, no disk use.
* `bridge`: remux through this server. No disk use.
* `download`: YouTube only. Download first, then serve. Uses temp disk space.
* `iframe`: YouTube only. The `.strm` has the normal YouTube URL.
* `nfo`: no new `.strm` files. Only refresh the `.nfo` files and images of existing ones.

## Jellyfin / Emby
1. Add each `strm_output_folder` (e.g. `/media/Youtube`, `/media/Twitch`) as a library of type **Shows**.
2. Jellyfin must be able to reach ytdlp2STRM at `ytdlp2strm_public_url`.
3. Optional: set `jellyfin_integration`, `jellyfin_base_url`, `jellyfin_api_key` and `jellyfin_library_name` in the plugin config to scan the library after new files.

## Troubleshooting
* **`FileNotFoundError` or `command not found: yt-dlp`**: yt-dlp is not on `PATH`. Install it as a binary (see Prerequisites) and restart the service. Check `ytdlp2strm.log`.

## Credits
[![GitHub - ytdlp2STRM](https://img.shields.io/badge/GitHub-ytdlp2STRM-181717?logo=GitHub)](https://github.com/fe80Grau/ytdlp2STRM)
[![GitHub - ShieldsIO](https://img.shields.io/badge/GitHub-ShieldsIO-42b983?logo=GitHub)](https://github.com/badges/shields)
[![GitHub - Flask](https://img.shields.io/badge/GitHub-Flask-0000ff?logo=GitHub)](https://github.com/pallets/flask)
[![GitHub - yt-dlp](https://img.shields.io/badge/GitHub-ytdlp-ff0000?logo=GitHub)](https://github.com/yt-dlp/yt-dlp)
[![GitHub - andreztz](https://img.shields.io/badge/GitHub-andreztz-ffc230?logo=GitHub)](https://gist.github.com/andreztz/9e472fa6daa17d2f954958fc33e5a296)
