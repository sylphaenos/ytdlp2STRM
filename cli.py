import argparse
from utils.plugin_loader import load_plugin
from core import log as l
from version import __version__ as APP_VERSION


def main(raw_args=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('-m', '--media', help='Media platform (youtube or twitch)')
    parser.add_argument('-p', '--params', help='Mode for the platform (direct, bridge, download, iframe, or nfo to only update existing .nfo files)')
    parser.add_argument('-v', '--version', action='store_true', help='Show ytdlp2STRM version')
    args = parser.parse_args(raw_args)

    if args.version:
        l.log("CLI", f"ytdlp2STRM version: {APP_VERSION}")

    if not args.media or not args.params:
        return

    params = args.params.split(',')
    l.log("CLI", f"Running {args.media} with {params} params")

    # Only enabled plugins can load, so a bad name cannot run other code
    try:
        load_plugin(args.media).to_strm(*params)
    except (ValueError, ImportError, AttributeError) as e:
        l.log("CLI", f"Cannot run plugin {args.media}: {e}")


if __name__ == "__main__":
    main()
