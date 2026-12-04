import os
import json
import time
import random
import subprocess
import threading
import requests
import re
from datetime import datetime, timedelta
from cachetools import TTLCache
from urllib.parse import quote
from utils.episode_numbering import (
    format_episode_title,
    extract_episode_number
)
from utils.sanitize import sanitize
from utils import polite
from utils.scan_cache import ScanCache, OLD_SKIP_DAYS, FAILED_SKIP_HOURS
from utils.ytdlp_common import quality_height, format_selector, find_strm_path_for_video_id, read_strm_texts
from utils.hls_manifest import make_master_playlist_absolute, make_media_playlist_absolute, filter_manifest
from flask import stream_with_context, Response, send_file, redirect, request
from clases.config import config as c
from clases.worker import worker as w
from clases.folders import folders as f
from clases.nfo import nfo as n
from clases.log import log as l
from clases.jellyfin_notifier.jellyfin_notifier import JellyfinNotifier

recent_requests = TTLCache(maxsize=200, ttl=30)
direct_stream_cache = TTLCache(maxsize=500, ttl=1800)
DIRECT_CACHE_VERSION = "v4"

## -- LOAD CONFIG AND CHANNELS FILES
ytdlp2strm_config = c.config(
    './config/config.json'
).get_config()

config = c.config(
    './plugins/youtube/config.json'
).get_config()

channels = c.config(
    config["channels_list_file"]
).get_channels()


def _config_bool(key, default):
    """Read "True"/"False" (string or bool) values from the plugin config."""
    if key not in config:
        return default
    return str(config[key]).strip().lower() in ("true", "1", "yes", "on")


def _config_int(key, default):
    try:
        return int(config[key])
    except Exception:
        return default


media_folder = config["strm_output_folder"]
days_dateafter = str(config.get("days_dateafter", "10"))
videos_limit = str(_config_int("videos_limit", 10))
cookies = config.get("cookies", "cookies-from-browser")
cookie_value = config.get("cookie_value", "chrome")
lang = config.get("lang", "en")
episode_format = str(config.get("episode_format", "sequential")).lower()
video_quality = str(config.get("video_quality", "best")).strip().lower()
sponsorblock = _config_bool("sponsorblock", False)
sponsorblock_cats = config.get("sponsorblock_cats", "sponsor")
direct_stream_cache_hours = min(_config_int("direct_stream_cache_hours", 4), 5)
direct_serve_media_playlist = _config_bool("direct_serve_media_playlist", False)
proxy = config.get("proxy", False)
proxy_url = config.get("proxy_url", "")
# Stop reading a channel's video list at the first video that already has an STRM
stop_on_existing = _config_bool("stop_on_existing", False)
# Random wait (in seconds) between channels. 0 and 0 = no wait.
channel_delay_min = max(0, _config_int("channel_delay_min", 0))
channel_delay_max = max(channel_delay_min, _config_int("channel_delay_max", 0))
# Seconds yt-dlp waits between its requests when listing IDs. Also the base of the pause
# between groups of videos being loaded (0 = no wait).
try:
    request_sleep_seconds = max(0.0, float(config.get("request_sleep_seconds", 0.75)))
except (TypeError, ValueError):
    request_sleep_seconds = 0.75
# Days to keep the channel name, images and description before asking YouTube again
channel_info_refresh_days = max(1, _config_int("channel_info_refresh_days", 7))
# Videos are loaded in small groups. Loading stops at the first video older than days_dateafter.
DETAIL_BATCH_SIZE = 5
scan_cache = ScanCache(os.path.join(media_folder, ".scan_cache.json"))

source_platform = "youtube"
host = ytdlp2strm_config['ytdlp2strm_host']
port = ytdlp2strm_config['ytdlp2strm_port']

if os.environ.get('AM_I_IN_A_DOCKER_CONTAINER', False):
    port = os.environ.get('DOCKER_PORT', False)
## -- END


## -- YT-DLP COMMAND HELPERS
def get_video_quality_height():
    return quality_height(video_quality)


def get_video_format_selector(default_selector='best'):
    return format_selector(video_quality, default_selector)


def get_single_file_format_selector():
    """Format for --get-url: one file with video+audio, so yt-dlp prints
    one URL only (a 'video+audio' selector prints two URLs)."""
    max_height = get_video_quality_height()
    if not max_height:
        return 'best'
    return f'best[height<={max_height}]/best'


def _quality_cache_tag():
    """Tag used in cache keys/filenames so changing video_quality in config
    invalidates the previous direct-stream caches. Issue #119: without this,
    a cached low-quality variant URL keeps being served until the TTL expires.
    """
    height = get_video_quality_height()
    return f"h{height}" if height else "best"


def _stream_cache_key(youtube_id):
    return f"{youtube_id}:{lang}:{_quality_cache_tag()}"


def _watch_url(youtube_id):
    return f'https://www.youtube.com/watch?v={youtube_id}'


def set_cookies_to_command(command):
    if cookies and cookie_value and str(cookie_value).strip():
        command.extend([f'--{cookies}', cookie_value])


def set_proxy_to_command(command):
    if proxy and proxy_url:
        command.extend(['--proxy', proxy_url])


