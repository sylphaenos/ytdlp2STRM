from flask import stream_with_context, Response
from utils.sanitize import sanitize
from utils.ytdlp_common import format_selector, find_strm_path_for_video_id
import json
import os
import requests
import re
import subprocess
from utils.episode_numbering import (
    format_episode_title,
    extract_episode_number
)
import time
from datetime import datetime
from cachetools import TTLCache
from clases.config import config as c
from clases.worker import worker as w
from clases.folders import folders as f
from clases.nfo import nfo as n
from clases.log import log as l
from clases.jellyfin_notifier.jellyfin_notifier import JellyfinNotifier


## -- TWITCH CLASS
class Twitch:
    def __init__(self, channel):
        self.channel = channel
        self.twitch_channel_url = "https://www.twitch.tv/{}".format(channel)
        self.channel_name = self.get_name()
        self.images = self.get_thumbs()
        self.direct = self.get_direct()
        self.videos = self.get_videos()

    def get_name(self):
        l.log("twitch", f"Getting name for channel: {self.channel}")
        channel_name = run_ytdlp([
            f'{self.twitch_channel_url}/videos',
            '--print', '%(uploader)s',
            '--playlist-items', '1',
            '--restrict-filenames',
            '--ignore-errors',
            '--no-warnings',
            '--compat-options', 'no-youtube-channel-redirect',
        ]).strip().replace('"', '')
        l.log("twitch", f"Got channel name: {channel_name}")

        if 'ERROR' in channel_name or not channel_name:
            channel_name = self.channel
        return channel_name

    def get_direct(self):
        # Get current livestream. Empty string when the channel is offline.
        l.log("twitch", "Getting direct stream (live)")
        output = run_ytdlp([
            '--print', METADATA_FORMAT,
            '--ignore-errors',
            '--no-warnings',
            self.twitch_channel_url
        ])

        # Use the first JSON line. Ignore any other yt-dlp output.
        lines = [x for x in output.splitlines() if x.startswith('{')]
        l.log("twitch", "Direct stream result obtained")
        return [lines[0] if lines else ""]

    def get_pictures(self):
        headers = {
            'Accept': '*/*',
            'Client-Id': client_id,
            'Client-Version': client_version,
            'Connection': 'keep-alive',
            'Content-Type': 'text/plain;charset=UTF-8',
            'Origin': 'https://www.twitch.tv',
            'Referer': 'https://www.twitch.tv/',
            'Sec-Fetch-Dest': 'empty',
            'Sec-Fetch-Mode': 'cors',
            'Sec-Fetch-Site': 'same-site',
        }
        data = [
            {
                "operationName": "ChannelShell",
                "variables": {"login": self.channel},
                "extensions": {
                    "persistedQuery": {
                        "versions": 1,
                        "sha256Hash": sha256_channelShell
                    }
                }
            }
        ]

        try:
            response = requests.post(
                'https://gql.twitch.tv/gql',
                headers=headers,
                json=data,
                timeout=15
            )
            result = response.json()
            # A good answer is a list. An error answer is a dict.
            return result if isinstance(result, list) else []
        except Exception as e:
            l.log("twitch", f"Error getting pictures from Twitch API: {e}")
            return []

    def get_thumbs(self):
        l.log("twitch", f"Getting thumbnails for channel: {self.channel}")
        # No cookies for thumbnails (they are public)
        output = run_ytdlp([
            f'{self.twitch_channel_url}/videos',
            '--list-thumbnails',
            '--restrict-filenames',
            '--ignore-errors',
            '--no-warnings',
            '--no-download',
            '--playlist-items', '1'
        ], use_cookies=False)

        # Output is a table: a header row (ID WIDTH HEIGHT URL), then one row
        # per thumbnail. Lines with '[' or 'has no' are yt-dlp info lines.
        headers = []
        thumbnails = []
        for line in output.split('\n'):
            data = line.split()
            if not data or '[' in line or 'has no' in line:
                continue
            if not headers:
                headers = data
            elif data[0] != 'ID':
                thumbnails.append(dict(zip(headers, data)))
        l.log("twitch", f"Thumbnails processed, found {len(thumbnails)} thumbnails")

        preview = ""
        thumbnail = next((t for t in thumbnails if t.get("ID") == "0" and t.get("URL")), None)
        if thumbnail:
            preview = thumbnail['URL'].replace('320x180', '1920x1080')
        else:
            l.log("twitch", "No poster detected")

        l.log("twitch", "Getting pictures from Twitch API")
        poster = ""
        landscape = ""
        for picture in self.get_pictures():
            try:
                user = picture['data']['userOrError']
                poster = (user.get('profileImageURL') or '').replace('70x70', '300x300')
                landscape = user.get('bannerImageURL') or ''
            except (KeyError, TypeError, AttributeError):
                continue
        l.log("twitch", "Pictures obtained")

        return {
            "poster": poster,
            "landscape": landscape,
            "preview": preview
        }

    def get_videos(self):
        l.log("twitch", "Getting videos for channel")
        result = run_ytdlp([
            '--print', METADATA_FORMAT,
            '--dateafter', f"today-{days_after}days",
            '--playlist-start', '1',
            '--playlist-end', videos_limit,
            '--ignore-errors',
            '--no-warnings',
            f'{self.twitch_channel_url}/videos'
        ]).split('\n')
        l.log("twitch", f"Got {len(result)} video entries")
        return result
