from __main__ import app
from plugins.twitch.twitch import direct, bridge
from flask import request, Response
from utils.validate_id import is_valid_media_id


# Serve an HLS playlist that points to the Twitch stream
@app.route("/twitch/direct/<twitch_id>", methods=['GET', 'OPTIONS'])
def twitch_direct(twitch_id):
    if request.method == 'OPTIONS':  # CORS preflight
        response = Response()
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Allow-Methods'] = 'GET, OPTIONS'
        response.headers['Access-Control-Allow-Headers'] = 'Range, Content-Type'
        return response
    if not is_valid_media_id(twitch_id):
        return "Invalid id", 400
    return direct(twitch_id, request.remote_addr)


# Stream the video through this server
@app.route("/twitch/bridge/<twitch_id>")
def twitch_bridge(twitch_id):
    if not is_valid_media_id(twitch_id):
        return "Invalid id", 400
    return bridge(twitch_id)
