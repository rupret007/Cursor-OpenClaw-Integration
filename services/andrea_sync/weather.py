"""Dallas NWS forecast for the Sync get_weather intent.

Fixed downtown Dallas grid, matching the First Officer fast path
(first-officer/segment1/dispatch.mjs). Only api.weather.gov is ever
contacted. The reader is a parameter so tests can stub it; the default
reader refuses any host other than api.weather.gov.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any, Callable
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

_NWS_HOST = "api.weather.gov"
_FORECAST_URL = f"https://{_NWS_HOST}/gridpoints/FWD/89,104/forecast"
_USER_AGENT = "Andrea-forecast/1.0 (github.com/rupret007/Cursor-OpenClaw-Integration)"
_SHORT_FORECAST_RE = re.compile(r"^[a-zA-Z0-9 ,.'()/-]{1,120}$")
_CENTRAL = ZoneInfo("America/Chicago")


def default_nws_reader(url: str) -> dict[str, Any]:
    if not url.startswith(f"https://{_NWS_HOST}/"):
        raise ValueError("NWS host not allowlisted")
    request = Request(url, headers={"User-Agent": _USER_AGENT})
    with urlopen(request, timeout=8) as response:  # noqa: S310 - allowlisted host only
        return json.loads(response.read().decode("utf-8"))


def dallas_forecast_reply(
    day: str = "today",
    *,
    now: dt.datetime | None = None,
    reader: Callable[[str], dict[str, Any]] = default_nws_reader,
) -> str:
    """Fixed downtown Dallas NWS grid lookup. Raises on stale or invalid data."""
    current = now if now is not None else dt.datetime.now(dt.timezone.utc)
    body = reader(_FORECAST_URL)
    properties = body.get("properties") or {}
    update_raw = str(properties.get("updateTime") or "")
    if not update_raw:
        raise ValueError("Missing forecast update time")
    updated = dt.datetime.fromisoformat(update_raw.replace("Z", "+00:00"))
    age = (current - updated).total_seconds()
    if not (-300 <= age < 86400):
        raise ValueError("Stale forecast")
    today_central = current.astimezone(_CENTRAL).date()
    target_date = today_central + dt.timedelta(days=1 if day == "tomorrow" else 0)
    parts: list[str] = []
    for period in properties.get("periods") or []:
        start = str(period.get("startTime") or "")
        if not start.startswith(target_date.isoformat() + "T"):
            continue
        end = str(period.get("endTime") or "")
        if end:
            end_at = dt.datetime.fromisoformat(end.replace("Z", "+00:00"))
            if end_at <= current:
                continue
        temperature = period.get("temperature")
        short_forecast = str(period.get("shortForecast") or "")
        if (
            period.get("temperatureUnit") != "F"
            or not isinstance(temperature, (int, float))
            or isinstance(temperature, bool)
            or not _SHORT_FORECAST_RE.match(short_forecast)
        ):
            raise ValueError("Invalid forecast")
        label = "high" if period.get("isDaytime") else "overnight low"
        parts.append(f"{short_forecast}, {label} {temperature}°F")
    if not parts:
        raise ValueError("No forecast for date")
    weekday_label = target_date.strftime("%A, %b %-d") if hasattr(target_date, "strftime") else str(target_date)
    return f"Dallas, {weekday_label}. " + ". ".join(parts) + ". Source: National Weather Service."
