#!/usr/bin/env python3
"""Review a caption locally or make one approved MiniMax preview."""

from decimal import Decimal, InvalidOperation
from http.client import HTTPException
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import string
import subprocess
from tempfile import NamedTemporaryFile
import time
import unicodedata
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request

import pinhttp


MODELS = {"image": "MiniMax-H3-Image", "video": "MiniMax-H3", "speech": "speech-2.8-hd"}
SUFFIXES = {"image": {".jpg", ".jpeg", ".png", ".webp"}, "video": {".mp4"}, "speech": {".mp3"}}
BLOCKED = ("consoleiq", "adoptiq", "tactrack", "cisco")
# Spelled-out names need word boundaries, but can carry a version (Console IQ2).
BLOCKED_NAME = re.compile(r"\b(?:" + "|".join(" ?".join(name) for name in BLOCKED) + r")(?=\b|\d)")
# Project slugs and domains can lose both spaces and capitalization.
BLOCKED_IDENTIFIER = re.compile("|".join(BLOCKED), re.I)
PROTECTED = "I can't use MiniMax for ConsoleIQ, Cisco, AdoptIQ or TACTrack work."
UNAVAILABLE = "I couldn't verify a saved preview. Please have setup check before resubmitting."
NO_READER = "Video previews are unavailable until setup connects the result reader."
QUOTA_WARNING = "This request may have used quota. Don't resubmit it."
DURATION_UNITS = {"": 1, "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
                  "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60}
DURATION_MENTION = re.compile(
    r"(?<![\w.:])(?:"
    r"(?:(?P<hours>\d+):)?(?P<clock_minutes>\d{1,2}):(?P<clock_seconds>[0-5]\d)(?![\w:])"
    r"|(?:(?P<minutes>\d+(?:\.\d+)?)\s*(?:minutes?|mins?|m)(?:\s*,\s*|\s+)(?:and\s+)?"
    r"(?P<seconds>\d+(?:\.\d+)?)\s*(?:seconds?|secs?|s)\b)"
    r"|(?:(?P<first>\d+(?:\.\d+)?)\s*(?:[-–]|\band\b|\bor\b|\bto\b)\s*)?"
    r"(?P<amount>\d+(?:\.\d+)?)[\s-]*(?P<unit>seconds?|secs?|s|minutes?|mins?)\b)",
    re.I,
)
CLOCK_CANDIDATE = re.compile(r"(?<![\w.:])(?:(\d+):)?(\d{1,2}):(\d+)(?![\w:])")
# Quoted caption text is user content, never a duration or format instruction.
QUOTED_TEXT = re.compile(
    r'"[^"]*"|“[^”]*”|(?<![\w])\'[^\']*\'(?![\w])|‘[^’]*’'
)
CLARIFY_CLOCK = ("That video duration isn't a valid clock time. Which duration did you mean? "
                 "Use minutes:seconds with seconds from 00 to 59, such as 01:15.")


def protected(value):
    normalized = unicodedata.normalize("NFKC", value)
    words = re.sub(r"[\W_]+", " ", normalized)
    # Allow SanFranciscoBay without hiding a separate camel-case segment (franCisco).
    identifiers = re.sub("Francisco|francisco|FRANCISCO", " ", words)
    return bool(BLOCKED_IDENTIFIER.search(identifiers) or BLOCKED_NAME.search(words.casefold()))


def duration_mentions(value):
    """Every normalized whole-second duration named in a string."""
    found = []
    for match in DURATION_MENTION.finditer(value):
        if match.group("clock_minutes") is not None:
            hours = Decimal(match.group("hours") or 0)
            found.append(hours * 3600 + Decimal(match.group("clock_minutes")) * 60
                         + Decimal(match.group("clock_seconds")))
            continue
        if match.group("minutes") is not None:
            found.append(Decimal(match.group("minutes")) * 60 + Decimal(match.group("seconds")))
            continue
        scale = DURATION_UNITS[match.group("unit").lower()]
        for part in (match.group("first"), match.group("amount")):
            if part is not None:
                found.append(Decimal(part) * scale)
    return found


def outside_quotes(value):
    """Blank quoted caption spans so clock text inside them is not a duration."""
    return QUOTED_TEXT.sub(" ", value)


def parse_duration(value):
    """Normalize a duration request to seconds from 1 to 600, keeping fractions."""
    if isinstance(value, bool):
        raise ValueError("Invalid duration")
    if isinstance(value, (int, float)):
        raw = [Decimal(str(value))]
    elif isinstance(value, str):
        raw = duration_mentions(value)
        if not raw and re.fullmatch(r"\s*\d+(?:\.\d+)?\s*", value):
            raw = [Decimal(value.strip())]
        if not raw:
            raise ValueError("Invalid duration")
    elif isinstance(value, list) and value:
        raw = []
        for item in value:
            if isinstance(item, (int, float)) and not isinstance(item, bool):
                raw.append(Decimal(str(item)))
            elif isinstance(item, str):
                if re.fullmatch(r"\s*\d+(?:\.\d+)?\s*", item):
                    raw.append(Decimal(item.strip()))
                else:
                    hits = duration_mentions(item)
                    if not hits:
                        raise ValueError("Invalid duration")
                    raw.extend(hits)
            else:
                raise ValueError("Invalid duration")
    else:
        raise ValueError("Invalid duration")
    result = []
    for seconds in raw:
        try:
            valid = seconds.is_finite() and 1 <= seconds <= 600
        except InvalidOperation:
            valid = False
        if not valid:
            raise ValueError("Invalid duration")
        result.append(seconds)
    return result


def format_seconds(value):
    """Render a duration without losing fractional precision."""
    return format(Decimal(value).normalize(), "f")


def malformed_clock(value):
    """True when a clock-shaped token has seconds outside 00-59."""
    items = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    for item in items:
        if not isinstance(item, str):
            continue
        for match in CLOCK_CANDIDATE.finditer(item):
            seconds = match.group(3)
            if len(seconds) != 2 or int(seconds) > 59:
                return True
    return False


def duration_conflict(values):
    labels = [f"{value.normalize():f} seconds" for value in values]
    if len(labels) == 2:
        listed = f"both {labels[0]} and {labels[1]}"
    else:
        listed = ", ".join(labels[:-1]) + f" and {labels[-1]}"
    return f"Your video request asks for {listed}. Which duration did you mean?"


def media_directory():
    return Path.home() / "work/setup/jarvis/media"


def prepare_directory():
    directory = media_directory()
    if directory.resolve() != directory:
        raise ValueError("Invalid media directory")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    return directory


def saved_path(kind, value):
    path = Path(value)
    if (path.parent != media_directory() or path.resolve(strict=True) != path
            or not re.fullmatch(r"[\w .-]+", path.name) or path.suffix.lower() not in SUFFIXES[kind]
            or not path.is_file() or path.stat().st_size == 0):
        raise ValueError("Invalid preview")
    return path


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def image_suffix(header):
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if header.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return ".webp"
    raise ValueError("Not an image")


def save_download(kind, url):
    # Only the tool's result URL reaches here. No prompt, cookies, auth or proxy.
    parts = urlsplit(url)
    if (parts.scheme != "https" or not parts.hostname or parts.port not in (None, 443)
            or parts.username is not None or parts.fragment or not parts.path.startswith("/")):
        raise ValueError("Invalid download URL")
    addresses = [r[4][0] for r in socket.getaddrinfo(parts.hostname, 443, type=socket.SOCK_STREAM)]
    if not addresses or any(not ip_address(a).is_global or ip_address(a).is_multicast for a in addresses):
        raise ValueError("Non-public download")
    opener = pinhttp.opener("https", addresses, NoRedirect)
    with opener.open(Request(url), timeout=20) as response:
        limit = (16 if kind == "image" else 128) * 1024 * 1024
        size = response.headers.get("Content-Length")
        if response.status != 200 or (size is not None and not 0 < int(size) <= limit):
            raise ValueError("Invalid media response")
        header = response.read(12)
        if kind == "video":
            if header[4:8] != b"ftyp":
                raise ValueError("Not an MP4")
            suffix = ".mp4"
        else:
            suffix = image_suffix(header)
        directory = prepare_directory()
        out = NamedTemporaryFile(dir=directory, prefix=kind + "-", suffix=suffix, delete=False)
        try:
            with out:
                out.write(header)
                while block := response.read(65536):
                    if out.tell() + len(block) > limit:
                        raise ValueError("Media too large")
                    out.write(block)
                if size is not None and out.tell() != int(size):
                    raise ValueError("Incomplete media")
        except BaseException:
            Path(out.name).unlink(missing_ok=True)
            raise
        return out.name


class VideoFailed(Exception):
    """The job reached a terminal failure."""


def video_url(task_id, get):
    """The setup host supplies authenticated JSON reads. Never resubmit a job."""
    if not re.fullmatch(r"[0-9]{1,40}", str(task_id)):
        raise ValueError("Invalid task")
    for attempt in range(12):
        if attempt:
            time.sleep(5)
        job = get(f"/v1/query/video_generation?task_id={task_id}")
        if job["base_resp"]["status_code"] != 0 or str(job["task_id"]) != str(task_id):
            raise ValueError("Invalid job receipt")
        if job["status"] in ("Preparing", "Queueing", "Processing"):
            continue
        if job["status"] == "Fail":
            raise VideoFailed
        if job["status"] != "Success" or not re.fullmatch(r"[0-9]{1,40}", str(job["file_id"])):
            raise ValueError("Video failed")
        file_id = job["file_id"]
        receipt = get(f"/v1/files/retrieve?file_id={file_id}")
        if receipt["base_resp"]["status_code"] != 0 or str(receipt["file"]["file_id"]) != str(file_id):
            raise ValueError("Invalid file receipt")
        return receipt["file"]["download_url"]
    return None


def preview_result(kind, model, text, path, duration=None):
    summary = " ".join(text.split())
    suffix = f" ({format_seconds(duration)} seconds)" if duration else ""
    # OpenClaw can treat text as an attachment directive, even inside a quote.
    if not summary or re.search(r"media\s*:|\[\[|://", summary, re.I):
        return {"path": str(path), "description": f"Local {kind} preview from {model}{suffix}"}
    opening, closing = f"{kind.capitalize()} requested for “", "”"
    limit = min(110, 140 - len(opening) - len(closing) - len(suffix))
    if len(summary) > limit:
        summary = summary[:limit - 1].rstrip() + "…"
    return {"path": str(path), "description": f"{opening}{summary}{closing}{suffix}"}


def read_pending_task(receipt):
    if receipt.parent.resolve(strict=True) != receipt.parent:
        raise ValueError("Invalid receipt directory")
    fd = os.open(receipt, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Invalid receipt")
        return source.read(41).decode("ascii")


def finish_video(get, *, task_id=None, text="", code=None, duration=None):
    """Only a local receipt can authorize a later status check."""
    if task_id is not None:
        if not re.fullmatch(r"[0-9]{1,40}", str(task_id)):
            return {"error": UNAVAILABLE}
        code = "".join(secrets.choice(string.ascii_lowercase) for _ in range(12))
        try:
            receipt = prepare_directory() / f".video-{code}.pending"
            fd = os.open(receipt, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as out:
                out.write(str(task_id))
        except (OSError, ValueError):
            return {"error": f"MiniMax accepted the video, but I couldn't save its receipt. {QUOTA_WARNING}"}
    else:
        if not isinstance(code, str) or not re.fullmatch("[a-z]{12}", code):
            return {"error": "Please use the local reference from the pending video."}
        receipt = media_directory() / f".video-{code}.pending"
        try:
            task_id = read_pending_task(receipt)
        except (OSError, ValueError):
            return {"error": "I couldn't find that pending video. Don't resubmit it."}

    followup = f"Ask me to check video {code} later. Don't resubmit it."
    try:
        url = video_url(task_id, get) if get else None
        if not url:
            return {"error": f"MiniMax accepted the video, but there's no saved preview yet. {followup}"}
        path = saved_path("video", save_download("video", url))
        result = preview_result("video", MODELS["video"], text, path, duration)
    except VideoFailed:
        result = {"error": f"MiniMax couldn't finish the video. {QUOTA_WARNING}"}
    except Exception:
        # Setup exceptions can contain private HTTP diagnostics.
        return {"error": f"I couldn't retrieve the accepted video. {followup}"}
    try:
        receipt.unlink(missing_ok=True)
    except OSError:
        # A cleanup failure must not hide a saved file or invite another generation.
        pass
    return result


def preview(request, *, video_get=None, video_submits_only=False):
    if isinstance(request, dict) and request.keys() == {"kind", "resume"} and request["kind"] == "video":
        if not callable(video_get):
            return {"error": NO_READER}
        return finish_video(video_get, code=request["resume"])
    if not isinstance(request, dict) or request.keys() - {
            "kind", "text", "caption", "project", "quality", "duration"}:
        return {"error": "I can only make a local preview. I can't send or upload it."}
    kind = request.get("kind")
    project = request.get("project", "general")
    content = [request[key] for key in ("text", "caption") if key in request]
    if not content or not all(isinstance(s, str) and s.strip() and "\0" not in s
                              for s in (kind, project, *content)):
        return {"error": "Please give me a media type and a caption, description or words to speak."}
    if protected(project) or any(protected(value) for value in content):
        return {"error": PROTECTED}
    quality = request.get("quality", "hd")
    if (kind not in MODELS or quality not in ("hd", "turbo")
            or ("quality" in request and kind != "speech")):
        return {"error": "Choose image, video or speech. Only speech takes hd or turbo."}
    duration = None
    durations = []
    if "duration" in request:
        if kind != "video":
            return {"error": "Only video takes a duration."}
        if malformed_clock(request["duration"]):
            return {"error": CLARIFY_CLOCK}
        try:
            durations = parse_duration(request["duration"])
        except ValueError:
            return {"error": "Video duration takes 1 to 600 seconds, for example 90 seconds or 1.5 minutes."}
        duration = durations[0]
    # A caption is reviewed locally and verbatim. Quoted caption text never
    # adds a duration or conflicts with the requested duration.
    if "caption" in request:
        result = {"kind": kind, "caption": request["caption"]}
        if duration is not None:
            result["duration"] = (int(duration) if duration == duration.to_integral_value()
                                  else float(duration))
        return result
    text = request["text"]
    if kind == "video":
        unquoted = outside_quotes(text)
        if malformed_clock(unquoted):
            return {"error": CLARIFY_CLOCK}
        mentions = set(duration_mentions(unquoted))
        requested = {Decimal(value) for value in durations} | mentions
        if len(requested) > 1:
            return {"error": duration_conflict(sorted(requested))}
        if durations:
            duration = durations[0]
        elif mentions:
            duration = next(iter(mentions))
    if kind == "video" and video_submits_only and not callable(video_get):
        return {"error": NO_READER}
    model = "speech-2.8-turbo" if quality == "turbo" else MODELS[kind]
    tool = Path.home() / "work/setup/tools/minimax-media"
    command = [str(tool), kind, "--project=" + project, "--model=" + model]
    if duration is not None:
        command.append("--duration=" + format_seconds(duration))
    try:
        result = subprocess.run(
            [*command, "--", text],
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
            return finish_video(video_get, task_id=reply["task_id"], text=text, duration=duration)
        elif reply.get("status") != "ok":
            return {"error": UNAVAILABLE}
    except subprocess.TimeoutExpired:
        return {"error": f"The MiniMax tool timed out. {QUOTA_WARNING}"}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, HTTPException):
        return {"error": UNAVAILABLE}

    try:
        if kind == "image" and "file" not in reply:
            urls = reply["data"]["image_urls"]
            if not isinstance(urls, list) or len(urls) != 1 or not isinstance(urls[0], str):
                raise ValueError("Invalid image receipt")
            reply["file"] = save_download(kind, urls[0])
        path = saved_path(kind, reply["file"])
    except (OSError, ValueError, TypeError, KeyError, AttributeError, HTTPException):
        return {"error": f"MiniMax reported success, but I couldn't save or verify the {kind} locally. {QUOTA_WARNING}"}
    return preview_result(kind, model, text, path, duration)
