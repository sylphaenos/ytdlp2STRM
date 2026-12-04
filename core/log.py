import datetime
import logging
import os
import sys
import threading

LOG_FILE = 'ytdlp2strm.log'
KEEP_DAYS = 2  # log lines older than this are removed

sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)


class _Format(logging.Formatter):
    """'[time] author : text'. The web console (author 'ui') shows the text only."""

    def format(self, record):
        text = record.getMessage().strip()
        if record.name == 'ui':
            return text
        return f'[{datetime.datetime.now()}] {record.name} : {text}'


_root = logging.getLogger()
_root.setLevel(logging.INFO)
for _handler in (logging.StreamHandler(sys.stdout), logging.FileHandler(LOG_FILE, encoding='utf-8')):
    _handler.setFormatter(_Format())
    _root.addHandler(_handler)

_cleanup_lock = threading.Lock()
_last_cleanup = None


def _cleanup():
    """Remove log lines older than KEEP_DAYS. Runs once a day (and at start)."""
    global _last_cleanup
    today = datetime.date.today()
    with _cleanup_lock:
        if _last_cleanup == today:
            return
        _last_cleanup = today
        if not os.path.exists(LOG_FILE):
            return
        cutoff = datetime.datetime.now() - datetime.timedelta(days=KEEP_DAYS)
        with open(LOG_FILE, 'r+', encoding='utf-8', errors='ignore') as file:
            lines = file.readlines()
            file.seek(0)
            file.truncate()
            for line in lines:
                try:
                    if datetime.datetime.fromisoformat(line.split(']')[0][1:]) > cutoff:
                        file.write(line)
                except ValueError:
                    continue  # not a log line with a date


def log(author, text):
    logging.getLogger(author).info(text)
    _cleanup()
