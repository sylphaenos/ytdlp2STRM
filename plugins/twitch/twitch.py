from flask import stream_with_context, Response
from utils.sanitize import sanitize
from utils.ytdlp_common import format_selector, find_strm_path_for_video_id, video_id_exists_in_content, read_strm_texts
from utils import polite
from utils.ytdlp_runner import YtdlpRunner, pause_between_batches, sleep_requests_args, wait_between_channels
from utils.scan_cache import ScanCache, OLD_SKIP_DAYS, FAILED_SKIP_HOURS
from utils.storyboard_chapter_images import pick_storyboard, make_chapter_images
from utils.nfo_update import find_strm_items, nfo_path_for, read_nfo_tag
import json
import os
import re
import random
import subprocess
from utils.episode_numbering import (
    format_episode_title,
    extract_episode_number
)
import time
from datetime import datetime, timedelta
from cachetools import TTLCache
from core import config as c
from core import folders as f
from core import nfo as n
from core import log as l
from core.jellyfin_notifier import JellyfinNotifier


class Twitch:
    def __init__(self, channel):
        self.channel = channel
        self.twitch_channel_url = "https://www.twitch.tv/{}".format(channel)
        self.cache_key = f"twitch:{channel}"
        self.op = f"channel:{channel}"  # cooldown name for all requests of this channel
        self.load_channel_info()
        self.direct = self.get_direct()  # live check: runs on every scan
        self.videos = self.get_videos()

    def load_channel_info(self):
        """Name and images rarely change: reuse them for a few days."""
        cached = scan_cache.get_info(self.cache_key, channel_info_refresh_days)
        if cached and cached.get("name"):
            self.channel_name = cached["name"]
            self.images = cached["images"]
            return

        self.channel_name = self.get_name()
        self.images = self.get_thumbs()
        if self.images.get("poster") or self.images.get("landscape"):
            scan_cache.set_info(self.cache_key, name=self.channel_name, images=self.images)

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
        ], op=self.op).strip().replace('"', '')
        l.log("twitch", f"Got channel name: {channel_name}")

        if 'ERROR' in channel_name or not channel_name:
            channel_name = self.channel
        return channel_name

    def get_direct(self):
        # The current live stream. Empty when the channel is offline.
        l.log("twitch", "Getting direct stream (live)")
        output = run_ytdlp([
            '--print', METADATA_FORMAT,
            '--ignore-errors',
            '--no-warnings',
            self.twitch_channel_url
        ], op=self.op)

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

        response = polite.polite_request(
            "POST", 'https://gql.twitch.tv/gql', self.op, global_key=GLOBAL, headers=headers, json=data
        )
        if response is None:
            return []
        try:
            result = response.json()
        except ValueError:
            return []
        # A good answer is a list. An error answer is a dict.
        return result if isinstance(result, list) else []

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
        ], use_cookies=False, op=self.op)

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
        """Return the new video lines (newest first), as JSON text lines.

        First list only the IDs (cheap). Then load full metadata for the IDs that
        are not in the library yet, in small groups. Loading stops at the first
        video older than days_dateafter: the rest is older too.
        """
        l.log("twitch", "Listing videos for channel")
        output = run_ytdlp([
            '--flat-playlist',
            '--print', 'id',
            '--playlist-start', '1',
            '--playlist-end', videos_limit,
            '--ignore-errors',
            '--no-warnings',
            *_sleep_requests_args(),
            f'{self.twitch_channel_url}/videos'
        ], op=self.op)
        ids = []
        for line in output.splitlines():
            line = line.strip()
            if re.fullmatch(r'v\d+', line) and line not in ids:
                ids.append(line)

        channel_path = f"{media_folder}/{sanitize(self.channel)}"
        known_texts = read_strm_texts(channel_path)
        # VODs added while still recording: load them again to fix their NFO
        recording = _load_recording(channel_path)
        skipped = scan_cache.skipped(self.cache_key)
        wanted = []
        for video_id in ids:
            if video_id in recording:
                if video_id not in skipped:
                    wanted.append(video_id)
                continue
            if any(video_id in text for text in known_texts):
                if stop_on_existing:
                    l.log("twitch", f'Video {video_id} already exists, stop looking for older videos')
                    break
                continue
            if video_id not in skipped:
                wanted.append(video_id)
        l.log("twitch", f"Listed {len(ids)} videos, {len(wanted)} to load")

        cutoff = (datetime.now() - timedelta(days=_config_int("days_dateafter", 10))).strftime('%Y%m%d')
        lines, failed, first_old = [], [], None
        for start in range(0, len(wanted), DETAIL_BATCH_SIZE):
            batch = wanted[start:start + DETAIL_BATCH_SIZE]
            if start:
                _pause_between_batches()
            l.log("twitch", f"Loading videos {start + 1}-{start + len(batch)} of {len(wanted)}...")
            output = run_ytdlp([
                '--print', METADATA_FORMAT,
                '--ignore-errors',
                '--no-warnings',
                *[f'https://www.twitch.tv/videos/{video_id[1:]}' for video_id in batch]
            ], op=self.op)
            if _cooling_down(self.op):
                break  # Twitch asked us to slow down: stop, remember nothing
            got = set()
            for line in output.splitlines():
                line = line.strip()
                try:
                    data = json.loads(line) if line.startswith('{') else None
                except ValueError:
                    data = None
                if not isinstance(data, dict) or not data.get('id'):
                    continue
                got.add(data['id'])
                upload_date = str(data.get('upload_date') or '')
                if upload_date and upload_date < cutoff:
                    first_old = first_old or data['id']
                    continue
                lines.append(line)
            failed += [video_id for video_id in batch if video_id not in got]
            if first_old:
                break

        if first_old:
            kept = {json.loads(line)['id'] for line in lines}
            too_old = [i for i in wanted[wanted.index(first_old):] if i not in kept] if first_old in wanted else []
            scan_cache.skip(self.cache_key, too_old, OLD_SKIP_DAYS * 86400)
        scan_cache.skip(self.cache_key, failed, FAILED_SKIP_HOURS * 3600)
        l.log("twitch", f"Got {len(lines)} new video entries")
        return lines

