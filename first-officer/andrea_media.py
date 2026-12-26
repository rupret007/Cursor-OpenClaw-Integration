#!/usr/bin/env python3
"""One approved MiniMax request in, one local preview or plain explanation out."""

import json
from pathlib import Path
import re
import subprocess
import sys
import unicodedata


MODELS = {"image": "MiniMax-H3-Image", "video": "MiniMax-H3", "speech": "speech-2.8-hd"}
SUFFIXES = {"image": {".jpg", ".jpeg", ".png", ".webp"}, "video": {".mp4"}, "speech": {".mp3"}}
BLOCKED = ("consoleiq", "adoptiq", "tactrack", "cisco")
PROTECTED = "I can't use MiniMax for ConsoleIQ, Cisco, AdoptIQ or TACTrack work."
UNAVAILABLE = "I couldn't verify a saved preview. Please check the request before trying again."


def protected(value):
    normalized = unicodedata.normalize("NFKC", value).casefold()
    compact = re.sub("[^a-z0-9]", "", normalized)
    return any(topic in compact for topic in BLOCKED)


def media_directory():
    return Path.home() / "work/setup/jarvis/media"


def saved_path(kind, value):
    path = Path(value)
    if (path.parent != media_directory() or path.resolve(strict=True) != path
            or not re.fullmatch(r"[\w .-]+", path.name) or path.suffix.lower() not in SUFFIXES[kind]
            or not path.is_file() or path.stat().st_size == 0):
        raise ValueError("Invalid preview")
    return path


def preview(request):
    if not isinstance(request, dict) or request.keys() - {"kind", "text", "project", "quality"}:
        return {"error": "I can only make a local preview. I can't send or upload it."}
    kind, text = request.get("kind"), request.get("text")
    project = request.get("project", "general")
    if not all(isinstance(s, str) and s.strip() and "\0" not in s for s in (kind, text, project)):
        return {"error": "Please give me a media type and a description or the words to speak."}
    if protected(project) or protected(text):
        return {"error": PROTECTED}
    quality = request.get("quality", "hd")
    if (kind not in MODELS or quality not in ("hd", "turbo")
            or ("quality" in request and kind != "speech")):
        return {"error": "Choose image, video or speech. Only speech takes hd or turbo."}
    model = "speech-2.8-turbo" if quality == "turbo" else MODELS[kind]
    tool = Path.home() / "work/setup/tools/minimax-media"
    try:
        result = subprocess.run(
            [str(tool), kind, "--project=" + project, "--model=" + model, "--", text],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90, umask=0o077,
        )
        if result.returncode == 3:
            return {"error": "MiniMax paused media to protect Andrea's chat reserve. Please try later."}
        if result.returncode:
            if protected(result.stderr):
                return {"error": PROTECTED}
            return {"error": UNAVAILABLE}
        reply = json.loads(result.stdout)
        if (not isinstance(reply, dict) or reply.get("model") != model
                or reply.get("base_resp", {}).get("status_code", 0) != 0):
            return {"error": UNAVAILABLE}
        if kind == "video" and reply.get("status") == "submitted" and reply.get("task_id"):
            return {"error": "MiniMax accepted the video, but there's no saved preview yet. Don't resubmit it."}
        if reply.get("status") != "ok":
            return {"error": UNAVAILABLE}
        path = saved_path(kind, reply["file"])
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.TimeoutExpired):
        return {"error": UNAVAILABLE}
    summary = " ".join(text.split())
    if len(summary) > 110:
        summary = summary[:109].rstrip() + "…"
    return {"path": str(path), "description": f"{kind.capitalize()} requested for “{summary}”"}


if __name__ == "__main__":
    try:
        request = json.load(sys.stdin)
    except ValueError:
        request = None
    print(json.dumps(preview(request), ensure_ascii=False))
