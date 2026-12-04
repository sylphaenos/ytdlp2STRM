"""Check IDs from web routes before they are given to yt-dlp.

Only a few characters are allowed. An ID that starts with '-' is refused by
default, because yt-dlp would read it as an option."""
import re

# Letters, numbers, _ . @ -
_ALLOWED_ID_RE = re.compile(r'^[A-Za-z0-9_.@-]+$')


def is_valid_media_id(value, max_length=128, allow_leading_dash=False):
    """True if `value` is safe to give to yt-dlp.

    allow_leading_dash: YouTube IDs can start with '-'. Use it only when the ID
    goes inside a full URL (https://www.youtube.com/watch?v=<id>), never alone.
    """
    if not isinstance(value, str):
        return False
    if not value or len(value) > max_length:
        return False
    if value.startswith('-') and not allow_leading_dash:
        return False
    return bool(_ALLOWED_ID_RE.match(value))