recent_requests = TTLCache(maxsize=200, ttl=30)

# Settings
ytdlp2strm_config = c.Config(c.GENERAL_FILE).get_config()
config = c.Config(c.plugin_config_file('twitch')).get_config()
channels = c.Config(config["channels_list_file"]).get_channels()

media_folder = config["strm_output_folder"]
source_platform = "twitch"
server_url = c.server_url(ytdlp2strm_config)
sha256_channelShell = "580ab410bcd0c1ad194224957ae2241e5d252b2c5173d8e0cce9d32d5bb14efe"
client_id = "kimne78kx3ncx6brgo4mv6wki5h1ko"
client_version = "21e5a00f-b4e2-4fe7-a6a1-13de6e72e9b1"
# One JSON line per video, so line breaks in a description cannot break the parsing.
# 'formats' has the storyboard, used for chapter images (no second yt-dlp call needed).
METADATA_FORMAT = '%(.{id,title,description,thumbnail,upload_date,duration,is_live,chapters,formats})j'
# Per channel: IDs of VODs that were added while the stream was still recording.
# A recording VOD has no image and a wrong duration. After the stream ends, its NFO is written again.
RECORDING_FILE = ".recording_vods.json"

videos_limit = str(config.get("videos_limit", "10"))
cookies = config.get("cookies", "")
cookie_value = config.get("cookie_value", "")
episode_format = str(config.get("episode_format", "sequential")).lower()
video_quality = str(config.get("video_quality", "best")).strip().lower()
# Where to save chapter images:
#   "separate"  = <chapter_images_folder>/<video_id>/000.jpg (use a fast disk for the folder)
#   "alongside" = <episode name>-chapters/000.jpg next to the episode's .strm file
#   "off"       = no chapter images
chapter_images_location = str(config.get("chapter_images_location", "separate")).strip().lower()
if chapter_images_location not in ("separate", "alongside", "off"):
    raise ValueError(f'chapter_images_location must be "separate", "alongside" or "off", found: {chapter_images_location!r}')
chapter_images_folder = str(config.get("chapter_images_folder", "./chapter_images")).strip()


def _config_int(key, default):
    try:
        return int(config[key])
    except Exception:
        return default