## -- END

recent_requests = TTLCache(maxsize=200, ttl=30)

## -- LOAD CONFIG AND CHANNELS FILES
ytdlp2strm_config = c.config(
    './config/config.json'
).get_config()

config = c.config(
    './plugins/twitch/config.json'
).get_config()

channels = c.config(
    config["channels_list_file"]
).get_channels()

media_folder = config["strm_output_folder"]
channels_list = config["channels_list_file"]
source_platform = "twitch"
sha256_channelShell = "580ab410bcd0c1ad194224957ae2241e5d252b2c5173d8e0cce9d32d5bb14efe"
client_id = "kimne78kx3ncx6brgo4mv6wki5h1ko"
client_version = "21e5a00f-b4e2-4fe7-a6a1-13de6e72e9b1"
# One JSON object per line. JSON escapes newlines and quotes, so a
# description with ";" or line breaks cannot shift the fields.
METADATA_FORMAT = '%(.{id,title,description,thumbnail,upload_date,duration})j'

days_after = str(config.get("days_dateafter", "10"))
videos_limit = str(config.get("videos_limit", "10"))
cookies = config.get("cookies", "")
cookie_value = config.get("cookie_value", "")
episode_format = str(config.get("episode_format", "sequential")).lower()
video_quality = str(config.get("video_quality", "best")).strip().lower()


def get_video_format_selector(default_selector='best'):
    return format_selector(video_quality, default_selector)


def set_cookies_to_command(command):
    if cookies and cookie_value and str(cookies).strip() and str(cookie_value).strip():
        command.extend([f'--{cookies}', cookie_value])


def run_ytdlp(args, use_cookies=True):
    """Run yt-dlp (with the cookies from the config) and return the output text."""
    command = ['yt-dlp', *args]
    if use_cookies:
        set_cookies_to_command(command)
    return w.worker(command).output() or ""
## -- END


def video_id_exists_in_content(media_folder, video_id):
    return find_strm_path_for_video_id(media_folder, video_id) is not None


def parse_twitch_metadata_line(line, twitch_channel, source):
    line = str(line).strip()
    if not line.startswith('{'):
        # Empty line (offline channel) or a yt-dlp message
        return None

    try:
        data = json.loads(line)
    except ValueError:
        l.log("twitch", f"Skipping malformed {source} metadata for {twitch_channel}: not valid JSON")
        return None

    video_id = data.get('id')
    if not video_id:
        return None

    try:
        date = datetime.strptime(str(data.get('upload_date')), '%Y%m%d')
    except ValueError:
        l.log("twitch", f"Skipping malformed {source} metadata for {twitch_channel}: invalid upload date '{data.get('upload_date')}'")
        return None

    description = data.get('description') or ""

    try:
        duration_seconds = int(float(data.get('duration') or 0)) or None
    except (ValueError, TypeError):
        duration_seconds = None

    runtime = str(round(duration_seconds / 60)) if duration_seconds else ""

    # Remove the "YYYY-MM-DD HHMM" stamp yt-dlp can add to titles
    video_name = re.sub(r'\d{4}-\d{2}-\d{2} \d{4}', '', data.get('title') or '').strip() or video_id

    return {
        "video_id": video_id,
        "video_name": video_name,
        "description": description,
        "thumbnail": data.get('thumbnail') or "",
        "upload_date": date.strftime('%Y-%m-%d'),
        "year": date.year,
        "duration_seconds": duration_seconds or "",
        "runtime": runtime
    }


