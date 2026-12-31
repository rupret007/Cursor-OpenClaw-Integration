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
    # Read UTF-8 JSON even on ASCII streams. Escape unrepresentable line breaks on output.
    sys.stdin.reconfigure(encoding="utf-8")
    print(json.dumps(main(), ensure_ascii=sys.stdout.encoding != "utf-8"))