# Stop reading a channel's video list at the first video that already has an STRM
stop_on_existing = c.get_bool(config, "stop_on_existing")
# Random wait (in seconds) between channels. 0 and 0 = no wait. Default 10 to 60.
channel_delay_min = max(0, _config_int("channel_delay_min", 10))
channel_delay_max = max(channel_delay_min, _config_int("channel_delay_max", 60))
# Seconds yt-dlp waits between its requests when listing IDs. Also the base of the pause
# between groups of videos being loaded (0 = no wait).
try:
    request_sleep_seconds = max(0.0, float(config.get("request_sleep_seconds", 0.75)))
except (TypeError, ValueError):
    request_sleep_seconds = 0.75
# Days to keep the channel name and images before asking Twitch again
channel_info_refresh_days = max(1, _config_int("channel_info_refresh_days", 7))
# Videos are loaded in small groups. Loading stops at the first video older than days_dateafter.
DETAIL_BATCH_SIZE = 5
scan_cache = ScanCache(os.path.join(media_folder, ".scan_cache.json"))


def get_video_format_selector(default_selector='best'):
    return format_selector(video_quality, default_selector)


def set_cookies_to_command(command):
    if cookies and cookie_value and str(cookies).strip() and str(cookie_value).strip():
        command.extend([f'--{cookies}', cookie_value])


GLOBAL = polite.TWITCH_GLOBAL
_runner = YtdlpRunner("twitch", GLOBAL)
_cooling_down = _runner.cooling_down
_cooldown_response = _runner.cooldown_response
_extraction_failed = _runner.extraction_failed


def run_ytdlp(args, use_cookies=True, op=None):
    """Run yt-dlp (with the cookies from the config) and return the output text."""
    command = ['yt-dlp', *args]
    if use_cookies:
        set_cookies_to_command(command)
    return _runner.run(command, op)


def _pause_between_batches():
    pause_between_batches(request_sleep_seconds)


def _sleep_requests_args():
    return sleep_requests_args(request_sleep_seconds)

def _load_recording(channel_path):
    try:
        with open(os.path.join(channel_path, RECORDING_FILE), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}

def _save_recording(channel_path, recording):
    # Forget IDs whose STRM was removed
    recording = {i: s for i, s in recording.items() if video_id_exists_in_content(channel_path, i)}
    path = os.path.join(channel_path, RECORDING_FILE)
    try:
        if recording:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(recording, fh)
        elif os.path.isfile(path):
            os.remove(path)
    except Exception as e:
        l.log("twitch", f"Could not save {RECORDING_FILE}: {e}")


def _chapter_image_folder(video_id, strm_path):
    """Folder of the chapter images of a VOD, or None when there are none."""
    if chapter_images_location == "alongside":
        return os.path.abspath(os.path.splitext(strm_path)[0] + "-chapters")  # next to the episode
    if chapter_images_location == "separate":
        return os.path.abspath(os.path.join(chapter_images_folder, video_id))
    return None


def _make_chapter_images(metadata, strm_path):
    """Save the chapter images of a VOD that has stopped recording. Safe to call again:
    it does nothing when all images exist."""
    video_id = metadata["video_id"]
    image_folder = _chapter_image_folder(video_id, strm_path)
    if not image_folder or metadata["is_live"] or not metadata["chapters"]:
        return
    if os.path.isdir(image_folder) and len(os.listdir(image_folder)) >= len(metadata["chapters"]):
        return
    if not metadata.get("storyboard"):
        l.log("twitch", f"No storyboard for {video_id}, no chapter images")
        return
    if _cooling_down():
        return
    l.log("twitch", f"Making chapter images for {video_id}")
    try:
        make_chapter_images(
            metadata["storyboard"],
            metadata["chapters"],
            metadata["duration_seconds"] or 0,
            image_folder,
            op="chapters:sheets",
            global_key=GLOBAL,
            log=lambda message: l.log("twitch", message),
            sleep_seconds=request_sleep_seconds,
        )
    except Exception as e:
        l.log("twitch", f"Could not make chapter images for {video_id}: {e}")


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
    video_name = re.sub(
        r'(?:\s*[|?]\s*@[\w]+)?\s*\d{4}-\d{2}-\d{2}\s+\d{2}[：:]\d{2}\s*$|'
        r'\s*\|\s*@[\w]+\s*$',
        '',
        data.get('title') or ''
    ).strip() or video_id

    return {
        "video_id": video_id,
        "video_name": video_name,
        "description": description,
        "thumbnail": data.get('thumbnail') or "",
        "upload_date": date.strftime('%Y-%m-%d'),
        "year": date.year,
        "duration_seconds": duration_seconds or "",
        "runtime": runtime,
        # True while the VOD of a live stream is still recording
        "is_live": bool(data.get('is_live')),
        # (start seconds, title, chapter number). Titles are the games played.
        # The number is the position in yt-dlp's list: it names the chapter image file.
        "chapters": [
            (int(c.get('start_time') or 0), c['title'], number)
            for number, c in enumerate(data.get('chapters') or [])
            if isinstance(c, dict) and c.get('title')
        ],
        # Unique chapter titles, in order.
        "tags": list(dict.fromkeys(
            c['title'] for c in (data.get('chapters') or [])
            if isinstance(c, dict) and c.get('title')
        )),
        # Seek-bar previews, used to make chapter images
        "storyboard": pick_storyboard(data.get('formats')),
    }


