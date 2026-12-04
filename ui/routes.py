from __main__ import app
from flask import request, render_template, jsonify, Response, abort
from flask_socketio import SocketIO
import hmac
import logging
import os
import threading
import time
import subprocess
from ui.ui import Ui
from core import log as l
from utils.plugin_loader import save_enabled_plugins
from version import __version__ as APP_VERSION
_ui = Ui()
# No cors_allowed_origins="*": only pages from this server may open the socket.
# With "*", any website open in your browser could connect to it.
socketio = SocketIO(app, async_mode='threading', manage_session=False)
# The Restart button uses systemd. A container has no systemd and no sudo, so it is hidden there.
IN_DOCKER = bool(os.environ.get('AM_I_IN_A_DOCKER_CONTAINER'))
logging.getLogger('werkzeug').setLevel(logging.WARNING)

# Admin pages need Basic auth, but only when ytdlp2strm_web_username and
# ytdlp2strm_web_password are set in config/config.json. Streaming routes
# (/youtube, /twitch) stay open so Jellyfin/Emby/Kodi can play without a password.
_PROTECTED_PREFIXES = (
    '/general',
    '/plugin',     # covers /plugins and /plugin/<...>
    '/crons',
    '/log',
    '/restart_service',
)


def _get_web_credentials():
    try:
        cfg = _ui.general_settings or {}
    except Exception:
        return None, None
    return cfg.get('ytdlp2strm_web_username'), cfg.get('ytdlp2strm_web_password')


def _safe_equals(a, b):
    """Constant-time compare, so timing does not leak the password."""
    return hmac.compare_digest(str(a).encode('utf-8'), str(b).encode('utf-8'))


def _is_authorized():
    """True if no credentials are configured, or the request has valid ones."""
    user, pwd = _get_web_credentials()
    # No credentials set: everything is open
    if not user or not pwd:
        return True
    auth = request.authorization
    return bool(
        auth
        and _safe_equals(auth.username or '', user)
        and _safe_equals(auth.password or '', pwd)
    )


@app.before_request
def _require_admin_auth():
    path = request.path
    is_protected = path == '/' or any(path.startswith(p) for p in _PROTECTED_PREFIXES)
    if not is_protected:
        return None

    if _is_authorized():
        return None

    return Response(
        'Authentication required',
        401,
        {'WWW-Authenticate': 'Basic realm="ytdlp2STRM"'}
    )

@app.context_processor
def inject_app_version():
    """Make `app_version` available in every Jinja template."""
    return {'app_version': APP_VERSION, 'in_docker': IN_DOCKER}

# Home page
@app.route('/')
def index():
    crons = _ui.crons
    last_executions = _ui.get_last_executions()
    next_executions = _ui.get_next_executions()
    return render_template(
        'index.html',
        plugins=_ui.plugins,
        crons=crons,
        last_executions=last_executions,
        next_executions=next_executions
    )

def _typed_value(key, value, current):
    """A form value with the type of the value in the file (true/false, number or text)."""
    if isinstance(current, bool):
        return value.strip().lower() == 'true'
    if isinstance(current, (int, float)):
        try:
            number = float(value)
        except ValueError:
            abort(400, f'{key} must be a number')
        return int(number) if isinstance(current, int) and number.is_integer() else number
    return value


def _typed_form(form, current):
    """Form values as a dict, with the same types as in the file."""
    return {key: _typed_value(key, value, current.get(key)) for key, value in form.items()}


# General settings (config/config.json)
@app.route('/general', methods=['GET', 'POST'])
def general_settings():
    if request.method == 'POST':
        _ui.general_settings = _typed_form(request.form, _ui.general_settings)

    config_data = _ui.general_settings
    return render_template(
        'general_settings.html',
        config_data=config_data,
        result=bool(config_data),
        request=request.method
    )


