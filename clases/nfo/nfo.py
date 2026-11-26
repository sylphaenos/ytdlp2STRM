
import os
import requests
import html
from PIL import Image
from io import BytesIO
from clases.folders import folders as f
from clases.log import log as l


class nfo:
    def __init__(self, nfo_type, nfo_path, nfo_data):
        self.nfo_type = nfo_type
        self.nfo_path = nfo_path
        self.nfo_data = nfo_data

    @staticmethod
    def xml_escape(value):
        if value is None:
            return ""
        return html.escape(str(value), quote=True)

    @staticmethod
    def cdata_escape(value):
        if value is None:
            return ""
        return str(value).replace("]]>", "]]]]><![CDATA[>")

    def make_nfo(self):
        if self.nfo_type == "tvshow":
            template = self.tvshow_template
            nfo_filename = "tvshow.nfo"

        elif self.nfo_type == "movie":
            template = self.movie_template
            nfo_filename = f"{self.nfo_data['item_name']}.nfo"

        elif self.nfo_type == "episode":
            template = self.episode_template
            nfo_filename = f"{self.nfo_data['item_name']}.nfo"

        else:
            l.log("nfo", "Invalid NFO type.")
            return

        l.log("nfo", "Creating NFO file...")

        defaults = {
            "runtime": "",
            "duration_seconds": "",
            "originaltitle": "",
            "aired": "",
            "dateadded": "",
            "studio": "",
            "uniqueid": "",
            "uniqueid_type": "twitch",
            "genre": "",
            "status": "",
            "channel": "",
            "year": "",
            "season": "",
            "episode": "",
            "upload_date": "",
            "plot": "",
            "preview": "",
            "poster": "",
            "landscape": "",
            "title": "",
        }

        nfo_data = {**defaults, **self.nfo_data}

        # Escape normal XML fields.
        for key, value in nfo_data.items():
            if key != "plot":
                nfo_data[key] = self.xml_escape(value)

        # CDATA must not be XML-escaped.
        nfo_data["plot"] = self.cdata_escape(
            self.nfo_data.get("plot", "")
        )

        nfo_content = template.format(**nfo_data)

        f.folders().write_file_spaces(
            f"{self.nfo_path}/{nfo_filename}",
            nfo_content
        )

        self.download_images(nfo_filename)

    def download_images(self, nfo_filename):
        try:
            if self.nfo_type == "tvshow":
                self.download_image(
                    self.nfo_data.get("poster", ""),
                    f"{self.nfo_path}/poster.png"
                )

                self.download_image(
                    self.nfo_data.get("landscape", ""),
                    f"{self.nfo_path}/banner.png"
                )

                self.download_image(
                    self.nfo_data.get("landscape", ""),
                    f"{self.nfo_path}/backdrop.png"
                )

            elif self.nfo_type == "episode":
                image_url = self.nfo_data.get("preview", "")

                self.download_image(
                    image_url,
                    f"{self.nfo_path}/{nfo_filename.replace('.nfo', '')}.png"
                )

        except Exception as e:
            l.log("nfo", f"Image processing error: {e}")

    def download_image(self, url, path):
        if os.path.isfile(path):
            l.log(
                "nfo",
                f"Skipping image download - already exists: {path}"
            )
            return

        if not url or str(url).strip() in ("", "None", "unknown"):
            l.log(
                "nfo",
                f"Skipping image download - no valid URL: {path}"
            )
            return

        try:
            l.log("nfo", f"Attempting to download image from: {url}")

            response = requests.get(url, timeout=10)
            response.raise_for_status()

            image = Image.open(BytesIO(response.content))
            image.save(path, "PNG")

            l.log("nfo", f"Image downloaded successfully: {path}")

        except requests.RequestException as e:
            l.log("nfo", f"Image download failed: {e}")

        except Exception as e:
            l.log("nfo", f"Image conversion failed: {e}")

    tvshow_template = """<?xml version="1.0" encoding="UTF-8"?>
<tvshow>
    <title>{title}</title>
    <originaltitle>{originaltitle}</originaltitle>
    <plot><![CDATA[{plot}]]></plot>
    <thumb aspect="landscape" preview="{landscape}">{landscape}</thumb>
    <thumb aspect="poster" preview="{poster}">{poster}</thumb>
    <studio>{studio}</studio>
    <status>{status}</status>
    <genre>{genre}</genre>
    <uniqueid type="twitch_channel" default="true">{uniqueid}</uniqueid>
</tvshow>
"""

    movie_template = """<?xml version="1.0" encoding="UTF-8"?>
<movie>
    <title>{title}</title>
    <originaltitle>{originaltitle}</originaltitle>
    <plot><![CDATA[{plot}]]></plot>
    <releasedate>{upload_date}</releasedate>
    <year>{year}</year>
    <studio>{studio}</studio>
    <uniqueid type="{uniqueid_type}" default="true">{uniqueid}</uniqueid>
    <thumb aspect="thumb" preview="{preview}">{preview}</thumb>
</movie>
"""

    episode_template = """<?xml version="1.0" encoding="UTF-8"?>
<episodedetails>
    <title>{title}</title>
    <originaltitle>{originaltitle}</originaltitle>
    <plot><![CDATA[{plot}]]></plot>

    <season>{season}</season>
    <episode>{episode}</episode>

    <year>{year}</year>
    <aired>{aired}</aired>
    <releasedate>{upload_date}</releasedate>
    <dateadded>{dateadded}</dateadded>

    <studio>{studio}</studio>
    <channel>{channel}</channel>
    <uniqueid type="{uniqueid_type}" default="true">{uniqueid}</uniqueid>

    <runtime>{runtime}</runtime>

    <thumb aspect="thumb" preview="{preview}">{preview}</thumb>

    <fileinfo>
        <streamdetails>
            <video>
                <durationinseconds>{duration_seconds}</durationinseconds>
            </video>
        </streamdetails>
    </fileinfo>
</episodedetails>
"""

