"""Installed skill entry point. Setup owns the optional authenticated video reader."""

import json
from pathlib import Path
import sys

from andrea_media import preview


def main():
    try:
        request = json.load(sys.stdin)
    except ValueError:
        request = None
    reader = None
    if isinstance(request, dict) and request.get("kind") == "video":
        # The installed CLI only submits jobs. Don't spend quota on an orphan.
        if not Path(__file__).with_name("minimax_video_reader.py").is_file():
            return {"error": "Video previews are unavailable until setup connects the result reader."}
        from minimax_video_reader import get_json
        reader = get_json
    return preview(request, video_get=reader)


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False))
