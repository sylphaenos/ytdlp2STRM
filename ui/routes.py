from __main__ import app
from flask import request, render_template, session, send_from_directory, jsonify, Response
from flask_socketio import SocketIO
import json
import hmac
import logging
import os
import re
import platform
import subprocess
from clases.worker import worker as w
from ui.ui import Ui
from version import __version__ as APP_VERSION
_ui = Ui()
# No cors_allowed_origins="*": only pages from this same server may open the
# socket. With "*", any website open in your browser could connect to it.
socketio = SocketIO(app, async_mode='threading', manage_session=False)
logging.getLogger('werkzeug').setLevel(logging.WARNING)

# Rutas de administracion que permiten escribir codigo/config o ejecutar
# acciones sensibles. Se protegen con autenticacion Basic SOLO si se han
# configurado credenciales (ytdlp2strm_web_username / ytdlp2strm_web_password)
# en config.json. Las rutas de streaming de los plugins (/youtube, /twitch...)
# quedan abiertas para que los reproductores (Jellyfin/Emby/Kodi) sigan
# funcionando sin credenciales.
_PROTECTED_PREFIXES = (
    '/general',
    '/plugin',     # cubre /plugins y /plugin/<...>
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
    # Sin credenciales configuradas -> se mantiene el comportamiento actual.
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
    return {'app_version': APP_VERSION}

# Ruta principal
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

# Ruta para las opciones generales
@app.route('/general', methods=['GET', 'POST'])
def general_settings():
    
    result = False
    if request.method == 'POST':
        # Obtener los valores del formulario
        config_data = {}
        for key, value in request.form.items():
            config_data[key] = value

        _ui.general_settings = config_data

    config_data = _ui.general_settings
    if config_data:
        result = True

    return render_template(
        'general_settings.html', 
        config_data=config_data, 
        result=result, 
        request=request.method
    )

# Lines allowed in config/plugins.py. This file is imported as Python code,
# so free text here would let anyone with access run code on the server.
_PLUGIN_LINE_RE = re.compile(
    r'^\s*(#\s*)?(import experiments\.experiments'
    r'|from plugins\.([A-Za-z0-9_]+) import ([A-Za-z0-9_]+))\s*$'
)


def _is_valid_plugin_line(line):
    if not line.strip():
        return True
    match = _PLUGIN_LINE_RE.match(line)
    if not match:
        return False
    module, name = match.group(3), match.group(4)
    if module is None:
        return True  # import experiments.experiments
    return module == name and os.path.isdir(os.path.join('plugins', module))


# Ruta para la edición de plugins
@app.route('/plugins', methods=['GET', 'POST'])
def plugin_py_settings():
    result = False
    if request.method == 'POST':
        # Obtener el código de plugins desde el formulario
        plugin_code = request.form.getlist('plugin_field')
        invalid = [line for line in plugin_code if not _is_valid_plugin_line(line)]
        if invalid:
            return Response(
                'Invalid plugin line(s). Only "from plugins.<name> import <name>" '
                '(optionally commented with #) is allowed:\n' + '\n'.join(invalid),
                400,
                mimetype='text/plain'
            )
        # Guardar el código en el archivo de plugins
        _ui.plugins_py = '\n'.join(plugin_code)
        

    plugin_code = _ui.plugins_py.splitlines()

    if plugin_code:
        result = True

    return render_template(
        'plugin_py_settings.html', 
        result=result,
        plugin_code=plugin_code, 
        request=request.method
    )

# Ruta para la edición de plugins
@app.route('/crons', methods=['GET', 'POST'])
def crons_settings():
    result = False
    if request.method == 'POST':
        # Obtener el código de plugins desde el formulario
        headers = ('every', 'qty', 'at', 'timezone', 'plugin', 'param')
        values = (
            request.form.getlist('every[]'),
            request.form.getlist('qty[]'),
            request.form.getlist('at[]'),
            request.form.getlist('timezone[]'),
            request.form.getlist('plugin[]'),
            request.form.getlist('param[]'),
        )
        crons = [{} for i in range(len(values[0]))]
        for x,i in enumerate(values):
            for _x,_i in enumerate(i):
                if not headers[x] == 'plugin' and not headers[x] == 'param':
                    crons[_x][headers[x]] = _i
                elif headers[x] == 'plugin':
                    crons[_x]['do'] = ['--media', _i]
                elif headers[x] == 'param':
                    crons[_x]['do'].append('--param')
                    crons[_x]['do'].append(_i)

        # Guardar el código en el archivo de plugins
        _ui.crons = json.dumps(crons)

    crons = _ui.crons
    if crons:
        result = True

    return render_template(
        'crons.html', 
        result=result,
        crons=crons, 
        request=request.method
    )

# Ruta para editar config y channels un plugin
@app.route('/plugin/<plugin>', methods=['GET', 'POST'])
def plugin(plugin):
    plugins = _ui.plugins
    selected_plugin = list(filter(lambda p: p['name'] == plugin, plugins))
    result = False
    if request.method == 'POST':
        # Obtener los valores del formulario
        config_data = {}
        config_data['config_file'] = '{}/{}/{}'.format(
            './plugins',
            selected_plugin[0]['name'],
            'config.json'
        )
        for key, value in request.form.items():
            config_data[key] = value
        
        _ui.plugins = config_data

        if config_data:
            result = True

        plugins = _ui.plugins
        selected_plugin = list(filter(lambda p: p['name'] == plugin, plugins))
        
    return render_template(
        'plugin_settings.html',
        plugin=selected_plugin[0],
        result=result,
        request=request.method
    )

# Ruta para editar config y channels un plugin
@app.route('/plugin/<plugin>/channels', methods=['GET', 'POST'])
def plugin_channels(plugin):
    result=False
    plugins = _ui.plugins

    selected_plugin = list(filter(lambda p: p['name'] == plugin, plugins))

    if request.method == 'POST':
        # Obtener los valores del formulario
        config_data = {}
        config_data['config_file'] = '{}/{}/{}'.format(
            './plugins',
            selected_plugin[0]['name'],
            'channel_list.json'
        )
        config_data['channels'] = request.form.getlist('channels')
        _ui.plugins = config_data

        if config_data['channels']:
            result = True

        plugins = _ui.plugins
        selected_plugin = list(filter(lambda p: p['name'] == plugin, plugins))

    return render_template(
        'plugin_channels.html',
        plugin=selected_plugin[0],
        result=result,
        request=request.method
    )

@app.route('/log')
def view_log():
    log_file = 'ytdlp2strm.log'
    try:
        log_content = []
        with open(log_file, 'r', encoding='utf-8') as file:
            for line in file:
                # Si la línea empieza con '[', formatear el texto dentro de los primeros corchetes
                if line.startswith('['):
                    end_idx = line.find(']')
                    if end_idx != -1:
                        formatted_line = '[<span style="color:yellowgreen;">' + line[1:end_idx] + '</span>]' + line[end_idx+1:]
                    else:
                        formatted_line = line  # Si no hay un cierre de corchete, deja la línea como está
                else:
                    formatted_line = line
                # Añadir un <br/> al final de cada línea
                log_content.append(formatted_line)
        return render_template('log.html', log_content=log_content)
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)})