# Enable or disable plugins (config/plugins.json). A restart is needed.
@app.route('/plugins', methods=['GET', 'POST'])
def plugins_settings():
    if request.method == 'POST':
        save_enabled_plugins(request.form.getlist('plugin'))

    return render_template(
        'plugins.html',
        result=True,
        plugins=_ui.plugins,
        request=request.method
    )


# Cron tasks (config/crons.json)
@app.route('/crons', methods=['GET', 'POST'])
def crons_settings():
    if request.method == 'POST':
        # One cron per form row
        rows = zip(
            request.form.getlist('every[]'),
            request.form.getlist('qty[]'),
            request.form.getlist('at[]'),
            request.form.getlist('timezone[]'),
            request.form.getlist('plugin[]'),
            request.form.getlist('param[]'),
        )
        _ui.crons = [
            {'every': every, 'qty': int(qty) if qty.strip().isdigit() else qty, 'at': at, 'timezone': timezone,
             'do': ['--media', plugin_name, '--params', param]}
            for every, qty, at, timezone, plugin_name, param in rows
        ]

    crons = _ui.crons
    return render_template(
        'crons.html',
        result=bool(crons),
        crons=crons,
        request=request.method
    )


def _find_plugin(name):
    """The plugin with this name, or a 404 page."""
    for plugin_data in _ui.plugins:
        if plugin_data['name'] == name:
            return plugin_data
    abort(404)


# Edit the settings of a plugin (config/<plugin>/config.json)
@app.route('/plugin/<plugin>', methods=['GET', 'POST'])
def plugin(plugin):
    selected_plugin = _find_plugin(plugin)
    result = False
    if request.method == 'POST':
        _ui.save_plugin_config(plugin, _typed_form(request.form, selected_plugin['config']))
        result = True
        selected_plugin = _find_plugin(plugin)

    return render_template(
        'plugin_settings.html',
        plugin=selected_plugin,
        result=result,
        request=request.method
    )


# Edit the channel list of a plugin
@app.route('/plugin/<plugin>/channels', methods=['GET', 'POST'])
def plugin_channels(plugin):
    selected_plugin = _find_plugin(plugin)
    result = False
    if request.method == 'POST':
        channels = request.form.getlist('channels')
        _ui.save_plugin_channels(selected_plugin, channels)
        result = bool(channels)
        selected_plugin = _find_plugin(plugin)

    return render_template(
        'plugin_channels.html',
        plugin=selected_plugin,
        result=result,
        request=request.method
    )


@app.route('/log')
def view_log():
    try:
        log_content = []
        with open(l.LOG_FILE, 'r', encoding='utf-8') as file:
            for line in file:
                # Color the time stamp: "[time] author : text"
                end_idx = line.find(']')
                if line.startswith('[') and end_idx != -1:
                    line = '[<span style="color:yellowgreen;">' + line[1:end_idx] + '</span>]' + line[end_idx+1:]
                log_content.append(line)
        return render_template('log.html', log_content=log_content)
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)})

@socketio.on('connect')
def handle_connect(auth=None):
    # The socket path (/socket.io) is not covered by before_request auth.
    # Returning False rejects the connection.
    if not _is_authorized():
        return False
    # Send the console history and the run state to the new page
    for line in Ui.cli_history:
        socketio.emit('command_output', line, to=request.sid)
    socketio.emit('execution_status', {'is_running': Ui.is_running}, to=request.sid)

@socketio.on('execute_command')
def handle_command(command):
    if not _is_authorized():
        return
    _ui.handle_command(command)

# Restart the systemd service (Linux). Not available in Docker.
@app.route('/restart_service', methods=['POST'])
def restart_service():
    if IN_DOCKER:
        return jsonify({'success': False, 'message': 'In Docker, restart the container instead.'})

    def run_restart():
        # Short wait so the JSON answer reaches the browser first
        time.sleep(2)
        subprocess.Popen(['sudo', 'systemctl', 'restart', 'ytdlp2strm.service'])

    threading.Thread(target=run_restart, daemon=True).start()
    return jsonify({
        'success': True,
        'message': 'Service restart started. It will be back in a few seconds.',
    })