def _strm_content(method, twitch_channel, video_id):
    return f"{server_url}/{source_platform}/{method}/{twitch_channel}@{video_id}"


def _episode_nfo_data(metadata, twitch_channel, item_name, title, sorttitle, episode, strm_path=None):
    # Chapters get the path of their image. The image may not exist yet (it is made when the
    # VOD stops recording, or may fail), so a reader must check that the file exists.
    image_folder = _chapter_image_folder(metadata["video_id"], strm_path) if strm_path else None
    chapters = [
        (start, chapter_title, os.path.join(image_folder, f"{number:03d}.jpg") if image_folder else "")
        for start, chapter_title, number in metadata["chapters"]
    ]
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
        "tags": metadata["tags"],
        "chapters": chapters,
        "duration_seconds": metadata["duration_seconds"],
        "runtime": metadata["runtime"],
        "plot": metadata["description"].replace('\n', ' <br/>\n '),
        "season": str(metadata["year"]),
        "episode": episode,
        "preview": metadata["thumbnail"]
    }

def _parse_strm(text):
    """(channel, video id) from the text of a VOD STRM, or None (live STRM, other platform)."""
    match = re.search(rf'/{source_platform}/[^/]+/([^/@\s]+)@(v\d+)$', text)
    return (match.group(1), match.group(2)) if match else None


def _rewrite_episode_nfo(metadata, twitch_channel, strm_path):
    """Write the NFO of an existing STRM again, at the same path. Keep its dateadded."""
    item_name = os.path.splitext(os.path.basename(strm_path))[0]
    data = _episode_nfo_data(
        metadata,
        twitch_channel,
        item_name=item_name,
        title=sanitize(metadata["video_name"]),
        sorttitle=item_name,
        episode=extract_episode_number(item_name),
        strm_path=strm_path
    )
    old_dateadded = read_nfo_tag(nfo_path_for(strm_path), "dateadded")
    if old_dateadded:
        data["dateadded"] = old_dateadded
    n.Nfo("episode", os.path.dirname(strm_path), data).make_nfo(overwrite=True)
    _make_chapter_images(metadata, strm_path)  # only makes the missing ones