@socketio.on('connect')
def handle_connect(auth=None):
    # The socket path (/socket.io) is not covered by before_request auth.
    # Returning False rejects the connection.
    if not _is_authorized():
        return False
    # Enviar el historial del CLI al cliente que se acaba de conectar
    from ui.ui import Ui
    for line in Ui.cli_history:
        socketio.emit('command_output', line, to=request.sid)
    # Enviar el estado de ejecución actual
    socketio.emit('execution_status', {'is_running': Ui.is_running}, to=request.sid)

@socketio.on('execute_command')
def handle_command(command):
    if not _is_authorized():
        return
    _ui.handle_command(command)

# Ruta para reiniciar el servicio ytdlp2STRM
@app.route('/restart_service', methods=['POST'])
def restart_service():
    """
    Reinicia el servicio ytdlp2STRM según el sistema operativo:
    - Windows: Reinicia la tarea programada 'ytdlp2STRM' de forma asíncrona
    - Linux: Reinicia el servicio systemd 'ytdlp2strm.service' de forma asíncrona
    """
    try:
        os_type = platform.system()
        
        def run_restart():
            # Pequeña espera para asegurar que la respuesta JSON llegue al cliente
            time.sleep(2)
            if os_type == 'Windows':
                # Comando para reiniciar la tarea en Windows
                cmd = 'schtasks /End /TN "ytdlp2STRM" && schtasks /Run /TN "ytdlp2STRM"'
                subprocess.Popen(
                    cmd,
                    shell=True,
                    creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
                )
            elif os_type == 'Linux':
                # Comando para reiniciar el servicio en Linux
                subprocess.Popen(['sudo', 'systemctl', 'restart', 'ytdlp2strm.service'])

        # Ejecutar el reinicio en un hilo separado para no bloquear la respuesta
        import threading
        import time
        threading.Thread(target=run_restart, daemon=True).start()

        return jsonify({
            'success': True,
            'message': f'Reinicio del servicio iniciado ({os_type}). El sistema estará disponible en unos segundos.',
            'os': os_type
        })
            
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error al intentar iniciar el reinicio: {str(e)}'
        }), 500