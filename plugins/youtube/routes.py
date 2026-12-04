from __main__ import app
from plugins.youtube.youtube import direct, bridge, download
from flask import request, Response
from utils.validate_id import is_valid_media_id


def _cors_preflight():
    response = Response()
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Methods'] = 'GET, OPTIONS'
    response.headers['Access-Control-Allow-Headers'] = 'Range, Content-Type'
    return response


def _valid(youtube_id):
    return is_valid_media_id(youtube_id, allow_leading_dash=True)


# Serve an HLS playlist of the video
@app.route("/youtube/direct/<youtube_id>", methods=['GET', 'OPTIONS'])
def youtube_direct(youtube_id):
    if request.method == 'OPTIONS':
        return _cors_preflight()
    if not _valid(youtube_id):
        return "Invalid id", 400
    return direct(youtube_id, request.remote_addr)


# Stream the video through this server
@app.route("/youtube/bridge/<youtube_id>")
def youtube_bridge(youtube_id):
    if not _valid(youtube_id):
        return "Invalid id", 400
    return bridge(youtube_id)


# Download the full video to temp/, then send it. Old files are removed by clean_old_videos.
@app.route("/youtube/download/<youtube_id>")
def youtube_download(youtube_id):
    if not _valid(youtube_id):
        return "Invalid id", 400
    return download(youtube_id)
