"""Helpers for the "nfo" mode: write the NFO again for videos that already have an STRM."""

import os
import re


def nfo_path_for(strm_path):
    return os.path.splitext(strm_path)[0] + ".nfo"


def read_nfo_tag(nfo_path, tag):
    """Text of the first <tag> in an NFO file, or "" when missing."""
    try:
        with open(nfo_path, "r", encoding="utf-8", errors="ignore") as fh:
            match = re.search(rf"<{tag}>(.*?)</{tag}>", fh.read(), re.S)
        return match.group(1).strip() if match else ""
    except Exception:
        return ""


def _nfo_age(strm_path):
    """Modification time of the NFO. A missing NFO counts as the oldest (0)."""
    try:
        return os.path.getmtime(nfo_path_for(strm_path))
    except OSError:
        return 0


def find_strm_items(folder, parse_strm):
    """(strm path, parse_strm(text)) for each .strm file under folder.

    parse_strm gets the STRM text and returns a value, or None to skip the file.
    Oldest NFO first: when a cooldown stops a run, the next run continues there.
    """
    items = []
    if not os.path.isdir(folder):
        return items
    for root, dirs, files in os.walk(folder):
        for file in files:
            if not file.endswith(".strm"):
                continue
            path = os.path.join(root, file)
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                    value = parse_strm(fh.read().strip())
            except Exception:
                continue
            if value:
                items.append((path, value))
    items.sort(key=lambda item: _nfo_age(item[0]))
    return items
