"""Find and load plugins. A plugin is a folder plugins/<name>/ with a <name>.py file.
Its settings are in config/<name>/. Enabled plugins are listed in config/plugins.json.
"""
import importlib
import os

from core import config as c


def available_plugins():
    return sorted(
        name for name in os.listdir('plugins')
        if os.path.isfile(os.path.join('plugins', name, f'{name}.py'))
    )


def enabled_plugins():
    names = c.Config(c.PLUGINS_FILE).get_config()
    return [name for name in available_plugins() if name in names]


def save_enabled_plugins(names):
    c.Config(c.PLUGINS_FILE).save([name for name in available_plugins() if name in names])


def load_plugin(name):
    """The plugin module (it has to_strm, direct, bridge). Only enabled plugins load."""
    if name not in enabled_plugins():
        raise ValueError(f'Plugin "{name}" is not enabled')
    return importlib.import_module(f'plugins.{name}.{name}')
