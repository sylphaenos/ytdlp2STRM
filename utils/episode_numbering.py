import os
import re
from datetime import datetime


def parse_upload_date(upload_date: str):
    """Parse YYYY-MM-DD or YYYYMMDD dates."""
    if not upload_date:
        return None

    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(upload_date, fmt)
        except (ValueError, TypeError):
            continue

    return None


def get_max_episode_suffix(folder_path: str, pattern: re.Pattern) -> int:
    """Find the highest suffix matching a given episode pattern."""
    max_suffix = 0

    if not folder_path or not os.path.exists(folder_path):
        return max_suffix

    for root, _, files in os.walk(folder_path):
        for file in files:
            if not file.endswith(".strm"):
                continue

            match = pattern.search(file)
            if match:
                max_suffix = max(max_suffix, int(match.group(1)))

    return max_suffix


def get_next_episode_number(folder_path: str, year: int) -> str:
    """Find the next sequential episode number for a season."""
    pattern = re.compile(rf"S{year}E(\d+)")

    max_episode = get_max_episode_suffix(folder_path, pattern)

    return f"{max_episode + 1:02d}"


def get_episode_number_from_date(
    upload_date: str,
    use_mmdd: bool = False,
    use_yyyymmdd: bool = False,
    folder_path: str = None
) -> str:
    """Generate an episode number using the upload date."""

    date_obj = parse_upload_date(upload_date)

    if not date_obj:
        return "01"

    if use_yyyymmdd:
        date_prefix = date_obj.strftime("%Y%m%d")

    elif use_mmdd:
        date_prefix = date_obj.strftime("%m%d")

    else:
        return "01"

    pattern = re.compile(
        rf"S{date_obj.year}E{date_prefix}(\d+)"
    )

    max_suffix = get_max_episode_suffix(folder_path, pattern)

    return f"{date_prefix}{max_suffix + 1}"


def format_episode_title(
    title: str,
    folder_path: str,
    upload_date: str = None,
    use_mmdd: bool = False,
    use_yyyymmdd: bool = False
) -> str:
    """Format a title with its season and episode prefix."""

    date_obj = parse_upload_date(upload_date)
    year = date_obj.year if date_obj else datetime.now().year

    if date_obj and (use_mmdd or use_yyyymmdd):
        episode_number = get_episode_number_from_date(
            upload_date,
            use_mmdd=use_mmdd,
            use_yyyymmdd=use_yyyymmdd,
            folder_path=folder_path
        )
    else:
        episode_number = get_next_episode_number(
            folder_path,
            year
        )

    return f"S{year}E{episode_number} - {title}"


def extract_episode_number(formatted_title: str) -> str:
    """Extract episode number from formatted episode title."""
    match = re.match(r"^S\d+E(\d+)", formatted_title)

    return match.group(1) if match else "01"
