import os
import re


def quality_height(video_quality):
    """Max height from a video_quality config value ("720p" -> 720), or None for best."""
    if not video_quality or video_quality in ("best", "0", "none", "default"):
        return None
    match = re.search(r'\d+', video_quality)
    return int(match.group(0)) if match else None


def format_selector(video_quality, default_selector='best'):
    max_height = quality_height(video_quality)
    if not max_height:
        return default_selector
    return f'bestvideo[height<={max_height}]+bestaudio/best[height<={max_height}]/best'


def find_strm_path_for_video_id(media_folder, video_id):
    """Return the path of the .strm file that references video_id, or None.
    Robust to unreadable/locked files."""
    if not os.path.isdir(media_folder):
        return None
    for root, dirs, files in os.walk(media_folder):
        for file in files:
            if file.endswith(".strm"):
                file_path = os.path.join(root, file)
                try:
                    with open(file_path, 'r', encoding='utf-8', errors='ignore') as strm_file:
                        if video_id in strm_file.read():
                            return file_path
                except Exception:
                    continue
    return None


def video_id_exists_in_content(media_folder, video_id):
    """True when a .strm file under media_folder references video_id."""
    return find_strm_path_for_video_id(media_folder, video_id) is not None


def read_strm_texts(folder):
    """Text of every .strm file under folder. Read once, then check many IDs in memory."""
    texts = []
    if not os.path.isdir(folder):
        return texts
    for root, dirs, files in os.walk(folder):
        for file in files:
            if file.endswith(".strm"):
                try:
                    with open(os.path.join(root, file), 'r', encoding='utf-8', errors='ignore') as strm_file:
                        texts.append(strm_file.read())
                except Exception:
                    continue
    return texts
