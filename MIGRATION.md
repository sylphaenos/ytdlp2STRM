# Migrating from upstream ytdlp2STRM

Stop the service or container, then:

1. **Move the plugin settings** from `plugins/<name>/` to `config/<name>/` (`config.json` and `channel_list.json` for `youtube` and `twitch`). Update `channels_list_file` to the new path, e.g. `./config/youtube/channel_list.json`.

2. **Add `ytdlp2strm_public_url`** to `config/config.json`: the address Jellyfin uses to reach ytdlp2STRM, e.g. `"http://192.168.1.10:5000"`. It replaces `DOCKER_PORT` and the URL built from `ytdlp2strm_host`. `ytdlp2strm_host` is now only the listen address. Keep the same address as before and existing `.strm` files keep working.

3. **Remove quotes from true/false values and numbers** in all config files. Quoted values are not supported.
   ```diff
   -    "jellyfin_integration" : "False",
   -    "videos_limit" : "10",
   +    "jellyfin_integration": false,
   +    "videos_limit": 10,
   ```

4. **Remove settings for removed features**:
   * Crunchyroll, TV3 and Telegram entries in `config/crons.json`.
   * These YouTube keys: `download_subtitles`, `convert_subtitles_to_srt`, `keep_vtt_subtitles`, `direct_prewarm_latest_per_channel`, `direct_prewarm_neighbors`.

   Windows is no longer supported.

5. **Use the current CLI options** in crons and scripts: `--media` and `--params` (not `--m`/`--p`), with modes `direct` and `bridge` (not `redirect`/`stream`).

6. **Reinstall**:
   * **Linux:** `pip install -r requirements.txt`. The file was `requierments.txt` upstream.
   * **Docker:** use this fork's `docker-compose.yml`, not the Docker Hub image. Container paths moved from `/opt/ytdlp2STRM` to `/app`.

New options are listed in the `.example.json` file next to each config.