def _strm_content(method, twitch_channel, video_id):
    return "http://{}:{}/{}/{}/{}@{}".format(
        ytdlp2strm_config['ytdlp2strm_host'],
        ytdlp2strm_config['ytdlp2strm_port'],
        source_platform,
        method,
        twitch_channel,
        video_id
    )


def _episode_nfo_data(metadata, twitch_channel, item_name, title, sorttitle, episode):
    return {
        "item_name": item_name,
        "title": title,
        "sorttitle": sorttitle,
        "originaltitle": metadata["video_name"],
        "upload_date": metadata["upload_date"],
        "year": metadata["year"],
        "aired": metadata["upload_date"],
        # Time the file was added to the library, not the release date
        "dateadded": datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        "studio": "Twitch",
        "channel": twitch_channel,
        "uniqueid": metadata["video_id"],
        "uniqueid_type": "twitch",
        "duration_seconds": metadata["duration_seconds"],
        "runtime": metadata["runtime"],
        "plot": metadata["description"].replace('\n', ' <br/>\n '),
        "season": str(metadata["year"]),
        "episode": episode,
        "preview": metadata["thumbnail"],
        "video_codec": "h264",
        "audio_codec": "aac"
    }


## -- MANDATORY TO_STRM FUNCTION
def to_strm(method):
    use_mmdd = episode_format == 'mmdd'
    use_yyyymmdd = episode_format == 'yyyymmdd'

    for twitch_channel in channels:
        l.log("twitch", f"Preparing channel {twitch_channel}")
        twitch_channel = twitch_channel.replace('https://www.twitch.tv/', '').strip('/')
        twitch = Twitch(twitch_channel)

        channel_folder = sanitize(twitch_channel)
        channel_path = f"{media_folder}/{channel_folder}"

        # -- MAKES CHANNEL DIR IF NOT EXIST
        f.folders().make_clean_folder(channel_path, False, ytdlp2strm_config)

        ## -- BUILD CHANNEL NFO FILE
        n.nfo(
            "tvshow",
            channel_path,
            {
                "uniqueid": twitch_channel,
                "uniqueid_type": "twitch_channel",
                "title": twitch.channel_name,
                "plot": "",
                "landscape": twitch.images['landscape'],
                "poster": twitch.images['poster'],
                "studio": "Twitch"
            }
        ).make_nfo()
        ## -- END

        new_files = 0

        ## -- GET ON AIR STREAMING
        live_name = sanitize(f"!000-live-{twitch_channel}")
        live_strm_path = f"{channel_path}/{live_name}.strm"
        live_metadata = parse_twitch_metadata_line(twitch.direct[0], twitch_channel, "direct") if twitch.direct[0] else None

        if live_metadata:
            if not os.path.isfile(live_strm_path):
                f.folders().write_file(
                    live_strm_path,
                    _strm_content(method, twitch_channel, live_metadata["video_id"])
                )
                new_files += 1

            ## -- BUILD LIVE NFO FILE
            n.nfo(
                "episode",
                channel_path,
                _episode_nfo_data(
                    live_metadata,
                    twitch_channel,
                    item_name=live_name,
                    title=sanitize(f'!000-live-{live_metadata["video_name"]}'),
                    sorttitle=sanitize(live_metadata["video_name"]),
                    episode="1"
                )
            ).make_nfo()
            ## -- END
        else:
            l.log("twitch", "The channel is not currently live")
            for ext in ('.strm', '.nfo', '.png'):
                try:
                    os.remove(live_strm_path.replace('.strm', ext))
                except Exception:
                    pass
        ## -- END

        ## -- GET VIDEOS TAB
        # Reverse video list so oldest videos get lower episode numbers
        for line in reversed(twitch.videos):
            metadata = parse_twitch_metadata_line(line, twitch_channel, "videos")
            if not metadata:
                continue

            video_id = metadata["video_id"]
            if video_id_exists_in_content(channel_path, video_id):
                l.log("twitch", f'Video {video_id} already exists')
                continue

            # Create season folder based on video year (BEFORE creating NFO)
            season_path = f"{channel_path}/Season {metadata['year']}"
            os.makedirs(season_path, exist_ok=True)

            # Format title with episode number
            formatted_title = format_episode_title(
                metadata["video_name"],
                season_path,
                metadata["upload_date"],
                use_mmdd=use_mmdd,
                use_yyyymmdd=use_yyyymmdd
            )
            item_name = sanitize(formatted_title)

            ## -- BUILD VIDEO NFO FILE
            n.nfo(
                "episode",
                season_path,
                _episode_nfo_data(
                    metadata,
                    twitch_channel,
                    item_name=item_name,
                    title=sanitize(metadata["video_name"]),
                    sorttitle=item_name,
                    episode=extract_episode_number(formatted_title)
                )
            ).make_nfo()
            ## -- END

            file_path = f"{season_path}/{item_name}.strm"
            if not os.path.isfile(file_path):
                f.folders().write_file(file_path, _strm_content(method, twitch_channel, video_id))
                new_files += 1

        # Notify Jellyfin/Emby only when this channel has new videos
        jellyfin_notifier = JellyfinNotifier(config)
        if new_files and jellyfin_notifier.enabled:
            jellyfin_notifier.notify_new_content(channel_path)
        ## -- END

    return True
