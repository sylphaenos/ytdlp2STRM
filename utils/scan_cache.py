"""Small JSON cache that saves requests between scans.

Per source (a channel URL, a Twitch channel) it keeps:
- info: channel name, description, images and the library folder name
- skip: video IDs not to fetch again until a time (too old, or failed to load)
"""
import json
import os
import threading
import time

INFO_MAX_AGE_DAYS = 7      # refresh the channel name, images and description after this
FAILED_SKIP_HOURS = 6      # do not retry a video that failed to load for this long
OLD_SKIP_DAYS = 30         # do not fetch a too-old video again for this long

_lock = threading.Lock()


class ScanCache:
    def __init__(self, path):
        self.path = path
        self.data = self._read()

    def _read(self):
        try:
            with open(self.path, 'r', encoding='utf-8') as cache_file:
                data = json.load(cache_file)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _write(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            temp_path = f"{self.path}.tmp"
            with open(temp_path, 'w', encoding='utf-8') as cache_file:
                json.dump(self.data, cache_file)
            os.replace(temp_path, self.path)  # a crash never leaves a broken file
        except Exception:
            pass

    def _entry(self, key):
        return self.data.setdefault(key, {"info": {}, "skip": {}})

    # -- info
    def get_info(self, key, max_age_days=INFO_MAX_AGE_DAYS):
        """Cached info, or None when missing or older than max_age_days."""
        with _lock:
            info = self.data.get(key, {}).get("info") or {}
        if not info or time.time() - info.get("fetched_at", 0) > max_age_days * 86400:
            return None
        return info

    def get_folder(self, key):
        """Library folder name of this source, even if the info is old."""
        with _lock:
            return (self.data.get(key, {}).get("info") or {}).get("folder")

    def set_info(self, key, **values):
        with _lock:
            info = self._entry(key)["info"]
            info.update(values)
            info["fetched_at"] = time.time()
            self._write()

    def set_folder(self, key, folder):
        """Remember the folder without touching the age of the other info."""
        with _lock:
            info = self._entry(key)["info"]
            if info.get("folder") != folder:
                info["folder"] = folder
                self._write()

    # -- skip list
    def skipped(self, key):
        """Set of video IDs to skip now."""
        now = time.time()
        with _lock:
            skip = self.data.get(key, {}).get("skip") or {}
            return {video_id for video_id, until in skip.items() if until > now}

    def skip(self, key, video_ids, seconds):
        if not video_ids:
            return
        now = time.time()
        with _lock:
            skip = self._entry(key)["skip"]
            for video_id in video_ids:
                skip[video_id] = now + seconds
            for video_id in [v for v, until in skip.items() if until <= now]:
                del skip[video_id]  # drop expired entries
            self._write()
