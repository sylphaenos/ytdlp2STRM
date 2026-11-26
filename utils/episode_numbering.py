
import os
import re
from datetime import datetime


def parse_upload_date(upload_date: str):
    """Parse YYYY-MM-DD or YYYYMMDD dates."""
    if not upload_date:
        return None

    try:
        if "-" in upload_date:
            return datetime.strptime(upload_date, "%Y-%m-%d")
        return datetime.strptime(upload_date, "%Y%m%d")
    except (ValueError, TypeError):
        return None


def get_next_episode_number(folder_path: str, year: int) -> str:
    """Find the next sequential episode number for a season."""
    pattern = rf"S{year}E(\d+)"
    max_episode = 0

    for root, _, files in os.walk(folder_path):
        for file in files:
            if file.endswith(".strm"):
                match = re.search(pattern, file)
                if match:
                    episode_num = int(match.group(1))
                    max_episode = max(max_episode, episode_num)

    return f"{max_episode + 1:02d}"


def get_episode_number_from_date(
    upload_date: str,
    use_mmdd: bool = False,
    use_yyyymmdd: bool = False,
    folder_path: str = None
) -> str:
    """Generate an episode number from the upload date."""

    date_obj = parse_upload_date(upload_date)

    if not date_obj:
        return "01"

    if use_yyyymmdd:
        date_prefix = date_obj.strftime("%Y%m%d")
        pattern = re.compile(
            rf"S{date_obj.year}E{date_prefix}(\d+)"
        )

        max_suffix = 0

        if folder_path and os.path.exists(folder_path):
            for root, _, files in os.walk(folder_path):
                for file in files:
                    if file.endswith(".strm"):
                        match = pattern.search(file)
                        if match:
                            max_suffix = max(
                                max_suffix,
                                int(match.group(1))
                            )

        return f"{date_prefix}{max_suffix + 1}"

    if use_mmdd:
        date_prefix = date_obj.strftime("%m%d")
        
        max_suffix = 0

        if folder_path and os.path.exists(folder_path):
            for root, _, files in os.walk(folder_path):
                for file in files:
                    if file.endswith(".strm"):
                        match = pattern.search(file)
                        if match:
                            max_suffix = max(
                                max_suffix,
                                int(match.group(1))
                            )

        return f"{date_prefix}{max_suffix + 1}"

    return "01"


def format_episode_title(
    title: str,
    folder_path: str,
    upload_date: str = None,
    use_mmdd: bool = False,
    use_yyyymmdd: bool = False
) -> str:
    """Format a title with its season and episode prefix."""

    current_year = datetime.now().year
    date_obj = parse_upload_date(upload_date)

    year = date_obj.year if date_obj else current_year

    if use_yyyymmdd and date_obj:
        episode_number = get_episode_number_from_date(
            upload_date,
            use_yyyymmdd=True,
            folder_path=folder_path
        )

    elif use_mmdd and date_obj:
        episode_number = get_episode_number_from_date(
            upload_date,
            use_mmdd=True
        )

    else:
        episode_number = get_next_episode_number(
            folder_path,
            year
        )

    return f"S{year}E{episode_number} - {title}"

def extract_episode_number(formatted_title: str) -> str:
    """Extract episode number from formatted episode title."""
    match = re.match(r'^S\d+E(\d+)', formatted_title)

    if match:
        return match.group(1)

    return "01"