def requests_proxies():
    """Same proxy as yt-dlp, for the requests library."""
    if proxy and proxy_url:
        return {'http': proxy_url, 'https': proxy_url}
    return None


def set_language_to_command(command):
    """Set YouTube language options from the config.

    - Adds --extractor-args youtube:lang=<lang> (metadata/UI language).
    - Adds -S "lang:<lang>" to prefer the audio track in the configured
      language when the video has several (dubs). Issue #105.
    """
    extractor_args = []

    if lang and lang.strip():
        extractor_args.append(f'youtube:lang={lang}')
        if '-S' not in command and '--format-sort' not in command:
            command.extend(['-S', f'lang:{lang}'])

    # skip=authcheck avoids errors with playlists that ask for authentication
    extractor_args.append('youtubetab:skip=authcheck')
    command.extend(['--extractor-args', ';'.join(extractor_args)])


def add_common_args(command, language=True):
    """Add cookies, language (optional) and proxy to a yt-dlp command."""
    set_cookies_to_command(command)
    if language:
        set_language_to_command(command)
    set_proxy_to_command(command)
    return command



def run_ytdlp(args, language=True, op=None):
    """Run yt-dlp with cookies, proxy and (optional) language options.
    Returns the output text.

    op names the operation for cooldowns (for example "extract:<video id>").
    While it, or the global cooldown, is active yt-dlp is not run and "" is returned.
    When the output says YouTube asked us to slow down, a cooldown starts.
    """
    if _cooling_down(op):
        l.log("youtube", f"[polite] {op or 'youtube'} is cooling down, yt-dlp not run")
        return ""

    command = add_common_args(['yt-dlp', *args], language=language)
    output = w.worker(command).output() or ""

    if polite.looks_rate_limited(output):
        delay = polite.record_failure(op or polite.GLOBAL, base=30.0, cap=1800.0)
        polite.record_failure(polite.GLOBAL, base=60.0, cap=1800.0)
        l.log("youtube", f"[polite] YouTube asked us to slow down ({op or 'youtube'}). Cooling down {delay:.0f}s")
    else:
        polite.record_success(op or polite.GLOBAL)
    return output


def _cooling_down(op=None):
    return polite.remaining(polite.GLOBAL) > 0 or bool(op and polite.remaining(op) > 0)


def _cooldown_response(op):
    """503 with Retry-After while `op` (or all of YouTube) is cooling down, else None."""
    wait = max(polite.remaining(op), polite.remaining(polite.GLOBAL))
    if wait <= 0:
        return None
    return ("YouTube is rate limiting us. Try again later.", 503,
            {"Retry-After": str(int(wait) + 1)})


def _extraction_failed(op, message):
    """Log a failed extraction. Start a cooldown so repeated requests do not retry at once.
    Answer 503 if YouTube asked us to slow down, otherwise 404."""
    l.log("youtube", message)
    if _cooling_down(op):
        return _cooldown_response(op)
    polite.record_failure(op, base=30.0, cap=600.0)
    return "Stream not found.", 404


def is_audio_id(youtube_id):
    return '-audio' in youtube_id


def base_video_id(youtube_id):
    return youtube_id.split('-audio')[0]


def first_url(output):
    """First URL in the output of yt-dlp --get-url, or None."""
    output = output or ""
    return next(
        (line.strip() for line in output.splitlines()
         if line.strip().startswith('http')),
        None
    )
## -- END


