FROM python:3.12-slim

WORKDIR /opt/ytdlp2STRM

# Environment variables
ENV AM_I_IN_A_DOCKER_CONTAINER=Yes
# DOCKER_PORT is the HOST port. It is written into the .strm URLs, so it must
# match the host side of "-p <host>:5000". The app itself listens on 5000
# inside the container.
ENV DOCKER_PORT=5005
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Install system dependencies
RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# Copy requirements separately
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir --upgrade -r requirements.txt

# Copy application code LAST
COPY . .

EXPOSE 5000

# YouTube changes often and old yt-dlp versions stop working. Update yt-dlp on
# each start; if there is no network, start with the installed version.
CMD ["sh", "-c", "pip install --no-cache-dir --upgrade --quiet yt-dlp || true; exec python main.py"]
