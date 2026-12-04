"""Pure functions for YouTube HLS master playlists (no network, no config)."""
import re
from urllib.parse import urljoin


def lang_matches(lang_a, lang_b):
    # "en" matches "en-US", and the other way round
    return lang_a.startswith(lang_b) or lang_b.startswith(lang_a)


def get_stream_inf_height(info):
    match = re.search(r'\bRESOLUTION=\d+x(\d+)', info)
    return int(match.group(1)) if match else None


def make_master_playlist_absolute(m3u8_content, manifest_url):
    """Resolve relative audio and video URLs against YouTube's master manifest."""
    absolute_lines = []
    uri_re = re.compile(r'URI="([^"]+)"')

    for line in m3u8_content.splitlines():
        stripped = line.strip()

        if not stripped:
            absolute_lines.append(line)
        elif stripped.startswith("#"):
            def replace_uri(match):
                uri = match.group(1)
                if uri.startswith("/youtube/"):
                    return f'URI="{uri}"'
                if uri.startswith(("http://", "https://")):
                    return f'URI="{uri}"'
                return f'URI="{urljoin(manifest_url, uri)}"'

            absolute_lines.append(uri_re.sub(replace_uri, line))
        else:
            absolute_lines.append(urljoin(manifest_url, stripped))

    return "\n".join(absolute_lines) + "\n"


def make_media_playlist_absolute(m3u8_content, playlist_url):
    absolute_lines = []
    uri_re = re.compile(r'URI="([^"]+)"')
    for line in m3u8_content.splitlines():
        stripped = line.strip()
        if not stripped:
            absolute_lines.append(line)
        elif stripped.startswith("#"):
            absolute_lines.append(uri_re.sub(lambda m: f'URI="{urljoin(playlist_url, m.group(1))}"', line))
        else:
            absolute_lines.append(urljoin(playlist_url, stripped))
    return "\n".join(absolute_lines) + "\n"


def _best_variant(variants, pred):
    candidates = [v for v in variants if pred(v)]
    return max(candidates, key=lambda v: v['bandwidth']) if candidates else None


def filter_manifest(m3u8_content, lang, max_height, log=None, youtube_id=None):
    """Keep one video variant and its audio rendition for `lang`.

    - lang: preferred audio language ("en", "en-US", ...). Empty = keep all tracks.
    - max_height: max video height, or None for the best quality.
    - log: optional function that takes one message.

    Variant details (CODECS, RESOLUTION, ...) are kept as they are, so players
    can decide correctly if they can play it directly.
    """
    log = log or (lambda message: None)
    lines = m3u8_content.splitlines()

    # Dubbed videos have one variant per language, marked with
    # YT-EXT-AUDIO-CONTENT-ID (e.g. "en-US.3"). If any variant has a language,
    # prefer `lang`. Otherwise just take the highest bandwidth (#110).
    yt_audio_lang_re = re.compile(r'YT-EXT-AUDIO-CONTENT-ID="([^."]+)')
    audio_group_re = re.compile(r'\bAUDIO="([^"]+)"')
    group_id_re = re.compile(r'\bGROUP-ID="([^"]+)"')
    media_lang_re = re.compile(r'\bLANGUAGE="([^"]+)"')

    variants = []
    media_lines = []
    for i, line in enumerate(lines):
        if line.startswith("#EXT-X-STREAM-INF:") and i + 1 < len(lines):
            try:
                bandwidth = int(line.split("BANDWIDTH=")[1].split(",")[0])
            except Exception:
                bandwidth = 0
            lang_match = yt_audio_lang_re.search(line)
            variants.append({
                'info': line,
                'url': lines[i + 1],
                'bandwidth': bandwidth,
                'lang': lang_match.group(1) if lang_match else None,
                'height': get_stream_inf_height(line),
            })
        elif line.startswith("#EXT-X-MEDIA:"):
            media_lines.append(line)

    if not variants:
        # Audio only, or YouTube changed the format: return it unchanged
        log("[direct-manifest] no #EXT-X-STREAM-INF in manifest; returning original")
        return m3u8_content.rstrip("\n") + "\n"

    has_lang = bool(lang and lang.strip())
    sel_by_lang = has_lang and any(v['lang'] for v in variants)

    def quality_ok(v):
        return not max_height or not v['height'] or v['height'] <= max_height

    def lang_ok(v):
        return not sel_by_lang or (v['lang'] and lang_matches(lang, v['lang']))

    # Best variant that matches language and quality. Then quality only
    # (a quality limit matters more), then anything.
    best = _best_variant(variants, lambda v: lang_ok(v) and quality_ok(v))
    if best is None:
        best = _best_variant(variants, quality_ok)
    if best is None:
        best = _best_variant(variants, lambda v: True)

    best_video_info = best['info'] if best else None
    best_video_url = best['url'] if best else None

    audio_group_match = audio_group_re.search(best_video_info) if best_video_info else None

    if audio_group_match:
        selected_audio_group = audio_group_match.group(1)

        # Keep the audio tracks of the chosen variant's audio group
        selected_media_lines = [
            line for line in media_lines
            if (
                group_id_re.search(line)
                and group_id_re.search(line).group(1) == selected_audio_group
            )
        ]
    else:
        # No audio group: keep all audio tracks
        selected_media_lines = media_lines

    # Choose the default audio track (the original one if there is a choice)
    preferred_idx = None
    if selected_media_lines and has_lang:
        matching = [
            i for i, line in enumerate(selected_media_lines)
            if (m := media_lang_re.search(line)) and lang_matches(lang, m.group(1))
        ]
        if not matching:
            # No track in `lang`: use the original track(s)
            matching = [
                i for i, line in enumerate(selected_media_lines)
                if re.search(r'\bNAME="[^"]*original', line, re.I)
            ]
        if matching:
            preferred_idx = next(
                (i for i in matching
                 if re.search(r'\bNAME="[^"]*original', selected_media_lines[i], re.I)),
                matching[0],
            )
            log(f"[direct-manifest] default audio: {selected_media_lines[preferred_idx]}")

    if preferred_idx is not None:
        # Keep only the chosen track, marked as default
        chosen = selected_media_lines[preferred_idx]
        if re.search(r'\bDEFAULT=', chosen):
            chosen = re.sub(r'\bDEFAULT=(YES|NO)', 'DEFAULT=YES', chosen, count=1)
        else:
            chosen += ',DEFAULT=YES'
        if not re.search(r'\bAUTOSELECT=', chosen):
            chosen += ',AUTOSELECT=YES'
        selected_media_lines = [chosen]

    if youtube_id:
        selected_bandwidth = best['bandwidth'] if best else 0
        log(f"[direct-manifest] {youtube_id} selected_bandwidth={selected_bandwidth} media_lines={len(selected_media_lines)}/{len(media_lines)}")

    final_lines = ["#EXTM3U", "#EXT-X-INDEPENDENT-SEGMENTS"]
    final_lines.extend(selected_media_lines)

    if best_video_info and best_video_url:
        if not selected_media_lines and audio_group_re.search(best_video_info):
            # The variant names an audio group we removed: drop that name
            best_video_info = re.sub(r',?\bAUDIO="[^"]*"', '', best_video_info)
            best_video_info = re.sub(r',{2,}', ',', best_video_info)
            best_video_info = best_video_info.replace(':,', ':').rstrip(',')
            log("[direct-manifest] stripped dangling AUDIO reference")
        final_lines.append(best_video_info)
        final_lines.append(best_video_url)

    return "\n".join(final_lines) + "\n"