## -- YOUTUBE CLASS
class Youtube:
    def __init__(self, channel=None):
        self.channel = channel
        self.channel_url = None
        self.channel_name = None
        self.channel_description = None
        self.channel_poster = None
        self.channel_landscape = None
        self.listed_ids = []  # every ID in the channel list, newest first (new or not)

    @staticmethod
    def _normalize_yt_url(url):
        """Force youtube.com / m.youtube.com URLs to www.youtube.com.

        Issue #101: yt-dlp returns 'HTTP Error 400: Bad Request' on the tab
        extractor for some channels when the URL lacks 'www.' (e.g.
        'https://youtube.com/@mkbhd'). Mobile and bare hosts are coerced to
        the canonical www host so the API call succeeds.
        """
        if not url:
            return url
        return re.sub(
            r'://(?:m\.|www\.)?youtube\.com',
            '://www.youtube.com',
            url,
            count=1,
        )

    @staticmethod
    def _make_channel_url(value):
        if value.startswith('http'):
            return value
        if 'youtube.com' in value:
            return f'https://{value}'
        return f'https://www.youtube.com/{value}'

    @staticmethod
    def _make_playlist_url(value):
        if value.startswith('http') or 'youtube.com' in value:
            return Youtube._make_channel_url(value)
        return f'https://www.youtube.com/playlist?list={value}'

    def _is_playlist(self):
        return 'list=' in self.channel_url or '/playlist' in self.channel_url

    def _playlist_id(self):
        return self.channel_url.split('list=')[1].split('&')[0]

    def load_channel_info(self):
        """Fill name, description and images from self.channel_url."""
        self.channel_url = self._normalize_yt_url(self.channel_url)

        # Name, description and images rarely change: reuse them for a few days
        cached = scan_cache.get_info(self.channel_url, channel_info_refresh_days)
        if cached and cached.get("name"):
            self.channel_name = cached["name"]
            self.channel_description = cached.get("description", "")
            self.channel_poster = cached.get("poster")
            self.channel_landscape = cached.get("landscape")
            return

        self.channel_name = self.get_channel_name()
        if self._is_playlist():
            self.channel_description = f'Playlist {self.channel_name}'
        else:
            self.channel_description = self.get_channel_description()
        thumbs = self.get_channel_images()
        self.channel_poster = thumbs['poster']
        self.channel_landscape = thumbs['landscape']

        # Save only a real answer. Images mean YouTube answered (not a cooldown).
        if (self.channel_poster or self.channel_landscape) and not _cooling_down():
            scan_cache.set_info(
                self.channel_url,
                name=self.channel_name,
                description=self.channel_description,
                poster=self.channel_poster,
                landscape=self.channel_landscape,
            )

    def get_results(self):
        # Channel list entry formats:
        #   [extractaudio-]keyword-<words>
        #   [extractaudio-]list-<playlist id or URL>
        #   [extractaudio-]<channel URL, @handle or playlist URL>
        entry = self.channel
        audio = entry.startswith('extractaudio-')
        if audio:
            entry = entry[len('extractaudio-'):]

        if entry.startswith('keyword-'):
            return self.get_keyword_audios() if audio else self.get_keyword_videos()

        if entry.startswith('list-'):
            self.channel_url = self._make_playlist_url(entry[len('list-'):])
        else:
            self.channel_url = self._make_channel_url(entry)

        self.load_channel_info()

        if self._is_playlist():
            return self.get_list_audios() if audio else self.get_list_videos()
        return self.get_channel_audios() if audio else self.get_channel_videos()

    def _channel_tab_url(self):
        url = self.channel_url.rstrip('/')
        if any(tab in url for tab in ('/videos', '/streams', '/shorts')):
            return url
        return f'{url}/videos'

    def _keyword(self):
        return self.channel.split('keyword-', 1)[1]

    def _video_dict(self, data, audio, playlist):
        video_id = data.get('id')
        return {
            'id': f'{video_id}-audio' if audio else video_id,
            'title': data.get('title') or video_id,
            'upload_date': data.get('upload_date'),
            'thumbnail': data.get('thumbnail'),
            'description': data.get('description') or '',
            'channel_id': self._playlist_id() if playlist else data.get('channel_id'),
            'uploader_id': sanitize(self.channel_name) if playlist else data.get('uploader_id'),
            'duration': data.get('duration'),
        }

    @staticmethod
    def _parse_json_lines(output):
        for line in (output or "").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
            except ValueError:
                l.log("youtube", f"Skipping invalid yt-dlp output: {line[:200]}")
                continue
            if isinstance(data, dict) and data.get('id'):
                yield data

    def _fetch_videos(self, url, audio=False, use_dateafter=False, playlist=False):
        """Return the new videos (newest first) with their full metadata.

        Fast way, when the library folder of this channel is known: list only the
        IDs (cheap), skip the ones already in the library, and load full metadata
        for the new ones only. Otherwise (first run, keyword search) load everything.
        """
        key = self.channel_url
        folder = scan_cache.get_folder(key) if key else None
        if not folder:
            videos = self._fetch_videos_full(url, audio, use_dateafter, playlist)
            self.listed_ids = [video['id'] for video in videos]
            return videos

        ids = self._list_ids(url)
        suffix = '-audio' if audio else ''
        self.listed_ids = [f'{video_id}{suffix}' for video_id in ids]

        known_texts = read_strm_texts(f"{media_folder}/{folder}")
        skipped = scan_cache.skipped(key)
        wanted = []
        for video_id in ids:
            if any(f'{video_id}{suffix}' in text for text in known_texts):
                if stop_on_existing:
                    l.log("youtube", f'Video {video_id} already exists, stop looking for older videos')
                    break
                continue
            if video_id not in skipped:
                wanted.append(video_id)

        l.log("youtube", f'Listed {len(ids)} videos, {len(wanted)} to load')
        return self._load_new_videos(wanted, audio, use_dateafter, playlist, key)

    def _list_ids(self, url):
        """Video IDs of a channel, playlist or search. One cheap list request."""
        args = [
            '--compat-options', 'no-youtube-channel-redirect',
            '--compat-options', 'no-youtube-unavailable-videos',
            '--flat-playlist',
            '--playlist-start', '1',
            '--playlist-end', videos_limit,
            '--no-warnings',
            *_sleep_requests_args(),
            '--print', 'id',
            url
        ]
        ids = []
        for line in run_ytdlp(args, op=f'list:{url}').splitlines():
            line = line.strip()
            # A video ID has 11 characters. This drops playlist IDs and messages.
            if re.fullmatch(r'[\w-]{11}', line) and line not in ids:
                ids.append(line)
        return ids

    def _load_new_videos(self, ids, audio, use_dateafter, playlist, key):
        """Load full metadata of `ids` in small groups.

        IDs are newest first. At the first video older than days_dateafter the
        rest is older too, so loading stops and these IDs are remembered.
        """
        cutoff = None
        if use_dateafter:
            days = _config_int("days_dateafter", 10)
            cutoff = (datetime.now() - timedelta(days=days)).strftime('%Y%m%d')

        videos, failed, first_old = [], [], None
        for start in range(0, len(ids), DETAIL_BATCH_SIZE):
            batch = ids[start:start + DETAIL_BATCH_SIZE]
            if start:
                _pause_between_batches()
            l.log("youtube", f'Loading videos {start + 1}-{start + len(batch)} of {len(ids)}...')
            args = [
                '--compat-options', 'no-youtube-channel-redirect',
                '--compat-options', 'no-youtube-unavailable-videos',
                '--no-warnings',
                '--dump-json',
                *[_watch_url(video_id) for video_id in batch]
            ]
            output = run_ytdlp(args, op=f'list:{key}')
            if _cooling_down(f'list:{key}'):
                break  # YouTube asked us to slow down: stop, remember nothing

            got = set()
            for data in self._parse_json_lines(output):
                got.add(data['id'])
                upload_date = str(data.get('upload_date') or '')
                if cutoff and upload_date and upload_date < cutoff:
                    first_old = first_old or data['id']
                    continue
                videos.append(self._video_dict(data, audio, playlist))
            failed += [video_id for video_id in batch if video_id not in got]
            if first_old:
                break

        if first_old:
            added = {video['id'] for video in videos}
            suffix = '-audio' if audio else ''
            too_old = [i for i in ids[ids.index(first_old):] if f'{i}{suffix}' not in added]
            scan_cache.skip(key, too_old, OLD_SKIP_DAYS * 86400)
        scan_cache.skip(key, failed, FAILED_SKIP_HOURS * 3600)
        return videos

    def _fetch_videos_full(self, url, audio=False, use_dateafter=False, playlist=False):
        args = [
            '--compat-options', 'no-youtube-channel-redirect',
            '--compat-options', 'no-youtube-unavailable-videos',
        ]
        if use_dateafter:
            args += ['--dateafter', f'today-{days_dateafter}days']
        args += [
            '--playlist-start', '1',
            '--playlist-end', videos_limit,
            '--no-warnings',
            '--dump-json',
            url
        ]

        output = run_ytdlp(args, op=f'list:{url}')
        return [self._video_dict(data, audio, playlist) for data in self._parse_json_lines(output)]

    def get_channel_videos(self):
        return self._fetch_videos(self._channel_tab_url(), use_dateafter=True)

    def get_channel_audios(self):
        return self._fetch_videos(self._channel_tab_url(), audio=True, use_dateafter=True)

    def get_list_videos(self):
        return self._fetch_videos(self.channel_url, playlist=True)

    def get_list_audios(self):
        return self._fetch_videos(self.channel_url, audio=True, playlist=True)

    def get_keyword_videos(self):
        return self._fetch_videos(f'ytsearch{videos_limit}:["{self._keyword()}"]')

    def get_keyword_audios(self):
        return self._fetch_videos(f'ytsearch{videos_limit}:["{self._keyword()}"]', audio=True)

    def get_channel_name(self):
        # Playlist: playlist title. Channel: uploader (friendly name) first,
        # then the channel field, then the last part of the URL.
        if self._is_playlist():
            fields = ['%(playlist_title)s']
        else:
            fields = ['%(uploader)s', '%(channel)s']

        channel_name = ''
        for field in fields:
            args = [
                '--compat-options', 'no-youtube-unavailable-videos',
                '--compat-options', 'no-youtube-channel-redirect',
                '--print', field,
                '--playlist-items', '1',
                '--restrict-filenames',
                '--ignore-errors',
                '--no-warnings',
                self.channel_url
            ]
            lines = run_ytdlp(args, op=f'channel-info:{self.channel_url}').strip().splitlines()
            channel_name = lines[0].strip().replace('"', '') if lines else ''
            if channel_name and channel_name != 'NA' and channel_name.lower() != 'channel':
                break
            channel_name = ''

        if not channel_name:
            channel_name = self.channel_url.rstrip('/').split('/')[-1]

        self.channel_name = sanitize(channel_name)
        return self.channel_name

    def get_channel_description(self):
        # Run yt-dlp without a shell. The channel name comes from YouTube, so
        # it must never be read by a shell (it can contain $(...) or `...`).
        description_file = os.path.join(
            media_folder,
            "{}.description".format(sanitize(self.channel_name))
        )
        command = [
            'yt-dlp',
            '--write-description',
            '--playlist-items', '0',
            '--output', description_file,
            self.channel_url,
        ]
        add_common_args(command)
        subprocess.run(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )

        self.channel_description = ""
        try:
            with open(description_file, 'r', encoding='utf-8', errors='replace') as d_file:
                self.channel_description = d_file.read()
        except Exception:
            pass
        try:
            os.remove(description_file)
        except Exception:
            pass

        return self.channel_description

    def get_channel_images(self):
        args = [
            '--list-thumbnails',
            '--restrict-filenames',
            '--ignore-errors',
            '--no-warnings',
            '--playlist-items', '0',
            self.channel_url
        ]
        landscape = None
        poster = None

        try:
            for line in run_ytdlp(args, op=f'channel-info:{self.channel_url}').splitlines():
                parts = line.split()
                # Columns: ID WIDTH HEIGHT URL -> URL is the last part
                if len(parts) < 4:
                    continue
                if 'avatar_uncropped' in line:
                    poster = parts[-1]
                if 'banner_uncropped' in line:
                    landscape = parts[-1]
        except Exception as e:
            l.log("youtube", f"Error getting channel images: {e}")

        return {
            "landscape": landscape,
            "poster": poster
        }

