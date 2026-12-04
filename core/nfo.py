import os
import html
from urllib.parse import urlparse
from PIL import Image
from io import BytesIO
from core import folders as f
from core import log as l
from utils import polite


class Nfo:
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

    def make_nfo(self, overwrite=False):
        """Write the NFO file. An existing episode NFO is replaced only with overwrite=True."""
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
            "sorttitle": "",
            "aired": "",
            "dateadded": "",
            "studio": "",
            "uniqueid": "",
            "uniqueid_type": "",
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
            "video_codec": "",
            "audio_codec": "",
            "streamdetails": "",
            "tags": [],
            "chapters": [],
        }

        nfo_data = {**defaults, **self.nfo_data}
        nfo_data["streamdetails"] = self.build_streamdetails(nfo_data)
        nfo_data["tags"] = "\n    ".join(
            f"<tag>{self.xml_escape(t)}</tag>" for t in nfo_data["tags"]
        )

        # The template already puts 4 spaces before {chapters}
        nfo_data["chapters"] = (
            "<chapters>\n"
            + "".join(f"        {self.chapter_xml(*chapter)}\n" for chapter in nfo_data["chapters"])
            + "    </chapters>"
        )

        # Escape normal XML fields.
        for key, value in nfo_data.items():
            if key not in ("plot", "streamdetails", "tags", "chapters"):
                nfo_data[key] = self.xml_escape(value)

        # CDATA must not be XML-escaped.
        nfo_data["plot"] = self.cdata_escape(
            self.nfo_data.get("plot", "")
        )

        self.download_images(nfo_filename)

        if self.nfo_type == "episode":
            preview_filename = f"{self.nfo_data['item_name']}.png"
            preview_path = os.path.join(self.nfo_path, preview_filename)

            if os.path.isfile(preview_path):
                nfo_data["preview"] = ""
            else:
                preview = nfo_data.get("preview", "")
                nfo_data["preview"] = (
                    f'<thumb aspect="thumb" preview="{preview}">{preview}</thumb>'
                    if preview else ""
                )

        nfo_content = template.format(**nfo_data)

        f.Folders().write_file(
            f"{self.nfo_path}/{nfo_filename}",
            nfo_content,
            keep_newlines=True,
            overwrite=overwrite
        )

    def chapter_xml(self, start, title, image=""):
        """One chapter. A chapter image path goes inside the element (the NFO chapters plugin format)."""
        attributes = f'start="{int(start)}" title="{self.xml_escape(title)}"'
        if image:
            return f'<chapter {attributes}>{self.xml_escape(image)}</chapter>'
        return f'<chapter {attributes}/>'

    def build_streamdetails(self, data):
        """<video> part of <streamdetails>. Only the duration is known."""
        duration = data.get("duration_seconds", "")
        if duration in ("", None):
            return ""
        return (
            "<video>\n"
            f"                <durationinseconds>{duration}</durationinseconds>\n"
            "            </video>"
        )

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

            # One cooldown per image host (not the platform one): a busy image server must not stop scans
            response = polite.polite_get(url, f"image:{urlparse(url).netloc}", timeout=10, global_key=None)
            if response is None or response.status_code != 200:
                l.log("nfo", f"Image download failed: {url}")
                return

            Image.open(BytesIO(response.content)).save(path, "PNG")
            l.log("nfo", f"Image downloaded successfully: {path}")

        except Exception as e:
            l.log("nfo", f"Image conversion failed: {e}")

    tvshow_template = """<?xml version="1.0" encoding="UTF-8"?>
<tvshow>
    <title>{title}</title>
    <sorttitle>{sorttitle}</sorttitle>
    <originaltitle>{originaltitle}</originaltitle>
    <plot><![CDATA[{plot}]]></plot>
    <thumb aspect="landscape" preview="{landscape}">{landscape}</thumb>
    <thumb aspect="poster" preview="{poster}">{poster}</thumb>
    <studio>{studio}</studio>
    <status>{status}</status>
    <genre>{genre}</genre>
    <uniqueid type="{uniqueid_type}" default="true">{uniqueid}</uniqueid>
</tvshow>
"""

    movie_template = """<?xml version="1.0" encoding="UTF-8"?>
<movie>
    <title>{title}</title>
    <sorttitle>{sorttitle}</sorttitle>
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
    <sorttitle>{sorttitle}</sorttitle>
    <originaltitle>{originaltitle}</originaltitle>
    <plot><![CDATA[{plot}]]></plot>

    <season>{season}</season>
    <episode>{episode}</episode>

    <year>{year}</year>
    <aired>{aired}</aired>
    <releasedate>{upload_date}</releasedate>
    <dateadded>{dateadded}</dateadded>

    <studio>{studio}</studio>
    {tags}
    {chapters}
    <channel>{channel}</channel>
    <uniqueid type="{uniqueid_type}" default="true">{uniqueid}</uniqueid>

    <runtime>{runtime}</runtime>

    {preview}

    <fileinfo>
        <streamdetails>
            {streamdetails}
        </streamdetails>
    </fileinfo>
</episodedetails>
"""
