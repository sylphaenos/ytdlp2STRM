import random
import time

from core import log as l
from core import worker as w
from utils import polite

DISPLAY_NAMES = {"youtube": "YouTube", "twitch": "Twitch"}


def sleep_requests_args(seconds):
    """yt-dlp arguments to wait between its requests (none when seconds is 0)."""
    return ['--sleep-requests', str(seconds)] if seconds > 0 else []


def wait_between_channels(platform, delay_min, delay_max):
    """Random wait (seconds) before the next channel. Nothing when delay_max is 0."""
    if delay_max <= 0:
        return
    delay = random.uniform(delay_min, delay_max)
    l.log(platform, f'Waiting {delay:.1f}s before the next channel...')
    time.sleep(delay)


def pause_between_batches(seconds):
    """Short random pause between groups of videos. Not inside one video: yt-dlp
    would then sleep before each of its many requests and a group takes minutes."""
    if seconds > 0:
        time.sleep(random.uniform(1, 3) * seconds)


class YtdlpRunner:
    """Cooldown handling and yt-dlp runs for one platform.

    platform is the log name ("twitch"). global_key is the platform's polite
    key (for example polite.TWITCH_GLOBAL): while it is cooling down, nothing
    is run for that platform.
    """

    def __init__(self, platform, global_key):
        self.platform = platform
        self.global_key = global_key
        self.name = DISPLAY_NAMES.get(platform, platform.capitalize())

    def cooling_down(self, op=None):
        return polite.remaining(self.global_key) > 0 or bool(op and polite.remaining(op) > 0)

    def cooldown_response(self, op):
        """503 with Retry-After while `op` (or the whole platform) is cooling down, else None."""
        wait = max(polite.remaining(op), polite.remaining(self.global_key))
        if wait <= 0:
            return None
        return (f"{self.name} is rate limiting us. Try again later.", 503,
                {"Retry-After": str(int(wait) + 1)})

    def extraction_failed(self, op, message):
        """Log a failed extraction. Start a cooldown so repeated requests do not retry at once.
        Answer 503 if the platform asked us to slow down, otherwise 404."""
        l.log(self.platform, message)
        if self.cooling_down(op):
            return self.cooldown_response(op)
        polite.record_failure(op, base=30.0, cap=600.0)
        return "Stream not found.", 404

    def run(self, command, op=None):
        """Run a full yt-dlp command and return the output text.

        op names the operation for cooldowns (for example "extract:<id>").
        While it, or the platform cooldown, is active yt-dlp is not run and "" is returned.
        When the output says the platform asked us to slow down, a cooldown starts.
        """
        if self.cooling_down(op):
            l.log(self.platform, f"[polite] {op or self.platform} is cooling down, yt-dlp not run")
            return ""

        output = w.Worker(command).output() or ""

        if polite.looks_rate_limited(output):
            delay = polite.record_failure(op or self.global_key, base=30.0, cap=1800.0)
            polite.record_failure(self.global_key, base=60.0, cap=1800.0)
            l.log(self.platform, f"[polite] {self.name} asked us to slow down ({op or self.platform}). Cooling down {delay:.0f}s")
        else:
            polite.record_success(op or self.global_key)
        return output