## -- END

## -- DIRECT STREAM (HLS MANIFEST) HELPERS
def _make_direct_response(m3u8_content):
    response = Response(m3u8_content, content_type='application/vnd.apple.mpegurl; charset=utf-8')
    response.headers['Content-Disposition'] = 'inline; filename="index.m3u8"'
    max_age_seconds = max(1, direct_stream_cache_hours) * 3600
    response.headers['Cache-Control'] = f'public, max-age={max_age_seconds}'
    response.headers['Accept-Ranges'] = 'bytes'
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Methods'] = 'GET, OPTIONS'
    response.headers['Access-Control-Allow-Headers'] = 'Range'
    return response


def _resolve_direct_m3u8(youtube_id):
    op = f'extract:{youtube_id}'
    extractor_args = ['youtube:player-client=default,web_safari']
    if lang and lang.strip():
        extractor_args.append(f'youtube:lang={lang}')
    extractor_args.append('youtubetab:skip=authcheck')
    args = [
        '-j',
        '--no-playlist',
        '--no-warnings',
        '--extractor-args', ';'.join(extractor_args),
        _watch_url(youtube_id)
    ]

    m3u8_url = None
    try:
        full_info_json = json.loads(run_ytdlp(args, language=False, op=op))
        for fmt in full_info_json["formats"]:
            if "manifest_url" in fmt:
                m3u8_url = fmt["manifest_url"]
                break
    except Exception:
        pass

    if not m3u8_url:
        return None

    response = polite.polite_get(m3u8_url, op, proxies=requests_proxies())
    if response is None or response.status_code != 200:
        return None

    if "#EXT-X-STREAM-INF" not in response.text:
        return None

    response.encoding = 'utf-8'
    filtered_content = filter_and_modify_bandwidth(
        response.text,
        youtube_id
    )

    filtered_content = make_master_playlist_absolute(
        filtered_content,
        m3u8_url
    )
    #l.log("youtube", "========== FILTERED HLS MANIFEST ==========")
    #l.log("youtube", filtered_content)
    #l.log("youtube", "========== END HLS MANIFEST ==========")
    if not direct_serve_media_playlist:
        return filtered_content

    variant_url = next(
        (line.strip() for line in filtered_content.splitlines()
         if line.strip() and not line.strip().startswith("#")),
        None
    )
    if variant_url:
        try:
            variant_response = polite.polite_get(variant_url, op, proxies=requests_proxies())
            if variant_response is not None and variant_response.status_code == 200:
                variant_response.encoding = 'utf-8'
                filtered_content = make_media_playlist_absolute(variant_response.text, variant_url)
        except Exception as e:
            l.log("youtube", f"Error downloading media playlist for {youtube_id}: {e}")
    return filtered_content


