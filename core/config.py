import json
import os
import shutil

from core import log as l

# All settings files live in this folder
CONFIG_DIR = './config'
GENERAL_FILE = f'{CONFIG_DIR}/config.json'
CRONS_FILE = f'{CONFIG_DIR}/crons.json'
PLUGINS_FILE = f'{CONFIG_DIR}/plugins.json'


def plugin_dir(name):
    """Folder with the settings of one plugin, for example ./config/youtube"""
    return f'{CONFIG_DIR}/{name}'


def plugin_config_file(name):
    return f'{plugin_dir(name)}/config.json'


def server_url(general_config):
    """Address of this server as Jellyfin/Emby reach it. It is written into every .strm file."""
    url = str(general_config.get('ytdlp2strm_public_url', '')).strip().rstrip('/')
    if not url:
        raise ValueError('Set ytdlp2strm_public_url in config/config.json, for example "http://192.168.1.10:5000"')
    return url


def get_bool(config, key, default=False):
    """A true/false setting. It must be a JSON boolean: the string "False" is not accepted."""
    value = config.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f'Config key "{key}" must be true or false (without quotes), found: {value!r}')
    return value


class Config:
    def __init__(self, config_file):
        self.config_file = config_file

    def get_config(self):
        """Read the JSON file. If it does not exist, copy it from <name>.example.json.
        Returns [] when there is no file and no example."""
        if not os.path.exists(self.config_file):
            example_file = os.path.splitext(self.config_file)[0] + ".example.json"
            if not os.path.exists(example_file):
                l.log("config", f"No {self.config_file} or example file found. Returning empty config.")
                return []
            l.log("config", f"No {self.config_file} detected, building a copy from {example_file}. Please check it.")
            shutil.copyfile(example_file, self.config_file)

        with open(self.config_file, "r") as file:
            return json.load(file)

    def save(self, data):
        with open(self.config_file, "w") as file:
            json.dump(data, file, indent=4)

    # The channel list is read the same way (a JSON file with an example copy)
    get_channels = get_config
