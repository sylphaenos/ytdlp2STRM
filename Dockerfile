FROM python:3.12-slim

WORKDIR /opt/ytdlp2STRM

ENV AM_I_IN_A_DOCKER_CONTAINER=Yes
# DOCKER_PORT is the HOST port. It is written into the .strm URLs.
ENV DOCKER_PORT=5005
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
# The container runs as a normal user (compose "user:"). That user cannot
# write to the image's Python packages, so updates go to $HOME/.local.
# $HOME is inside the bind-mounted repo folder, so updates persist.
ENV HOME=/opt/ytdlp2STRM/.home
# The updated yt-dlp command must come before the one in the image
ENV PATH=/opt/ytdlp2STRM/.home/.local/bin:$PATH

RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade -r requirements.txt

COPY . .

EXPOSE 5000

# Update yt-dlp on each start; if there is no network, use the installed version
CMD ["sh", "-c", "mkdir -p \"$HOME\" && pip install --user --no-cache-dir --upgrade --quiet yt-dlp || true; exec python main.py"]
