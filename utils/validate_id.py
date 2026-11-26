"""
Validation of identifiers received by web routes.

These IDs (youtube_id, twitch_id, crunchyroll_id, etc.) are passed
as arguments to yt-dlp or external tools.

To prevent argument injection (e.g. an ID beginning with '-'
being interpreted as a command-line option), allowed characters
are restricted and values beginning with '-' are rejected by default.
"""
import re

# Allow letters, numbers, underscores, hyphens, dots, and @.
_ALLOWED_ID_RE = re.compile(r'^[A-Za-z0-9_.@-]+$')


def is_valid_media_id(value, max_length=128, allow_leading_dash=False):
    """Return True if `value` is a safe identifier to pass to yt-dlp.

    allow_leading_dash: YouTube IDs can begin with '-'. Only enable this
    when the ID is passed to yt-dlp inside a full URL
    (https://www.youtube.com/watch?v=<id>), never as a bare argument.
    """
    if not isinstance(value, str):
        return False
    if not value or len(value) > max_length:
        return False
    # Prevent the value from being read as a command-line option.
    if value.startswith('-') and not allow_leading_dash:
        return False
    return bool(_ALLOWED_ID_RE.match(value))
