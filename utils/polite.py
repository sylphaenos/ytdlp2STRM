"""Be a polite client: respect 429/503, Retry-After, back off, and keep cooldowns.

Cooldowns are kept per operation (a string such as "extract:<video id>").
GLOBAL is shared by all YouTube work. It is set when YouTube says "slow down".
"""
import json
import os
import random
import re
import threading
import time
from email.utils import parsedate_to_datetime

import requests

GLOBAL = "youtube:global"
TWITCH_GLOBAL = "twitch:global"
# Cooldowns are saved here, so a restart does not forget a rate limit.
STATE_PATH = os.environ.get("POLITE_STATE_PATH", "./config/polite_state.json")
RETRYABLE_STATUS = (429, 500, 502, 503, 504)
MAX_RETRY_AFTER = 3600  # never wait longer than 1 hour because of a header

# yt-dlp hides the HTTP status. These texts in its output mean "slow down".
_RATE_LIMIT_RE = re.compile(
    r"HTTP Error (429|503)|Too Many Requests|rate[- ]?limit|Sign in to confirm",
    re.IGNORECASE,
)

_lock = threading.Lock()
_state = {}  # key -> [failure count, blocked until (epoch seconds)]


def _load_state():
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as state_file:
            saved = json.load(state_file)
        now = time.time()
        for key, (count, until) in saved.items():
            # keep a failure count for a day after its cooldown ended (backoff keeps growing)
            if until > now - 86400:
                _state[key] = [int(count), float(until)]
    except Exception:
        pass  # no file or a broken file: start empty


def _save_state():
    """Write the state to disk. Call it with _lock held."""
    try:
        os.makedirs(os.path.dirname(STATE_PATH) or ".", exist_ok=True)
        temp_path = f"{STATE_PATH}.tmp"
        with open(temp_path, "w", encoding="utf-8") as state_file:
            json.dump(_state, state_file)
        os.replace(temp_path, STATE_PATH)  # a crash never leaves a broken file
    except Exception:
        pass


_load_state()


def remaining(key):
    """Seconds left in the cooldown of `key` (0 when free)."""
    with _lock:
        state = _state.get(key)
        return max(0.0, state[1] - time.time()) if state else 0.0


def backoff_delay(failures, base=5.0, cap=900.0):
    """Exponential backoff. Jitter: a random value in the upper half."""
    delay = min(cap, base * 2 ** (max(failures, 1) - 1))
    return random.uniform(delay / 2, delay)


def record_failure(key, retry_after=None, base=5.0, cap=900.0):
    """Start or extend the cooldown of `key`. Returns the delay in seconds.

    With Retry-After, wait at least that long. Otherwise use exponential backoff.
    A cooldown is never shortened.
    """
    with _lock:
        state = _state.setdefault(key, [0, 0.0])
        state[0] += 1
        if retry_after is not None:
            delay = min(retry_after, MAX_RETRY_AFTER) + random.uniform(0, 1)
        else:
            delay = backoff_delay(state[0], base, cap)
        state[1] = max(state[1], time.time() + delay)
        _save_state()
        return delay


def record_success(key):
    with _lock:
        if _state.pop(key, None) is not None:
            _save_state()


def parse_retry_after(value):
    """Retry-After header (seconds or HTTP date) -> seconds, or None."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        seconds = parsedate_to_datetime(value).timestamp() - time.time()
    except (TypeError, ValueError):
        return None
    return max(0.0, seconds)


def looks_rate_limited(text):
    """True when yt-dlp output says "slow down".

    JSON lines (video metadata) are ignored: a video description can contain
    words like "rate limit" and must not start a cooldown.
    """
    lines = [line for line in (text or "").splitlines() if not line.lstrip().startswith("{")]
    return bool(_RATE_LIMIT_RE.search("\n".join(lines)))


def polite_request(method, url, op, timeout=15, retries=2, max_wait=10, global_key=GLOBAL, **kwargs):
    """requests.request that respects 429/5xx and Retry-After.

    global_key is the platform cooldown shared by all its requests (None: only `op` counts).
    Returns the response, or None when `op` is cooling down or the request failed.
    A short wait (up to max_wait seconds) is done here, then it tries again, up to
    `retries` times. A longer wait is not done here: it becomes a cooldown for `op`.
    A response with another status (404, 403, ...) is returned as it is.
    """
    if remaining(op) > 0 or (global_key and remaining(global_key) > 0):
        return None

    for attempt in range(retries + 1):
        try:
            response = requests.request(method, url, timeout=timeout, **kwargs)
        except requests.RequestException:
            response = None

        if response is not None and response.status_code not in RETRYABLE_STATUS:
            record_success(op)
            return response

        retry_after = (
            parse_retry_after(response.headers.get("Retry-After"))
            if response is not None else None
        )
        delay = record_failure(op, retry_after)
        if global_key and response is not None and response.status_code in (429, 503):
            record_failure(global_key, retry_after, base=60.0, cap=1800.0)

        if attempt == retries or delay > max_wait:
            return None
        time.sleep(delay)
    return None


def polite_get(url, op, **kwargs):
    return polite_request("GET", url, op, **kwargs)
