"""Installed skill entry point. Setup owns the optional authenticated video reader."""

import json
from pathlib import Path
import sys

from andrea_media import preview


def use_utf8(stream):
    """Captions carry accents and non-Latin text. Never let the shell locale change them."""
    reconfigure = getattr(stream, "reconfigure", None)
    if reconfigure is None:
        return
    try:
        reconfigure(encoding="utf-8")
    except (ValueError, OSError):
        # A closed or replaced stream keeps its own encoding.
        pass


def main():
    use_utf8(sys.stdin)
    use_utf8(sys.stdout)
    try:
        request = json.load(sys.stdin)
    except ValueError:
        request = None
    reader = None
    if isinstance(request, dict) and request.get("kind") == "video" and "caption" not in request:
        # The installed CLI only submits jobs. Don't spend quota on an orphan.
        if Path(__file__).with_name("minimax_video_reader.py").is_file():
            try:
                from minimax_video_reader import get_json
                reader = get_json
            except Exception:
                # Keep host details out of the owner reply, even on a broken install.
                pass
    return preview(request, video_get=reader, video_submits_only=True)


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False))
