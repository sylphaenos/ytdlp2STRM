"""Pure functions for YouTube HLS master playlists (no network, no config)."""
import re
from urllib.parse import urljoin


def lang_matches(lang_a, lang_b):
    # Handle "en" vs "en-US" in either direction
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


def filter_manifest(m3u8_content, lang, max_height, log=None, youtube_id=None):
    """Keep one video variant and the audio track for `lang`.

    - lang: preferred audio language ("en", "en-US", ...). Empty = keep all tracks.
    - max_height: max video height, or None for the best quality.
    - log: optional function that takes one message.
    """
    log = log or (lambda message: None)
    lines = m3u8_content.splitlines()

    # Issue #110 / PR #115: YouTube auto-dubbed videos expose per-language
    # variants in the HLS manifest via YT-EXT-AUDIO-CONTENT-ID (e.g. "en-US.3").
    # When at least one stream declares a language, prefer streams matching the
    # configured `lang`; otherwise keep the pure highest-bandwidth logic.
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

    has_lang = bool(lang and lang.strip())
    sel_by_lang = has_lang and any(v['lang'] for v in variants)

    def quality_ok(v):
        return not max_height or not v['height'] or v['height'] <= max_height

    def lang_ok(v):
        return not sel_by_lang or (v['lang'] and lang_matches(lang, v['lang']))

    # Pick the highest bandwidth variant. If the filters reject everything
    # (e.g. the configured lang is not in the manifest), relax them step by
    # step so playback is not broken.
    best = None
    for check in (lambda v: lang_ok(v) and quality_ok(v), quality_ok, lambda v: True):
        candidates = [v for v in variants if check(v)]
        if candidates:
            best = max(candidates, key=lambda v: v['bandwidth'])
            break

    best_video_info = best['info'] if best else None
    best_video_url = best['url'] if best else None

    audio_group_match = audio_group_re.search(best_video_info) if best_video_info else None

    if audio_group_match:
        selected_audio_group = audio_group_match.group(1)

        # Preserve every audio rendition belonging to the selected
        # video variant's audio group.
        selected_media_lines = [
            line for line in media_lines
            if (
                group_id_re.search(line)
                and group_id_re.search(line).group(1) == selected_audio_group
            )
        ]
    else:
        # If no audio group is declared, preserve the original
        # media declarations instead of removing them.
        selected_media_lines = media_lines

    # Prefer the configured language as the default HLS audio rendition.
    if selected_media_lines and lang and lang.strip():
        matching_audio = []

        for idx, line in enumerate(selected_media_lines):
            language_match = media_lang_re.search(line)
            if language_match and lang_matches(lang, language_match.group(1)):
                matching_audio.append((idx, line))

        if not matching_audio:
            # No track in `lang`: use the original track
            matching_audio = [(i, l) for i, l in enumerate(selected_media_lines)
                              if re.search(r'\bNAME="[^"]*original', l, re.I)]

        if matching_audio:
            # Prefer the original audio rendition when available.
            preferred = next(
                (
                    item for item in matching_audio
                    if re.search(r'\bNAME="[^"]*original', item[1], re.I)
                ),
                matching_audio[0]
            )

            preferred_idx = preferred[0]
            updated_media = []

            for idx, line in enumerate(selected_media_lines):
                default_value = 'YES' if idx == preferred_idx else 'NO'

                if re.search(r'\bDEFAULT=', line):
                    line = re.sub(
                        r'\bDEFAULT=(YES|NO)',
                        f'DEFAULT={default_value}',
                        line,
                        count=1
                    )
                else:
                    line += f',DEFAULT={default_value}'

                if idx == preferred_idx and not re.search(r'\bAUTOSELECT=', line):
                    line += ',AUTOSELECT=YES'

                updated_media.append(line)

            #selected_media_lines = updated_media
            selected_media_lines = [updated_media[preferred_idx]]

            log(f"[direct-manifest] default audio: {preferred[1]}"
            )

    if youtube_id:
        selected_bandwidth = best['bandwidth'] if best else 0
        log(f"[direct-manifest] {youtube_id} selected_bandwidth={selected_bandwidth} media_lines={len(selected_media_lines)}/{len(media_lines)}")

    final_m3u8 = "#EXTM3U\n#EXT-X-INDEPENDENT-SEGMENTS\n"
    for media_line in selected_media_lines:
        final_m3u8 += f"{media_line}\n"

    if best_video_info and best_video_url:
        final_m3u8 += f"{best_video_info}\n{best_video_url}\n"

    return final_m3u8
