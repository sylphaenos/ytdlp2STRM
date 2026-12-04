import importlib
import os
import signal
import time
from threading import Thread, Event
from flask import Flask
app = Flask(__name__, template_folder='ui/html', static_folder='ui/static', static_url_path='')
from core import config as c
from utils.plugin_loader import enabled_plugins
from core import folders as f
from core import log as l
from core import cron as cron

stop_event = Event()


def run_flask_app(port, host):
    from ui.routes import socketio
    try:
        socketio.run(app, host=host, port=port, debug=False, use_reloader=False, allow_unsafe_werkzeug=True)
    except Exception as e:
        l.log("main", f"Exception in Flask app: {e}")
    l.log("main", "Flask app stopped.")


def signal_handler(sig, frame):
    l.log("main", "Signal received, stopping.")
    stop_event.set()
    exit(0)


if __name__ == "__main__":
    ytdlp2strm_config = c.Config(c.GENERAL_FILE).get_config()

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    # Routes import `app` from this file, so load them after `app` exists
    import ui.routes
    for name in enabled_plugins():
        importlib.import_module(f'plugins.{name}.routes')

    crons = cron.Cron(stop_event)
    crons.start()
    l.log("main", " * Crons thread started")

    Thread(target=f.Folders().clean_old_videos, args=(stop_event,), daemon=True).start()
    l.log("main", " * Clean old videos thread started")

    # 127.0.0.1 keeps the UI off the network. In Docker, listen on all addresses:
    # Docker's port mapping decides who can connect.
    host = ytdlp2strm_config.get('ytdlp2strm_host', '127.0.0.1')
    if os.environ.get('AM_I_IN_A_DOCKER_CONTAINER'):
        host = '0.0.0.0'
    Thread(target=run_flask_app, args=(int(ytdlp2strm_config['ytdlp2strm_port']), host), daemon=True).start()
    l.log("main", " * Flask thread started")

    # Keep the main thread alive. Restart the crons thread if it stops.
    while not stop_event.is_set():
        if not crons.is_alive():
            l.log("main", "Crons thread is not alive. Restarting it.")
            crons = cron.Cron(stop_event)
            crons.start()
        time.sleep(1)

    l.log("main", "Exiting main.")
