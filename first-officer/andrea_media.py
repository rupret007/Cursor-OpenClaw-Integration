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
POSITIVE_DURATION = "A video duration must be a positive number of seconds. How long should the video be, from 1 to 600 seconds?"
DURATION_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
ONES = "|".join(word for word, n in DURATION_WORDS.items() if 1 <= n <= 9)
TENS = "|".join(word for word, n in DURATION_WORDS.items() if n >= 20)
UNDER_HUNDRED = rf"(?:(?:{TENS})[\s-]+(?:{ONES})|{'|'.join(DURATION_WORDS)})"
WORD_NUMBER = re.compile(
    rf"\b(?:(?:{ONES})[\s-]+hundred(?:[\s-]+(?:and[\s-]+)?{UNDER_HUNDRED})?|{UNDER_HUNDRED})\b",
)
NEGATIVE_SIGN = r"(?:(?:minus|negative)[\s-]+|[-−]\s*)"
# Capture the whole numeric expression before checking its syntax. Otherwise
# a search can start after the slash in 1/2 or the comma in 1,200.
NUMBER_PART = r"\.*\d[\d.]*"
# Leave decimal points and range dashes to their own rules.
NUMBER_JOIN = r"(?:\s+|\s*(?:[^\w\s.–-]|_)+\s*|e[+-]?)"
DURATION_AMOUNT = rf"{NEGATIVE_SIGN}?{NUMBER_PART}(?:{NUMBER_JOIN}{NUMBER_PART})*"
DURATION_MENTION = re.compile(
    rf"(?<![\w.])(?:(?P<first>{DURATION_AMOUNT})\s*(?:[-–]|\band\b|\bor\b|\bto\b)\s*)?"
    rf"(?P<amount>{DURATION_AMOUNT})[\s-]*(?P<unit>seconds?|secs?|s|minutes?|mins?)\b",
)


def protected(value):
    normalized = unicodedata.normalize("NFKC", value)
    words = re.sub(r"[\W_]+", " ", normalized)
    # Allow SanFranciscoBay without hiding a separate camel-case segment (franCisco).
    identifiers = re.sub("Francisco|francisco|FRANCISCO", " ", words)
    return bool(BLOCKED_IDENTIFIER.search(identifiers) or BLOCKED_NAME.search(words.casefold()))


class DurationNotPositive(ValueError):
    """The requested video duration is zero or negative."""


def number_digits(match):
    """Convert a matched English number to digits for duration parsing only."""
    value = 0
    for word in re.split(r"[\s-]+", match.group()):
        if word == "hundred":
            value *= 100
        elif word != "and":
            value += DURATION_WORDS[word]
    return str(value)


def duration_mentions(value, *, field=False):
    """Extract exact durations from prose or an entire duration field."""
    value = WORD_NUMBER.sub(number_digits, value.lower())
    # Locate all numerals (including ½ and superscripts) without converting
    # them to valid decimals. Validate the original text at the same offsets.
    scan = "".join("0" if char.isnumeric() else char for char in value)
    found = []
    end = 0
    for match in DURATION_MENTION.finditer(scan):
        if field:
            gap = value[end:match.start()].strip()
            if gap and (not found or gap not in ("and", "or", "to", "-", "–", ",")):
                raise ValueError("Invalid duration")
            end = match.end()
        scale = 60 if match["unit"].startswith("m") else 1
        for group in ("first", "amount"):
            start, stop = match.span(group)
            if start >= 0:
                signed = re.sub("^" + NEGATIVE_SIGN, "-", value[start:stop])
                if not re.fullmatch(r"-?(?:\d*\.)?\d+", signed):
                    raise ValueError("Invalid duration number")
                # Scaling must not round a fractional second into a valid length.
                found.append(Fraction(signed) * scale)
    if field and value[end:].strip():
        raise ValueError("Invalid duration")
    return found


def video_durations(request):
    """Validate lengths from the description and duration field together."""
    values = duration_mentions(request["text"])
    if "duration" in request:
        field = request["duration"]
        items = field if isinstance(field, list) else [field]
        if not items:
            raise ValueError("Empty duration")
        for item in items:
            if isinstance(item, int) and not isinstance(item, bool):
                values.append(item)
            elif isinstance(item, str) and re.fullmatch(r"\s*[-+]?\d+\s*", item):
                if int(item) <= 0:
                    raise DurationNotPositive
                raise ValueError("Duration strings require units")
            elif isinstance(item, str) and (mentions := duration_mentions(item, field=True)):
                values.extend(mentions)
            else:
                raise ValueError("Invalid duration")

    if any(seconds <= 0 for seconds in values):
        raise DurationNotPositive
    if any(seconds > 600 or seconds.denominator != 1 for seconds in values):
        raise ValueError("Invalid duration")
    return sorted({int(seconds) for seconds in values})


def duration_label(seconds):
    return "1 second" if seconds == 1 else f"{seconds} seconds"


def duration_conflict(values):
    labels = [duration_label(value) for value in values]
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
    suffix = f" ({duration_label(duration)})" if duration is not None else ""
    summary = " ".join(text.split())
    # OpenClaw can treat text as an attachment directive, even inside a quote.
    if not summary or re.search(r"media\s*:|\[\[|://", summary, re.I):
        return {"path": str(path), "description": f"Local {kind} preview from {model}{suffix}"}
    if len(summary) > 110 - len(suffix):
        summary = summary[:109 - len(suffix)].rstrip() + "…"
    return {"path": str(path), "description": f"{kind.capitalize()} requested for “{summary}”{suffix}"}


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


def finish_video(get, *, task_id=None, text="", duration=None, code=None):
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
    # A caption asks for a request review only, even when a prompt is present.
    if "caption" in request:
        duration = request.get("duration")
        if "duration" in request and (kind != "video" or not valid_duration(duration)):
            return {"error": "Only video takes a whole duration of 1 to 600 seconds."}
        # Caption review is local and verbatim. Pixel dimensions or orientation
        # words inside the caption never change the requested video format.
        review = {"kind": kind, "caption": request["caption"]}
        if "orientation" in request:
            orientation = request["orientation"]
            if kind != "video" or orientation not in ("portrait", "landscape", "square"):
                return {"error": "Only a video caption can name portrait, landscape or square orientation."}
            review["orientation"] = orientation
        if duration is not None:
            review["duration"] = duration_label(duration)
        return review
    if "orientation" in request:
        return {"error": "Only a video caption can name portrait, landscape or square orientation."}
    text = request["text"]
    duration = None
    if "duration" in request and kind != "video":
        return {"error": "Only video takes a duration."}
    if kind == "video":
        try:
            durations = video_durations(request)
        except DurationNotPositive:
            return {"error": POSITIVE_DURATION}
        except ValueError:
            return {"error": "Video duration must be 1 to 600 whole seconds, for example 90 seconds or 1.5 minutes."}
        if len(durations) > 1:
            return {"error": duration_conflict(durations)}
        if durations:
            duration = durations[0]
    if kind == "video" and video_submits_only and not callable(video_get):
        return {"error": NO_READER}
    model = "speech-2.8-turbo" if quality == "turbo" else MODELS[kind]
    tool = Path.home() / "work/setup/tools/minimax-media"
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