def update_nfos():
    """nfo mode: write the NFO again for every VOD that has an STRM.
    Makes no new STRM files. Downloads missing episode images and chapter images."""
    items = find_strm_items(media_folder, _parse_strm)
    l.log("twitch", f"[nfo] Found {len(items)} VOD STRM files to update")

    # Group by channel, so each channel uses its own cooldown name
    by_channel = {}
    for strm_path, (twitch_channel, video_id) in items:
        by_channel.setdefault(twitch_channel, []).append((strm_path, video_id))

    updated = 0
    for index, (twitch_channel, group) in enumerate(by_channel.items()):
        if polite.remaining(GLOBAL) > 0:
            l.log("twitch", "[nfo] Twitch is rate limiting us. Stopped, run it again later.")
            break
        if index:
            wait_between_channels("twitch", channel_delay_min, channel_delay_max)
        l.log("twitch", f"[nfo] Channel {twitch_channel}: {len(group)} VODs")
        op = f"channel:{twitch_channel}"
        done = []
        for start in range(0, len(group), DETAIL_BATCH_SIZE):
            batch = group[start:start + DETAIL_BATCH_SIZE]
            if start:
                _pause_between_batches()
            output = run_ytdlp([
                '--print', METADATA_FORMAT,
                '--ignore-errors',
                '--no-warnings',
                *[f'https://www.twitch.tv/videos/{video_id[1:]}' for _, video_id in batch]
            ], op=op)
            if _cooling_down(op):
                l.log("twitch", f"[nfo] {twitch_channel} is cooling down, rest of the channel skipped")
                break
            found = {}
            for line in output.splitlines():
                metadata = parse_twitch_metadata_line(line, twitch_channel, "nfo")
                if metadata:
                    found[metadata["video_id"]] = metadata
            for strm_path, video_id in batch:
                metadata = found.get(video_id)
                if not metadata:
                    l.log("twitch", f"[nfo] {video_id} not found (deleted or expired?), NFO kept")
                elif metadata["is_live"]:
                    l.log("twitch", f"[nfo] {video_id} is still recording, NFO kept")
                else:
                    _rewrite_episode_nfo(metadata, twitch_channel, strm_path)
                    done.append(video_id)
        updated += len(done)

        # These VODs have their final NFO now: the normal scan does not need to fix them
        channel_path = f"{media_folder}/{sanitize(twitch_channel)}"
        recording = _load_recording(channel_path)
        if any(video_id in recording for video_id in done):
            for video_id in done:
                recording.pop(video_id, None)
            _save_recording(channel_path, recording)

    l.log("twitch", f"[nfo] Done, {updated} NFO files updated")
    jellyfin_notifier = JellyfinNotifier(config)
    if updated and jellyfin_notifier.enabled:
        jellyfin_notifier.notify_new_content(media_folder)
    return True