def filter_and_modify_bandwidth(m3u8_content, youtube_id=None):
    """Pick one video variant and the audio track for the configured lang."""
    return filter_manifest(
        m3u8_content,
        lang,
        get_video_quality_height(),
        log=lambda message: l.log("youtube", message),
        youtube_id=youtube_id
    )


def _is_direct_stream_cache_valid(cache_path):
    if not os.path.isfile(cache_path):
        return False
    max_age_seconds = max(1, direct_stream_cache_hours) * 3600
    return (time.time() - os.path.getmtime(cache_path)) < max_age_seconds


def _direct_stream_cache_path(youtube_id):
    # Issue #119: include the quality tag in the filename so changing
    # video_quality in config invalidates previously-cached variant URLs.
    return os.path.join(media_folder, ".direct_cache", f"{youtube_id}.{lang}.{_quality_cache_tag()}.{DIRECT_CACHE_VERSION}.m3u8")

def _cleanup_direct_cache():
    """Delete cached manifests older than the cache limit."""
    cache_dir = os.path.join(media_folder, ".direct_cache")
    if not os.path.isdir(cache_dir):
        return
    max_age_seconds = max(1, direct_stream_cache_hours) * 3600
    now = time.time()
    for name in os.listdir(cache_dir):
        path = os.path.join(cache_dir, name)
        try:
            if os.path.isfile(path) and now - os.path.getmtime(path) > max_age_seconds:
                os.remove(path)
        except OSError:
            pass

def _save_direct_stream(youtube_id, m3u8_content):
    """Save the manifest in memory and on disk."""
    direct_stream_cache[_stream_cache_key(youtube_id)] = m3u8_content
    cache_path = _direct_stream_cache_path(youtube_id)
    try:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        with open(cache_path, 'w', encoding='utf-8') as cache_file:
            cache_file.write(m3u8_content)
    except Exception as e:
        l.log("youtube", f"Error saving direct stream cache for {youtube_id}: {e}")


