import re
import subprocess
from core import log as l


# yt-dlp errors that are harmless when a video in a channel feed cannot be read
# without credentials. They are collapsed into one summary line per run.
_BENIGN_YTDLP_PATTERNS = (
    'members-only',
    'member-only',
    "channel's members",
    'join this channel',
    'private video',
    'video unavailable',
    'this video has been removed',
    'sign in to confirm your age',
    'premium members',
    'requires payment',
    'video is not available',
)

# Messages Twitch gives for an offline channel. Not errors.
_OFFLINE_MESSAGES = (
    'The channel is not currently live',
    '[twitch:stream] videos: videos does not exist',
)

_YOUTUBE_ID_RE = re.compile(r'\[youtube\][^:]*?\b([A-Za-z0-9_-]{11})\b')


def _classify_stderr(stderr):
    """Split yt-dlp stderr into (benign_ids, benign_count, other_lines)."""
    benign_ids = set()
    benign_count = 0
    other_lines = []
    for raw in stderr.splitlines():
        line = raw.strip()
        if not line:
            continue
        if any(p in line.lower() for p in _BENIGN_YTDLP_PATTERNS):
            benign_count += 1
            match = _YOUTUBE_ID_RE.search(line)
            if match:
                benign_ids.add(match.group(1))
        else:
            other_lines.append(line)
    return benign_ids, benign_count, other_lines


class Worker:
    def __init__(self, command):
        self.command = command

    def output(self):
        """Run the command, log its useful errors and return stdout."""
        process = subprocess.run(self.command, capture_output=True, text=True)
        if process.stderr and not any(m in process.stderr for m in _OFFLINE_MESSAGES):
            benign_ids, benign_count, other_lines = _classify_stderr(process.stderr)
            if benign_count:
                ids = f": {', '.join(sorted(benign_ids))}" if benign_ids else ""
                l.log(
                    "worker",
                    f"Skipped {len(benign_ids) or benign_count} inaccessible video(s) "
                    f"(members-only/private/unavailable){ids}"
                )
            if other_lines:
                l.log("worker", '\n'.join(other_lines))
        return process.stdout