# Every plugin must have to_strm(method)
def to_strm(method):
    if method == 'nfo':
        return update_nfos()
    use_mmdd = episode_format == 'mmdd'
    use_yyyymmdd = episode_format == 'yyyymmdd'

    # Random order: if a cooldown ends the scan early, the same channels are not always the ones missed
    scan_order = random.sample(list(channels), len(channels))
    for index, twitch_channel in enumerate(scan_order):
        if polite.remaining(GLOBAL) > 0:
            l.log("twitch", "[polite] Twitch is rate limiting us. Scan stopped, it will run again later.")
            break
        if index > 0:
            wait_between_channels("twitch", channel_delay_min, channel_delay_max)
        l.log("twitch", f"Preparing channel {twitch_channel}")
        twitch_channel = twitch_channel.replace('https://www.twitch.tv/', '').strip('/')
        twitch = Twitch(twitch_channel)
        if _cooling_down(twitch.op):
            # The answers are empty. Change no files (an empty live check would delete the live STRM).
            l.log("twitch", f"[polite] {twitch_channel} skipped, cooling down")
            continue

        channel_folder = sanitize(twitch_channel)
        channel_path = f"{media_folder}/{channel_folder}"

        f.Folders().make_clean_folder(channel_path, False, ytdlp2strm_config)

        n.Nfo(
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

        new_files = 0

        # Live stream
        live_name = sanitize(f"!000-live-{twitch_channel}")  # fixed name
        live_strm_path = f"{channel_path}/{live_name}.strm"
        live_metadata = parse_twitch_metadata_line(twitch.direct[0], twitch_channel, "direct") if twitch.direct[0] else None

        if live_metadata:
            # For live streams yt-dlp sets title = "<channel> (live)" and puts the
            # real stream title in description. Use the description as the title.
            stream_title = live_metadata["description"].strip()
            if stream_title:
                live_metadata["video_name"] = stream_title
                live_metadata["description"] = ""
            if not os.path.isfile(live_strm_path):
                f.Folders().write_file(
                    live_strm_path,
                    _strm_content(method, twitch_channel, live_metadata["video_id"])
                )
                new_files += 1

            n.Nfo(
                "episode",
                channel_path,
                _episode_nfo_data(
                    live_metadata,
                    twitch_channel,
                    item_name=live_name,
                    title=sanitize(f'[LIVE] {live_metadata["video_name"]}'),
                    sorttitle=live_name,
                    episode="1"
                )
            ).make_nfo(overwrite=True)  # The live file name is fixed: update the title on every scan
        else:
            l.log("twitch", "The channel is not currently live")
            for ext in ('.strm', '.nfo', '.png'):
                try:
                    os.remove(live_strm_path.replace('.strm', ext))
                except Exception:
                    pass

        # Videos (VODs). get_videos already stopped at the first existing one (stop_on_existing).
        video_lines = twitch.videos
        recording = _load_recording(channel_path)
        # Oldest first, so older videos get lower episode numbers
        for line in reversed(video_lines):
            metadata = parse_twitch_metadata_line(line, twitch_channel, "videos")
            if not metadata:
                continue

            video_id = metadata["video_id"]
            existing_strm = find_strm_path_for_video_id(channel_path, video_id)
            if existing_strm:
                if video_id in recording and not metadata["is_live"]:
                    sig = [metadata["duration_seconds"], len(metadata["chapters"])]
                    if recording[video_id] != sig:
                        # Duration or chapters changed: write the NFO again
                        item_name = os.path.splitext(os.path.basename(existing_strm))[0]
                        l.log("twitch", f'Video {video_id} finished recording, updating its NFO')
                        n.Nfo(
                            "episode",
                            os.path.dirname(existing_strm),
                            _episode_nfo_data(
                                metadata,
                                twitch_channel,
                                item_name=item_name,
                                title=sanitize(metadata["video_name"]),
                                sorttitle=item_name,
                                episode=extract_episode_number(item_name),
                                strm_path=existing_strm
                            )
                        ).make_nfo(overwrite=True)
                        recording[video_id] = sig
                        new_files += 1  # Jellyfin must read the new NFO
                        _make_chapter_images(metadata, existing_strm)
                    else:
                        _make_chapter_images(metadata, existing_strm)  # Try again if the first try failed
                        recording.pop(video_id)  # Same as last scan: done
                else:
                    l.log("twitch", f'Video {video_id} already exists')
                continue

            # One season folder per year
            season_path = f"{channel_path}/Season {metadata['year']}"
            os.makedirs(season_path, exist_ok=True)

            formatted_title = format_episode_title(
                metadata["video_name"],
                season_path,
                metadata["upload_date"],
                use_mmdd=use_mmdd,
                use_yyyymmdd=use_yyyymmdd
            )
            item_name = sanitize(formatted_title)
            file_path = f"{season_path}/{item_name}.strm"

            n.Nfo(
                "episode",
                season_path,
                _episode_nfo_data(
                    metadata,
                    twitch_channel,
                    item_name=item_name,
                    title=sanitize(metadata["video_name"]),
                    sorttitle=item_name,
                    episode=extract_episode_number(formatted_title),
                    strm_path=file_path
                )
            ).make_nfo()

            if not os.path.isfile(file_path):
                f.Folders().write_file(file_path, _strm_content(method, twitch_channel, video_id))
                new_files += 1
            if metadata["is_live"]:
                recording[video_id] = None
            else:
                _make_chapter_images(metadata, file_path)

        _save_recording(channel_path, recording)

        # Notify Jellyfin/Emby only when this channel has new videos
        jellyfin_notifier = JellyfinNotifier(config)
        if new_files and jellyfin_notifier.enabled:
            jellyfin_notifier.notify_new_content(channel_path)

    return True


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
        ], op=f"extract:{twitch_id}")
        # yt-dlp may print more than one line; use the first URL
        urls = [line.strip() for line in output.splitlines() if line.strip().startswith('http')]
        if urls:
            return page_url, urls[0]
    return None, None


# Playback (called by routes.py)
def direct(twitch_id, remote_addr):
    cache_key = f"{remote_addr}_{twitch_id}"
    if cache_key not in recent_requests:
        l.log("twitch", f'[{remote_addr}] Playing {twitch_id}')
        recent_requests[cache_key] = time.time()

    op = f"extract:{twitch_id}"
    blocked = _cooldown_response(op)
    if blocked:
        return blocked

    page_url, stream_url = _resolve_twitch_source(twitch_id)
    if not stream_url:
        return _extraction_failed(op, f"No stream URL found for {twitch_id}")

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
    op = f"extract:{twitch_id}"
    blocked = _cooldown_response(op)
    if blocked:
        return blocked

    page_url, stream_url = _resolve_twitch_source(twitch_id)
    if not page_url:
        return _extraction_failed(op, f"No stream found for {twitch_id}")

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
