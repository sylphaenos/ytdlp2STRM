import shlex
import os
import sys
import datetime
import schedule
from core import config as c
from utils.plugin_loader import available_plugins, enabled_plugins
from core import log as l
from flask_socketio import emit
from subprocess import Popen, PIPE, STDOUT


class Ui:
    # Shared by all instances
    cli_history = []
    max_history_lines = 1000
    is_running = False

    @property
    def general_settings(self):
        return c.Config(c.GENERAL_FILE).get_config()

    @general_settings.setter
    def general_settings(self, data):
        c.Config(c.GENERAL_FILE).save(data)

    @property
    def plugins(self):
        enabled = enabled_plugins()
        plugins = []
        for name in available_plugins():
            try:
                config = c.Config(c.plugin_config_file(name)).get_config()
                channels_file = config['channels_list_file']
                channels = c.Config(channels_file).get_channels()
            except Exception:
                # Config cannot be loaded: show the plugin with defaults
                config, channels_file, channels = {}, '', None
            plugins.append({
                'name': name,
                'path': c.plugin_dir(name),
                'channels_file': channels_file,
                'enabled': name in enabled,
                'config': config,
                'channels': channels,
            })
        return plugins

    def save_plugin_config(self, name, data):
        c.Config(c.plugin_config_file(name)).save(data)

    def save_plugin_channels(self, plugin, channels):
        """Save to the file the plugin reads (channels_list_file in its config)."""
        c.Config(plugin['channels_file']).save(channels)

    @property
    def crons(self):
        return c.Config(c.CRONS_FILE).get_config()

    @crons.setter
    def crons(self, data):
        c.Config(c.CRONS_FILE).save(data)

    def get_last_executions(self):
        """Last run of each plugin, read from the log ("CLI : Running <plugin> with ...")"""
        last_executions = {}
        if not os.path.exists(l.LOG_FILE):
            return last_executions

        try:
            with open(l.LOG_FILE, 'r', encoding='utf-8', errors='ignore') as file:
                lines = file.readlines()
            for line in reversed(lines):  # newest first
                if 'CLI : Running' not in line or 'with' not in line:
                    continue
                try:
                    log_time = datetime.datetime.fromisoformat(line.split(']')[0][1:])
                    plugin_name = line.split('Running ')[1].split(' with')[0].strip()
                except (ValueError, IndexError):
                    continue
                last_executions.setdefault(plugin_name, log_time)
        except Exception:
            pass
        return last_executions

    def get_next_executions(self):
        """Next run of each plugin, read from the scheduled cron jobs"""
        next_executions = {}
        for job in schedule.get_jobs():
            try:
                # The job's first argument is the cli command, like ['--media', 'youtube', ...]
                command_args = job.job_func.args[0]
                plugin_name = command_args[1]
            except (AttributeError, IndexError, TypeError):
                continue
            if plugin_name not in next_executions or job.next_run < next_executions[plugin_name]:
                next_executions[plugin_name] = job.next_run
        return next_executions

    def handle_output(self, output):
        output_text = output.strip()
        Ui.cli_history.append(output_text)
        Ui.cli_history = Ui.cli_history[-Ui.max_history_lines:]
        emit('command_output', output_text, broadcast=True)  # to all open pages

    def _finish(self):
        Ui.is_running = False
        emit('command_completed', {'data': 'Command completed'}, broadcast=True)

    def handle_command(self, command):
        Ui.is_running = True
        emit('execution_started', {}, broadcast=True)

        # Only accept "python [-u] cli.py <args>". We always run this same
        # Python with cli.py ("python" may not exist on Linux, see #106).
        secure_command = None
        try:
            parts = shlex.split(str(command))
        except ValueError:
            parts = []
        if parts and parts[0] in ('python', 'python3', 'py'):
            rest = parts[1:]
            if rest and rest[0] == '-u':
                rest = rest[1:]
            if rest and rest[0] == 'cli.py':
                secure_command = [sys.executable, '-u', 'cli.py'] + rest[1:]

        if not secure_command:
            self.handle_output('only python cli.py command can be executed from here.')
            self._finish()
            return

        try:
            # Errors go to the same output, so they show in the console
            process = Popen(secure_command, stdout=PIPE, stderr=STDOUT, text=True, encoding='utf-8')
            for output in process.stdout:  # send each line as it comes
                self.handle_output(output)
                l.log('ui', output)
            process.wait()
        except Exception as e:
            self.handle_output(f'Command failed: {e}')
        self._finish()