def _load_direct_stream(youtube_id):
    """Load the manifest from disk. Returns None if missing or too old."""
    cache_path = _direct_stream_cache_path(youtube_id)
    if _is_direct_stream_cache_valid(cache_path):
        try:
            with open(cache_path, 'r', encoding='utf-8') as cache_file:
                return cache_file.read() or None
        except Exception:
            pass
    return None



## -- END


## -- STRM HELPERS
def video_id_exists_in_content(media_folder, video_id):
    return find_strm_path_for_video_id(media_folder, video_id) is not None


def parse_youtube_video(video):
    """Return clean metadata for one video, or None if unusable."""
    video_id = video.get('id')

    try:
        date = datetime.strptime(str(video.get('upload_date')), '%Y%m%d')
    except (ValueError, TypeError):
        l.log("youtube", f"Skipping {video_id}: invalid upload date '{video.get('upload_date')}'")
        return None

    # Issue #111: expose duration in the NFO so Jellyfin/Emby
    # can show content length without having to play the video.
    try:
        duration_seconds = int(float(video.get('duration') or 0))
    except (TypeError, ValueError):
        duration_seconds = 0

    return {
        "video_id": video_id,
        "video_name": video.get('title') or video_id,
        "description": video.get('description') or "",
        "thumbnail": video.get('thumbnail'),
        "upload_date": date.strftime('%Y-%m-%d'),
        "year": date.year,
        "duration_seconds": duration_seconds or "",
        "runtime": max(1, (duration_seconds + 59) // 60) if duration_seconds else "",
    }


def _channel_folder_name(video):
    channel_id = video.get('channel_id')
    name = (video.get('uploader_id') or str(channel_id)).replace('/user/', '@').replace('/streams', '')
    # Keep an existing "Name [ID]" folder so old videos are not added again
    old_name = sanitize(f"{name} [{channel_id}]")
    if os.path.isdir(os.path.join(media_folder, old_name)):
        return old_name
    return sanitize(name)

def _strm_content(method, video_id):
    # In `iframe` mode the STRM points directly to the public YouTube
    # watch URL, so players that support web/iframe playback (or the
    # user's external app) can resolve it natively without going
    # through ytdlp2STRM.
    if method == 'iframe':
        return _watch_url(video_id)
    return f'http://{host}:{port}/{source_platform}/{method}/{video_id}'


def _prepare_channel_folder(yt, channel_path, channel_id):
    """Create the channel folder and write tvshow.nfo."""
    f.folders().make_clean_folder(channel_path, False, ytdlp2strm_config)

    if yt.channel_url:
        info = yt
    else:
        # Keyword search: videos come from many channels. Get the info of
        # each channel once, only when its tvshow.nfo does not exist yet.
        if os.path.isfile(os.path.join(channel_path, "tvshow.nfo")):
            return
        info = Youtube()
        info.channel_url = f'https://www.youtube.com/channel/{channel_id}'
        info.load_channel_info()

    n.nfo(
        "tvshow",
        channel_path,
        {
            "uniqueid": channel_id,
            "uniqueid_type": "youtube_channel",
            "title": info.channel_name,
            "plot": (info.channel_description or "").replace('\n', ' <br/>'),
            "landscape": info.channel_landscape,
            "poster": info.channel_poster,
            "studio": "YouTube"
        }
    ).make_nfo()
## -- END


def _sleep_requests_args():
    return ['--sleep-requests', str(request_sleep_seconds)] if request_sleep_seconds > 0 else []


def _pause_between_batches():
    """Short random pause between groups of videos. Not inside one video: yt-dlp
    would then sleep before each of its many requests and a group takes minutes."""
    if request_sleep_seconds > 0:
        time.sleep(random.uniform(1, 3) * request_sleep_seconds)


def _only_videos_before_first_existing(videos):
    """Keep the videos that come before the first one with an existing STRM.

    `videos` must be newest first (the order yt-dlp returns).
    """
    strm_texts = {}  # channel path -> text of its .strm files, read once
    new_videos = []
    for video in videos:
        video_id = video.get('id')
        channel_path = f"{media_folder}/{_channel_folder_name(video)}"
        if channel_path not in strm_texts:
            strm_texts[channel_path] = read_strm_texts(channel_path)
        if any(video_id in text for text in strm_texts[channel_path]):
            l.log("youtube", f'Video {video_id} already exists, stop looking for older videos')
            break
        new_videos.append(video)
    return new_videos


def _wait_between_channels():
    if channel_delay_max <= 0:
        return
    delay = random.uniform(channel_delay_min, channel_delay_max)
    l.log("youtube", f'Waiting {delay:.1f}s before the next channel...')
    time.sleep(delay)


## -- MANDATORY TO_STRM FUNCTION
def to_strm(method):
    use_mmdd = episode_format == 'mmdd'
    use_yyyymmdd = episode_format == 'yyyymmdd'
    jellyfin_notifier = JellyfinNotifier(config)
    _cleanup_direct_cache()

    # Random order: if a cooldown ends the scan early, the same channels are not always the ones missed
    scan_order = random.sample(list(channels), len(channels))
    for index, youtube_channel in enumerate(scan_order):
        if polite.remaining(polite.GLOBAL) > 0:
            l.log("youtube", "[polite] YouTube is rate limiting us. Scan stopped, it will run again later.")
            break
        if index:
            _wait_between_channels()
        l.log("youtube", " --------------- ")
        l.log("youtube", f'Working {youtube_channel}...')
        yt = Youtube(youtube_channel)
        videos = yt.get_results()

        l.log("youtube", f'Channel URL: {yt.channel_url}')
        l.log("youtube", f'Channel Name: {yt.channel_name}')
        l.log("youtube", f'Channel Poster: {yt.channel_poster}')
        l.log("youtube", f'Channel Landscape: {yt.channel_landscape}')
        l.log("youtube", 'Channel Description: ')
        l.log("youtube", yt.channel_description or "")

        # Every ID in the list, new or not (videos has only the new ones in the fast way)
        listed = yt.listed_ids or [v['id'] for v in videos]
        if not listed:
            l.log("youtube", " no videos detected...")
            continue

        l.log("youtube", f'Videos detected: {len(listed)}, new to check: {len(videos)}')
        if yt.channel_url and videos:
            # Remember the library folder: next scans can list IDs only
            scan_cache.set_folder(yt.channel_url, _channel_folder_name(videos[0]))

        # Videos are newest first here. Cut at the first existing STRM.
        videos_to_add = (
            _only_videos_before_first_existing(videos)
            if stop_on_existing
            else videos[:]
        )

        # Process oldest first for episode numbering.
        videos_to_add.reverse()

        prepared_folders = set()
        strm_texts = {}  # channel path -> text of its .strm files, read once
        new_files = 0

        for video in videos_to_add:
            metadata = parse_youtube_video(video)
            if not metadata:
                continue

            video_id = metadata["video_id"]
            video_name = metadata["video_name"]
            upload_date = metadata["upload_date"]
            year = metadata["year"]
            channel_id = video.get('channel_id')
            channel_folder = _channel_folder_name(video)
            channel_path = f"{media_folder}/{channel_folder}"

            if channel_folder not in prepared_folders:
                _prepare_channel_folder(yt, channel_path, channel_id)
                prepared_folders.add(channel_folder)

            # Check first whether this video already has an STRM somewhere
            # in the channel folder. If it does, reuse the EXISTING file path
            # (with its original episode number and title). Otherwise a renamed
            # YouTube title or an incremented episode counter would generate
            # duplicate .nfo/.png files under a non-existent STRM.
            if channel_path not in strm_texts:
                strm_texts[channel_path] = read_strm_texts(channel_path)
            if any(video_id in text for text in strm_texts[channel_path]):
                l.log("youtube", f'Video {video_id} already exists in {channel_path}')
                continue

            # Create season folder based on video year (BEFORE creating NFO)
            season_folder = f"Season {year}"
            season_path = f"{channel_path}/{season_folder}"
            os.makedirs(season_path, exist_ok=True)

            # Format title with episode number (only for NEW videos)
            formatted_title = format_episode_title(
                video_name,
                season_path,
                upload_date,
                use_mmdd=use_mmdd,
                use_yyyymmdd=use_yyyymmdd
            )
            episode_number = extract_episode_number(formatted_title)

            # NFO, PNG and STRM must share the same base name so
            # Jellyfin/Emby match them to the same episode.
            item_name = sanitize(formatted_title)
            file_path = f"{season_path}/{item_name}.strm"

            ## -- BUILD VIDEO NFO FILE
            n.nfo(
                "episode",
                season_path,
                {
                    "item_name": item_name,
                    "title": sanitize(video_name),
                    "sorttitle": item_name,
                    "originaltitle": video_name,
                    "upload_date": upload_date,
                    "year": year,
                    "aired": upload_date,
                    # Time the file was added to the library, not the release date
                    "dateadded": datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                    "studio": "YouTube",
                    "channel": channel_id,
                    "uniqueid": video_id,
                    "uniqueid_type": "youtube",
                    "duration_seconds": metadata["duration_seconds"],
                    "runtime": metadata["runtime"],
                    "plot": metadata["description"].replace('\n', ' <br/>\n '),
                    "season": str(year),
                    "episode": episode_number,
                    "preview": metadata["thumbnail"]
                }
            ).make_nfo()
            ## -- END

            if not os.path.isfile(file_path):
                f.folders().write_file(file_path, _strm_content(method, video_id))
                new_files += 1
            strm_texts[channel_path].append(_strm_content(method, video_id))

        # Notify Jellyfin/Emby only when this channel has new videos
        if new_files and jellyfin_notifier.enabled:
            for channel_folder in prepared_folders:
                jellyfin_notifier.notify_new_content(f"{media_folder}/{channel_folder}")
                break  # one library scan is enough

    return True
## -- END


## -- PLAYBACK ROUTES
def direct(youtube_id, remote_addr):
    cache_key = f"{remote_addr}_{youtube_id}"
    if cache_key not in recent_requests:
        l.log("youtube", f'[{remote_addr}] Playing {youtube_id}')
        recent_requests[cache_key] = time.time()

    op = f"extract:{youtube_id}"

    if is_audio_id(youtube_id):
        audio_cache_key = f"{_stream_cache_key(youtube_id)}:audio"
        audio_url = direct_stream_cache.get(audio_cache_key)
        if not audio_url:
            blocked = _cooldown_response(op)
            if blocked:
                return blocked
            audio_url = first_url(run_ytdlp([
                '-f', 'bestaudio',
                '--get-url',
                '--no-playlist',
                '--no-warnings',
                _watch_url(base_video_id(youtube_id))
            ], op=op))
            if not audio_url:
                return _extraction_failed(op, f"No audio URL found for {youtube_id}")
            polite.record_success(op)
            direct_stream_cache[audio_cache_key] = audio_url
        return redirect(audio_url, 302)

    cached_stream = _load_direct_stream(youtube_id)
    if cached_stream:
        return _make_direct_response(cached_stream)

    # Cooling down after a failure or a 429/503: answer 503 + Retry-After
    # and do not run yt-dlp again.
    blocked = _cooldown_response(op)
    if blocked:
        return blocked

    filtered_content = _resolve_direct_m3u8(youtube_id)
    if filtered_content:
        polite.record_success(op)
        _save_direct_stream(youtube_id, filtered_content)
        return _make_direct_response(filtered_content)

    l.log("youtube", 'No manifest detected. Check your cookies config. \n* This video is age-restricted; some formats may be missing without authentication. Use --cookies-from-browser or --cookies for the authentication \n* Serving SD format. Please configure your cookies appropriately to access the manifest that serves the highest quality for this video')
    sd_url = first_url(run_ytdlp([
        '-f', get_single_file_format_selector(),
        '--get-url',
        '--no-playlist',
        '--no-warnings',
        _watch_url(youtube_id)
    ], op=op))
    if not sd_url:
        return _extraction_failed(op, f"No stream URL found for {youtube_id}")
    polite.record_success(op)
    # 302: stream URLs expire, so clients must not cache this redirect
    return redirect(sd_url, 302)

def bridge(youtube_id):
    is_audio = is_audio_id(youtube_id)
    video_url = _watch_url(base_video_id(youtube_id))
    op = f"extract:{youtube_id}"
    blocked = _cooldown_response(op)
    if blocked:
        return blocked

    # Get info for duration and size
    duration = None
    file_size = None
    try:
        info = json.loads(run_ytdlp(
            ['--dump-json', '--no-warnings', video_url],
            language=False,
            op=op
        ))
        duration = info.get('duration')
        file_size = info.get('filesize') or info.get('filesize_approx')
    except Exception as e:
        l.log("youtube", f"Error getting info: {e}")

    # Parse Range header
    range_header = request.headers.get('Range')
    byte_start = 0
    byte_end = None
    if range_header and file_size:
        match = re.search(r'(\d+)-(\d*)', range_header)
        if match:
            start_str, end_str = match.groups()
            byte_start = int(start_str)
            byte_end = int(end_str) if end_str else file_size - 1

    # Calculate start time for yt-dlp
    start_time = 0
    if byte_start > 0 and file_size and duration:
        start_time = (byte_start / file_size) * duration

    if is_audio:
        format_selector = 'bestaudio'
    elif sponsorblock:
        format_selector = get_video_format_selector('bestvideo+bestaudio')
    else:
        format_selector = get_video_format_selector('best')

    command = ['yt-dlp', '--no-warnings', '-o', '-', '-f', format_selector, '--restrict-filenames']
    if sponsorblock:
        command += ['--sponsorblock-remove', sponsorblock_cats]
    if start_time > 0:
        command += ['--download-sections', f'*{start_time}-inf']
    command.append(video_url)
    add_common_args(command)

    def generate():
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            while True:
                data = process.stdout.read1(65536)
                if not data:
                    break
                yield data
        finally:
            process.kill()
            process.wait()

    response = Response(stream_with_context(generate()), mimetype="video/mp4")
    response.headers['Accept-Ranges'] = 'bytes'
    # No Content-Length: yt-dlp output size is only an estimate, and a seek
    # starts from a time offset, not an exact byte. A wrong Content-Length
    # makes players stop early or fail. The stream is sent chunked instead.
    if file_size and byte_end is not None:
        response.status_code = 206
        response.headers['Content-Range'] = f'bytes {byte_start}-{byte_end}/{file_size}'

    return response


def download(youtube_id):
    video_url = _watch_url(base_video_id(youtube_id))
    op = f"extract:{youtube_id}"
    blocked = _cooldown_response(op)
    if blocked:
        return blocked
    temp_dir = os.path.join(os.getcwd(), 'temp')

    args = [
        '-f', 'bestaudio' if is_audio_id(youtube_id) else 'bv*+ba/b',
        '-o', os.path.join(temp_dir, '%(title)s.%(ext)s'),
        '--restrict-filenames',
        '--no-warnings',
        # Print the final file path after download (and merge/move)
        '--no-simulate',
        '--print', 'after_move:filepath',
    ]
    if sponsorblock:
        args += ['--sponsorblock-remove', sponsorblock_cats]
    args.append(video_url)

    output = run_ytdlp(args, op=op)
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    file_path = lines[-1] if lines else ""
    if not file_path or not os.path.isfile(file_path):
        l.log("youtube", f"Download failed for {youtube_id}")
        return "Download failed.", 500

    return send_file(file_path)
## -- END

