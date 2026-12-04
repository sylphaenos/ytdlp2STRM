import schedule
import time
from cli import main as main_cli
from core import config as c
from core import log as l
import threading
import re
from tzlocal import get_localzone
import pytz
import os

config_path = os.path.abspath(c.CRONS_FILE)
running_tasks = {}
running_tasks_lock = threading.Lock()

def load_crons():
    return c.Config(config_path).get_config()
    
class Cron(threading.Thread):
    def __init__(self, stop_event):
        super().__init__(daemon=True)
        self.stop_event = stop_event
        self.config_mtime = None
        self.schedule_lock = threading.RLock()
        self.running_tasks = running_tasks
        self.running_tasks_lock = running_tasks_lock

    def run(self):
        try:
            self.default_tz = get_localzone()
            self.schedule_tasks()
            self.watch_config()
        except Exception as e:
            l.log('cron', f"Cron thread stopped unexpectedly: {e}")

    def schedule_tasks(self):
        with self.schedule_lock:
            try:
                mtime = os.path.getmtime(config_path)
            except OSError:
                mtime = None
            if mtime is not None and mtime == self.config_mtime:
                return
            self.config_mtime = mtime  # a broken file is read again only after it changes

            try:
                crons = load_crons()
            except Exception as e:
                l.log('cron', f"Could not load crons configuration: {e}")
                return
            
            if not isinstance(crons, list):
                l.log('cron', "Invalid crons configuration format. Keeping current scheduled tasks.")
                return
            
            self.crons = crons
            l.log('cron', "Scheduling tasks according to the latest crons configuration.")

            # Replace all jobs with the ones in the file
            for job in schedule.get_jobs():
                schedule.cancel_job(job)

            for cron in self.crons:
                try:
                    if 'timezone' in cron and cron['timezone']:
                        try:
                            local_tz = pytz.timezone(cron['timezone'])
                        except pytz.UnknownTimeZoneError:
                            l.log('cron', f"Unknown timezone {cron['timezone']}, using default {self.default_tz}")
                            local_tz = self.default_tz
                    else:
                        local_tz = self.default_tz

                    local_tz_str = local_tz.zone if isinstance(local_tz, pytz.BaseTzInfo) else str(local_tz)

                    try:
                        qty = int(cron['qty']) if cron['qty'] else 1
                    except ValueError:
                        qty = 1
                        l.log('cron', f"Invalid qty for cron: {cron}, using default value 1.")

                    every_method = getattr(schedule.every(qty), cron['every'])

                    # start_task runs it in its own thread, so the scheduler is not blocked
                    task_to_do = lambda params=cron['do']: self.start_task(main_cli, params)

                    if cron['at']:
                        if re.match(r'^\d{2}:\d{2}$', cron['at']):
                            every_method.at(cron['at'], local_tz_str).do(task_to_do)
                            l.log('cron', f"Scheduled task {cron['do']} at {cron['at']} {local_tz_str}.")
                        else:
                            l.log('cron', f"Invalid time format {cron['at']} for cron: {cron}.")
                    else:
                        every_method.do(task_to_do)
                        l.log('cron', f"Scheduled task {cron['do']} every {qty} {cron['every']}.")
                except Exception as e:
                    l.log('cron', f"Could not schedule cron {cron}: {e}")

    def start_task(self, task_func, params):
        task_params = list(params)
        task_key = tuple(task_params)
        with self.running_tasks_lock:
            running_thread = self.running_tasks.get(task_key)
            if running_thread and running_thread.is_alive():
                l.log('cron', f"Skipping task {task_params}: previous execution is still running.")
                return
            thread = threading.Thread(target=self.run_task, args=(task_func, task_params, task_key), daemon=True)
            self.running_tasks[task_key] = thread
            thread.start()

    def run_task(self, task_func, params, task_key):
        started_at = time.monotonic()
        l.log('cron', f"Starting task {params}.")
        try:
            task_func(params)
        except Exception as e:
            l.log('cron', f"Error executing task {params}: {e}")
        finally:
            duration = int(time.monotonic() - started_at)
            l.log('cron', f"Finished task {params} in {duration} seconds.")
            with self.running_tasks_lock:
                if self.running_tasks.get(task_key) is threading.current_thread():
                    del self.running_tasks[task_key]

    def watch_config(self):
        """Run due tasks every second. Reload crons.json when the file changes."""
        l.log('cron', f"Watching {config_path} for changes.")
        checks = 0
        while not self.stop_event.is_set():
            try:
                checks += 1
                if checks % 5 == 0:
                    self.schedule_tasks()
                with self.schedule_lock:
                    schedule.run_pending()
            except Exception as e:
                l.log('cron', f"Error running pending cron tasks: {e}")
                self.stop_event.wait(5)
            self.stop_event.wait(1)
