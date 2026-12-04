FROM python:3.12-slim

ENV AM_I_IN_A_DOCKER_CONTAINER=Yes \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/home/ytdlp2strm \
    XDG_CONFIG_HOME=/home/ytdlp2strm/.config \
    XDG_CACHE_HOME=/home/ytdlp2strm/.cache \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install system dependencies
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        ffmpeg \
        ca-certificates && \
    rm -rf /var/lib/apt/lists/*

# Home folder for yt-dlp (its cache). Not the app settings: those are in /app/config.
RUN mkdir -p /home/ytdlp2strm/.cache && \
    chmod 755 /home/ytdlp2strm

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir --upgrade -r requirements.txt

# Update yt-dlp on every build when there is a new release. Docker downloads this file on each
# build, and when it changes (a new release), the cache of the next step is not used.
ADD https://pypi.org/pypi/yt-dlp/json /tmp/yt-dlp-release.json
RUN pip install --no-cache-dir --upgrade yt-dlp

# Expose application port
EXPOSE 5000

CMD ["python", "main.py"]
