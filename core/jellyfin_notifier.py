"""Ask Jellyfin or Emby to scan one library when new videos are added."""

import requests
from core import config as c
from core import log as l

class JellyfinNotifier:
    def __init__(self, config):
        """config: plugin settings with jellyfin_integration, jellyfin_base_url,
        jellyfin_api_key and jellyfin_library_name."""
        self.enabled = c.get_bool(config, 'jellyfin_integration')
        
        self.base_url = config.get('jellyfin_base_url', '').rstrip('/')
        self.api_key = config.get('jellyfin_api_key', '')
        self.library_name = config.get('jellyfin_library_name', '')
        self.server_type = 'jellyfin'  # or 'emby'

        if self.enabled:
            if not self.base_url:
                l.log("jellyfin_notifier", "Warning: jellyfin_integration enabled but jellyfin_base_url is empty")
                self.enabled = False
            elif not self.api_key:
                l.log("jellyfin_notifier", "Warning: jellyfin_integration enabled but jellyfin_api_key is empty")
                self.enabled = False
            elif not self.library_name:
                l.log("jellyfin_notifier", "Warning: jellyfin_integration enabled but jellyfin_library_name is empty")
                self.enabled = False
            else:
                if 'emby' in self.base_url.lower():
                    self.server_type = 'emby'
                l.log("jellyfin_notifier", f"{self.server_type.capitalize()} integration enabled for library: {self.library_name}")
    
    def get_library_id(self):
        """The ItemId of the configured library (for example "12345"), or None."""
        if not self.enabled:
            return None

        try:
            url = f"{self.base_url}/Library/VirtualFolders"
            headers = {
                'X-Emby-Token': self.api_key
            }

            response = requests.get(url, headers=headers, timeout=10)
            response.raise_for_status()

            libraries = response.json()

            for library in libraries:
                if library.get('Name', '').lower() == self.library_name.lower():
                    item_id = library.get('ItemId')
                    if item_id:
                        return item_id
                    l.log(
                        "jellyfin_notifier",
                        f"Library '{self.library_name}' has no ItemId, cannot refresh",
                    )
                    return None

            l.log("jellyfin_notifier", f"Library '{self.library_name}' not found in Emby/Jellyfin")
            return None

        except requests.exceptions.RequestException as e:
            l.log("jellyfin_notifier", f"Error getting library ID: {e}")
            return None
        except Exception as e:
            l.log("jellyfin_notifier", f"Unexpected error getting library ID: {e}")
            return None

    def scan_library(self):
        """Refresh only the configured library. Returns True if the refresh started.

        Never scan the whole server: a full scan from every cron run can stop the
        server's own library scan from finishing. If the library is not found, do nothing.
        """
        if not self.enabled:
            return False

        try:
            library_id = self.get_library_id()

            if not library_id:
                l.log(
                    "jellyfin_notifier",
                    f"Library '{self.library_name}' not found, skipping refresh "
                    f"(no full-scan fallback to avoid stalling other libraries)",
                )
                return False

            url = f"{self.base_url}/Items/{library_id}/Refresh"
            headers = {
                'X-Emby-Token': self.api_key,
            }
            # Lightest refresh: find new files, do not reload metadata or images
            params = {
                'Recursive': 'true',
                'MetadataRefreshMode': 'Default',
                'ImageRefreshMode': 'None',
                'ReplaceAllMetadata': 'false',
                'ReplaceAllImages': 'false',
            }

            response = requests.post(url, headers=headers, params=params, timeout=10)
            response.raise_for_status()

            l.log(
                "jellyfin_notifier",
                f"Library refresh triggered for '{self.library_name}' (ItemId={library_id})",
            )
            return True

        except requests.exceptions.RequestException as e:
            l.log("jellyfin_notifier", f"Error triggering library scan: {e}")
            return False
        except Exception as e:
            l.log("jellyfin_notifier", f"Unexpected error triggering library scan: {e}")
            return False
    
    def notify_new_content(self, content_path=None):
        """Scan the library. content_path is only written to the log."""
        if not self.enabled:
            return False
        
        if content_path:
            l.log("jellyfin_notifier", f"New content added: {content_path}")
        
        return self.scan_library()

