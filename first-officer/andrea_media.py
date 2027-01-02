#!/usr/bin/env python3
"""Review a caption locally or make one approved MiniMax preview."""

from fractions import Fraction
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
DURATION_UNITS = {"s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
                  "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60}
DURATION_DECIMAL = r"(?:[-+−]\s*)?(?:\d+(?:\.\d+)?|\.\d+)"
# Capture unsupported fractions in full so the denominator cannot become a duration.
DURATION_FRACTION = r"(?:\d+\s*[/⁄∕]\s*\d+|\d*[¼½¾⅐-⅞])(?:\s+(?:of\s+)?a\b)?"
DURATION_NUMBER = rf"(?:{DURATION_FRACTION}|{DURATION_DECIMAL})"
DURATION_UNIT = r"(?:seconds?|secs?|s|minutes?|mins?)\b"
# Treat typographic hyphens consistently in both "10‑15" and "15‑second".
DURATION_DASHES = "-‐‑–—−"
DURATION_MENTION = re.compile(
    r"(?<![\w.])(?:(?:(?P<prefix>between|from)\s+)?"
    rf"(?P<first>{DURATION_NUMBER})(?:[{DURATION_DASHES}\s]*(?P<first_unit>{DURATION_UNIT}))?"
    rf"\s*(?:(?P<range>[{DURATION_DASHES}]|\bto\b)|\band\b|\bor\b)\s*)?"
    rf"(?P<amount>{DURATION_NUMBER})[{DURATION_DASHES}\s]*(?P<unit>{DURATION_UNIT})",
    re.I,
)


def protected(value):
    normalized = unicodedata.normalize("NFKC", value)
    words = re.sub(r"[\W_]+", " ", normalized)
    # Allow SanFranciscoBay without hiding a separate camel-case segment (franCisco).
    identifiers = re.sub("Francisco|francisco|FRANCISCO", " ", words)
    return bool(BLOCKED_IDENTIFIER.search(identifiers) or BLOCKED_NAME.search(words.casefold()))


def whole_seconds(amount, unit="s"):
    if isinstance(amount, str) and not re.fullmatch(DURATION_DECIMAL, amount):
        raise ValueError("Invalid duration")
    # Convert exactly so a fractional second cannot round to a valid length.
    seconds = Fraction(amount) * DURATION_UNITS[unit.lower()]
    if seconds.denominator != 1 or not 1 <= seconds <= 600:
        raise ValueError("Invalid duration")
    return int(seconds)


def duration_mentions(value, *, field=False):
    """Scan prose for lengths, but require a duration field to contain only lengths."""
    found = []
    end = 0
    for match in DURATION_MENTION.finditer(value):
        if field:
            gap = value[end:match.start()].strip().lower()
            if gap and (not found or gap not in (",", "and", "or", ", and", ", or")):
                raise ValueError("Invalid duration")
        if match["first"] is not None:
            found.append(whole_seconds(match["first"], match["first_unit"] or match["unit"]))
        found.append(whole_seconds(match["amount"], match["unit"]))
        end = match.end()
    if field and (not found or value[end:].strip()):
        raise ValueError("Invalid duration")
    return found


def parse_duration(value):
    """Normalize a duration request to whole seconds from 1 to 600."""
    items = value if isinstance(value, list) else [value]
    if not items:
        raise ValueError("Invalid duration")
    result = []
    for item in items:
        if isinstance(item, int) and not isinstance(item, bool):
            result.append(whole_seconds(item))
        elif isinstance(item, str):
            # Only the explicit field accepts padded seconds without units
            # or a bare "m", which could mean metres in the prompt.
            if re.fullmatch(r"0[0-9]+", item.strip()):
                result.append(whole_seconds(item.strip()))
            elif minutes := re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*m", item.strip(), re.I):
                result.append(whole_seconds(minutes[1], "m"))
            else:
                result.extend(duration_mentions(item, field=True))
        else:
            raise ValueError("Invalid duration")
    return result


def duration_conflict(values):
    labels = [f"{value} seconds" for value in values]
    if len(labels) == 2:
        listed = f"both {labels[0]} and {labels[1]}"
    else:
        listed = ", ".join(labels[:-1]) + f" and {labels[-1]}"
    return f"Your video request asks for {listed}. Which single duration did you mean?"


def duration_range(values):
    labels = [f"{value} seconds" for value in values]
    return (f"Your video request asks for a range from {labels[0]} to {labels[1]}. "
            "Which single duration did you mean?")


def mentions_duration_range(value):
    if isinstance(value, str):
        return any(match["prefix"] or match["range"] for match in DURATION_MENTION.finditer(value))
    if isinstance(value, list):
        return any(mentions_duration_range(item) for item in value)
    return False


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


def duration_label(seconds):
    return "1 second" if seconds == 1 else f"{seconds} seconds"


def preview_result(kind, model, text, path, duration=None, *, from_minutes=False):
    suffix = f" ({duration_label(duration)})" if duration is not None else ""
    if from_minutes:
        suffix = f" (requested {duration_label(duration)})"
    summary = " ".join(text.split())
    # OpenClaw can treat text as an attachment directive, even inside a quote.
    if not summary or re.search(r"media\s*:|\[\[|://", summary, re.I):
        return {"path": str(path), "description": f"Local {kind} preview from {model}{suffix}"}
    if len(summary) > 110 - len(suffix):
        summary = summary[:109 - len(suffix)].rstrip() + "…"
    action = "preview" if from_minutes else "requested"
    return {"path": str(path), "description": f"{kind.capitalize()} {action} for “{summary}”{suffix}"}


def valid_duration(value):
    return type(value) is int and 1 <= value <= 600


def read_pending_task(receipt):
    if receipt.parent.resolve(strict=True) != receipt.parent:
        raise ValueError("Invalid receipt directory")
    fd = os.open(receipt, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Invalid receipt")
        # Up to 40 ID digits, an optional newline and 3 duration digits, plus one to detect overflow.
        match = re.fullmatch(rb"([0-9]{1,40})(?:\n([1-9][0-9]{0,2}))?", source.read(45))
        if not match:
            raise ValueError("Invalid receipt")
        duration = int(match[2]) if match[2] else None
        if duration is not None and not valid_duration(duration):
            raise ValueError("Invalid duration")
        return match[1].decode("ascii"), duration


def finish_video(get, *, task_id=None, text="", duration=None, code=None, from_minutes=False):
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
                if duration is not None:
                    out.write(f"\n{duration}")
        except (OSError, ValueError):
            return {"error": f"MiniMax accepted the video, but I couldn't save its receipt. {QUOTA_WARNING}"}
    else:
        if not isinstance(code, str) or not re.fullmatch("[a-z]{12}", code):
            return {"error": "Please use the local reference from the pending video."}
        receipt = media_directory() / f".video-{code}.pending"
        try:
            task_id, duration = read_pending_task(receipt)
        except (OSError, ValueError):
            return {"error": "I couldn't find that pending video. Don't resubmit it."}

    followup = f"Ask me to check video {code} later. Don't resubmit it."
    try:
        url = video_url(task_id, get) if get else None
        if not url:
            return {"error": f"MiniMax accepted the video, but there's no saved preview yet. {followup}"}
        path = saved_path("video", save_download("video", url))
        result = preview_result("video", MODELS["video"], text, path, duration, from_minutes=from_minutes)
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
            "kind", "text", "caption", "orientation", "project", "quality", "duration"}:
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
    # Only the prompt and duration field can specify a length. Captions are literal.
    text = request.get("text", "")
    duration = None
    if "duration" in request and kind != "video":
        return {"error": "Only video takes a duration."}
    if kind == "video":
        try:
            requested = set(duration_mentions(text))
            if "duration" in request:
                requested.update(parse_duration(request["duration"]))
        except ValueError:
            return {"error": "Video duration takes 1 to 600 whole seconds, for example 90 seconds or 1.5 minutes."}
        if len(requested) > 1:
            ordered = sorted(requested)
            if len(ordered) == 2 and (
                    mentions_duration_range(text) or mentions_duration_range(request.get("duration"))):
                return {"error": duration_range(ordered)}
            return {"error": duration_conflict(ordered)}
        duration = next(iter(requested), None)
    # A caption asks for a request review only, even when a prompt is present.
    if "caption" in request:
        # Caption review is local and verbatim. Pixel dimensions or orientation
        # words inside the caption never change the requested video format.
        review = {"kind": kind, "caption": request["caption"]}
        if "orientation" in request:
            orientation = request["orientation"]
            if kind != "video" or orientation not in ("portrait", "landscape", "square"):
                return {"error": "Only a video caption can name portrait, landscape or square orientation."}
            review["orientation"] = orientation
        if "duration" in request:
            review["duration"] = duration_label(duration)
        return review
    if "orientation" in request:
        return {"error": "Only a video caption can name portrait, landscape or square orientation."}
    if kind == "video" and video_submits_only and not callable(video_get):
        return {"error": NO_READER}
    model = "speech-2.8-turbo" if quality == "turbo" else MODELS[kind]
    tool = Path.home() / "work/setup/tools/minimax-media"
    # Label a conversion from minutes as the requested length in seconds.
    raw_duration = request.get("duration")
    from_minutes = isinstance(raw_duration, str) and bool(re.search(r"m(?:in(?:ute)?s?)?\s*$", raw_duration, re.I))
    command = [str(tool), kind, "--project=" + project, "--model=" + model]
    if duration is not None:
        command.append(f"--duration={duration}")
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
            return finish_video(video_get, task_id=reply["task_id"], text=text, duration=duration,
                                from_minutes=from_minutes)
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
    return preview_result(kind, model, text, path, duration, from_minutes=from_minutes)
