import os
import time
from core import config as c
from core import log as l

class Folders:
    ytdlp2strm_config = c.Config(c.GENERAL_FILE).get_config()

    keep_downloaded = 86400  # seconds to keep downloaded videos in temp/
    temp_aria2_ffmpeg_files = 600  # seconds to keep half-done download files
    if 'ytdlp2strm_temp_file_duration' in ytdlp2strm_config:
        keep_downloaded = int(ytdlp2strm_config['ytdlp2strm_temp_file_duration'])

    def make_clean_folder(self, folder_path, forceclean, config):
        if os.path.exists(folder_path):
            if forceclean or not c.get_bool(config, "ytdlp2strm_keep_old_strm", True):
                try:
                    file_list = os.listdir(folder_path)
                except Exception:
                    return

                for file_name in file_list:
                    file_path = os.path.join(folder_path, file_name)
                    if os.path.isfile(file_path):
                        try:
                            os.remove(file_path)
                            l.log("folder", f"Deleted file: {file_path}")
                        except Exception as e:
                            log_text = f"Failed to delete file: {file_path}. Error: {e}"
                            l.log("folder", log_text)
                log_text = f"Cleaned directory: {folder_path}"
                l.log("folder", log_text)
        else:
            os.makedirs(folder_path, exist_ok=True)
            log_text = f"Created directory: {folder_path}"
            l.log("folder", log_text)


    def write_file(self, file_path, content, keep_newlines=False, overwrite=False):
        """Write a file (UTF-8). Existing files are kept, except tvshow.nfo or when overwrite is set.
        .strm files must be one line, so newlines are removed unless keep_newlines is set."""
        try:
            if overwrite or not os.path.exists(file_path) or 'tvshow.nfo' in file_path:
                with open(file_path, "w", encoding="utf-8") as file:
                    file.write(content if keep_newlines else content.replace('\n', ''))
                l.log("folder", f"File created: {file_path}")
        except Exception as e:
            l.log("folder", f"Error writing file: {e}")

    def modified_date(self, path_to_file):
        stat = os.stat(path_to_file)
        return stat.st_mtime
    
    def clean_old_videos(self, stop_event):

        while not stop_event.is_set():
            try:
                time.sleep(5)
                path = os.getcwd()
                temp_path = os.path.join(path, 'temp')
                now = time.time()
                aria2_ffmpeg_files = ['.part', 'aria2', 'urls', '.temp', 'm4a', '.ytdl']

                for f in os.listdir(temp_path):
                    temp_file = os.path.join(temp_path, f)
                    if not f == "__init__.py":
                        if any(keyword in f for keyword in aria2_ffmpeg_files):
                            if os.path.isfile(temp_file) and self.modified_date(temp_file) < now - self.temp_aria2_ffmpeg_files:
                                log_text = (f"Removing old temporary file: {temp_file}")
                                l.log("folder", log_text)
                                os.remove(temp_file)
                        else:
                            if os.path.isfile(temp_file) and self.modified_date(temp_file) < now - self.keep_downloaded:
                                log_text = (f"Removing old video file: {temp_file}")
                                l.log("folder", log_text)
                                os.remove(temp_file)
            except Exception as e:
                log_text = (f"Error in clean_old_videos: {e}")
                l.log("folder", log_text)
                continue
        log_text = ("Exiting clean_old_videos thread.")
        l.log("folder", log_text)