## -- END


def _resolve_twitch_source(twitch_id):
    """Find a playable source for '<channel>@<video_id>'.

    Tries the VOD, then the VOD id without the 'v' prefix, then the live
    channel. Returns (page_url, stream_url), or (None, None).
    """
    channel, video_id = twitch_id.split("@", 1)
    page_urls = [
        f'https://www.twitch.tv/videos/{video_id}',
        f'https://www.twitch.tv/videos/{video_id.replace("v", "")}',
        f'https://www.twitch.tv/{channel}',
    ]
    for page_url in page_urls:
        output = run_ytdlp([
            '-f', get_video_format_selector('best'),
            '--no-warnings',
            page_url,
            '--get-url'
        ])
        # yt-dlp may print more than one line; use the first URL
        urls = [line.strip() for line in output.splitlines() if line.strip().startswith('http')]
        if urls:
            return page_url, urls[0]
    return None, None


## --  REDIRECT VIDEO DATA
def direct(twitch_id, remote_addr):
    cache_key = f"{remote_addr}_{twitch_id}"
    if cache_key not in recent_requests:
        l.log("twitch", f'[{remote_addr}] Playing {twitch_id}')
        recent_requests[cache_key] = time.time()

    page_url, stream_url = _resolve_twitch_source(twitch_id)
    if not stream_url:
        l.log("twitch", f"No stream URL found for {twitch_id}")
        return "Stream not found.", 404

    return _make_hls_master_response(stream_url)


def _make_hls_master_response(media_playlist_url):
    """Serve a small HLS master playlist that points to the Twitch playlist.

    A redirect does not work with newer FFmpeg (used by Jellyfin): FFmpeg
    only accepts HLS when the URL it was given ends in .m3u8, or the
    response has an HLS mime type. Our /twitch/direct/<id> URL has no .m3u8
    extension, so we answer with the correct mime type ourselves. FFmpeg then
    loads the Twitch playlist directly (also live playlist refreshes).
    """
    body = (
        "#EXTM3U\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=8000000\n"
        f"{media_playlist_url}\n"
    )
    response = Response(body, mimetype='application/vnd.apple.mpegurl')
    response.headers['Content-Disposition'] = 'inline; filename="index.m3u8"'
    # Twitch URLs expire, so clients must not cache this playlist
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Access-Control-Allow-Origin'] = '*'
    return response


def bridge(twitch_id):
    page_url, stream_url = _resolve_twitch_source(twitch_id)
    if not page_url:
        l.log("twitch", f"No stream found for {twitch_id}")
        return "Stream not found.", 404

    command = [
        'yt-dlp',
        '-o', '-',
        '-f', get_video_format_selector('best'),
        '--no-warnings',
        '--restrict-filenames',
        page_url
    ]
    set_cookies_to_command(command)

    def generate():
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            while True:
                data = process.stdout.read(4096)
                if not data:
                    break
                yield data
        finally:
            process.kill()

    return Response(stream_with_context(generate()), mimetype="video/mp4")
