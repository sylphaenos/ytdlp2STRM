"""Chapter images cut from a video's storyboard. Used by YouTube and Twitch.

The storyboard is the set of small previews shown on the seek bar. The video
itself is not downloaded. yt-dlp lists the storyboard in 'formats'
(format_note "storyboard"), in the metadata the scan loads anyway, so no extra
yt-dlp call is needed. Each fragment URL is one sheet: a grid of
rows x columns tiles. Tile n shows the video at about n / fps seconds.

Images are saved as <chapter number>.jpg (000.jpg, 001.jpg, ...).
"""
import io
import math
import os

from PIL import Image

from utils import polite
from utils.ytdlp_runner import pause_between_batches


def pick_storyboard(formats):
    """The storyboard with the biggest tiles, from yt-dlp 'formats'. None if there is none.
    Keeps only what is needed, so it is small enough to pass around."""
    boards = [
        fmt for fmt in (formats or [])
        if isinstance(fmt, dict)
        and fmt.get("format_note") == "storyboard"
        and all(fmt.get(key) for key in ("fragments", "rows", "columns", "width", "height", "fps"))
    ]
    if not boards:
        return None
    best = max(boards, key=lambda fmt: fmt["width"] * fmt["height"])
    return {
        "width": int(best["width"]),
        "height": int(best["height"]),
        "rows": int(best["rows"]),
        "columns": int(best["columns"]),
        "fps": float(best["fps"]),
        "sheets": [fragment.get("url") for fragment in best["fragments"]],
        "headers": best.get("http_headers") or {},
    }


def make_chapter_images(storyboard, chapters, duration, folder, op, global_key, log,
                        sleep_seconds=0.75, proxies=None, jpeg_quality=88):
    """Save one image per chapter in folder. Images that exist are kept.

    chapters: list of (start seconds, title, number).
    duration: video length in seconds (0 or None if unknown).
    log: function that takes one message.
    Each sheet is downloaded once. At the first failed download it stops:
    the missing images are made on a later scan.
    """
    tile_w, tile_h = storyboard["width"], storyboard["height"]
    columns = storyboard["columns"]
    fps = storyboard["fps"]
    tiles_per_sheet = storyboard["rows"] * columns
    sheet_urls = storyboard["sheets"]
    total_tiles = math.ceil(duration * fps) if duration else None

    # Only chapters inside the video
    chapters = [c for c in chapters if c[0] >= 0 and not (duration and c[0] >= duration)]
    sheets = {}  # sheet index -> image
    done = 0
    for start, _title, number in chapters:
        path = os.path.join(folder, f"{number:03d}.jpg")
        if os.path.isfile(path):
            done += 1
            continue

        # First tile at or after the chapter start, so it shows this chapter and not the one before.
        # (The small number stops float rounding from moving it one tile late.)
        tile = max(0, math.ceil(start * fps - 1e-6))
        if total_tiles:
            tile = min(tile, total_tiles - 1)
        sheet_index, tile_in_sheet = divmod(tile, tiles_per_sheet)
        if sheet_index >= len(sheet_urls):
            log(f"Chapter images: no storyboard sheet for chapter {number}")
            continue

        if sheet_index not in sheets:
            if sheets:
                pause_between_batches(sleep_seconds)  # be gentle: wait between sheet downloads
            sheet = _download_sheet(sheet_urls[sheet_index], op, global_key, storyboard["headers"], proxies)
            if sheet is None:
                log("Chapter images: storyboard download failed or cooling down, will try again later")
                break
            sheets[sheet_index] = sheet
        sheet = sheets[sheet_index]

        row, column = divmod(tile_in_sheet, columns)
        box = (column * tile_w, row * tile_h, (column + 1) * tile_w, (row + 1) * tile_h)
        if box[2] > sheet.width or box[3] > sheet.height:
            log(f"Chapter images: tile for chapter {number} is outside the sheet")
            continue
        os.makedirs(folder, exist_ok=True)
        _save_jpeg(sheet.crop(box), path, jpeg_quality)
        done += 1

    log(f"Chapter images: {done}/{len(chapters)} ready in {folder}")
    return done == len(chapters)


def _download_sheet(url, op, global_key, headers, proxies):
    """Download one sheet and return it as an RGB image, or None.
    polite_request waits and retries on 429/5xx, and starts a cooldown when the site asks."""
    if not url:
        return None
    kwargs = {"headers": headers or {"User-Agent": "Mozilla/5.0"}}
    if proxies:
        kwargs["proxies"] = proxies
    response = polite.polite_request("GET", url, op, timeout=30, global_key=global_key, **kwargs)
    if response is None or response.status_code != 200:
        return None
    try:
        with Image.open(io.BytesIO(response.content)) as image:
            return image.convert("RGB")
    except Exception:
        return None


def _save_jpeg(image, path, quality):
    """Write the image to a temp file, then rename it: no half-written JPEGs."""
    temp_path = f"{path}.tmp"
    try:
        image.save(temp_path, format="JPEG", quality=quality, optimize=True)
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)
