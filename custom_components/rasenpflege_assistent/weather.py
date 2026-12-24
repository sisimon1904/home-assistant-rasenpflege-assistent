"""Normalize and evaluate forecast coverage and weather observations.

File: custom_components/rasenpflege_assistent/weather.py

Pure calculations do not call Home Assistant services or control devices.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from itertools import pairwise
from typing import Any


def _forecast_datetime(value: str) -> datetime:
    """Normalize naive provider timestamps to UTC before sorting/comparing."""
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def sum_forecast_rain(
    forecast: list[dict[str, Any]],
    days: int = 3,
    *,
    probability_adjusted: bool = False,
) -> float | None:
    """Sum forecast precipitation for the next number of daily entries.

    Use only the requested provider entries. An invalid/missing amount
    makes the total unknown, preserving the distinction from observed zero.
    Optional probability weighting changes expected rain, not raw rainfall.
    """
    values: list[float] = []
    for item in forecast[:days]:
        value = item.get("precipitation")
        if value is None:
            value = item.get("native_precipitation")
        if value is None:
            return None
        try:
            numeric = float(value)
            if not math.isfinite(numeric) or numeric < 0:
                return None
            amount = numeric
            if probability_adjusted:
                try:
                    probability = float(item.get("precipitation_probability", 100))
                except (TypeError, ValueError):
                    probability = 100.0
                amount *= max(0.0, min(100.0, probability)) / 100
            values.append(amount)
        except (TypeError, ValueError):
            return None
    return round(sum(values), 1) if values else None


def sum_hourly_forecast_rain(
    forecast: list[dict[str, Any]],
    hours: int,
    now: datetime | None = None,
    *,
    probability_adjusted: bool = False,
) -> float | None:
    """Sum precipitation inside a real timestamp window.

    Select entries by an actual elapsed UTC window rather than assuming
    one row per hour. This also supports three-hour provider intervals and
    avoids stretching/shrinking the window across a local DST transition.
    """
    dated: list[tuple[datetime, dict[str, Any]]] = []
    for item in forecast:
        raw = item.get("datetime")
        if not raw:
            continue
        try:
            value = _forecast_datetime(str(raw).replace("Z", "+00:00"))
        except ValueError:
            continue
        dated.append((value, item))
    if not dated:
        return (
            sum_forecast_rain(
                forecast, hours, probability_adjusted=probability_adjusted
            )
            if now is None
            else None
        )
    start = now or min(stamp for stamp, _ in dated)
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    start = start.astimezone(timezone.utc)
    end = start + timedelta(hours=hours)
    selected: dict[datetime, dict[str, Any]] = {}
    for stamp, item in dated:
        stamp = stamp.astimezone(timezone.utc)
        if not start <= stamp < end:
            continue
        if stamp in selected:
            # Repeated identical rows must not double count rain. Conflicting
            # rows make the amount unknown instead of depending on row order.
            previous = selected[stamp]
            if any(
                previous.get(key) != item.get(key)
                for key in (
                    "precipitation",
                    "native_precipitation",
                    "precipitation_probability",
                )
            ):
                return None
        else:
            selected[stamp] = item
    return sum_forecast_rain(
        list(selected.values()),
        len(selected),
        probability_adjusted=probability_adjusted,
    )


def _daily_forecast_window(
    forecast: list[dict[str, Any]],
    reference: datetime | date,
    days: int = 3,
) -> list[dict[str, Any]]:
    """Select consecutive local dates, ignoring expired and conflicting rows.

    A provider may repeat a day or return rows out of order. Neither duplicate
    nor undated records establish coverage. Stop at the first missing date.
    """
    if isinstance(reference, datetime):
        today = reference.date()
        zone = reference.tzinfo or timezone.utc
    else:
        today = reference
        zone = timezone.utc
    by_day: dict[date, dict[str, Any]] = {}
    conflicts: set[date] = set()
    for item in forecast:
        raw = item.get("datetime")
        if not raw:
            continue
        try:
            stamp = _forecast_datetime(str(raw).replace("Z", "+00:00"))
            day = stamp.astimezone(zone).date()
        except (TypeError, ValueError, OverflowError):
            continue
        if not today <= day < today + timedelta(days=days):
            continue
        if day in by_day and by_day[day] != item:
            conflicts.add(day)
        else:
            by_day[day] = item
    result = []
    for offset in range(days):
        day = today + timedelta(days=offset)
        if day not in by_day or day in conflicts:
            break
        result.append(by_day[day])
    return result


def forecast_coverage_hours(
    hourly_forecast: list[dict[str, Any]],
    daily_forecast: list[dict[str, Any]],
    maximum_hours: int = 72,
    now: datetime | None = None,
) -> int:
    """Return the approximate future period covered by available forecasts.

    Count contiguous future timestamps, not disconnected distant rows.
    Daily rows provide an approximate fallback span. Coverage describes
    available forecast duration, not guaranteed accuracy or complete fields.
    """
    timestamps: list[datetime] = []
    for item in hourly_forecast:
        try:
            timestamps.append(
                _forecast_datetime(str(item["datetime"]).replace("Z", "+00:00"))
            )
        except (KeyError, TypeError, ValueError):
            continue
    had_timestamps = bool(timestamps)
    timestamps.sort()
    if timestamps and now is not None:
        reference = now
        if reference.tzinfo is None and timestamps[0].tzinfo is not None:
            reference = reference.replace(tzinfo=timestamps[0].tzinfo)
        elif reference.tzinfo is not None and timestamps[0].tzinfo is None:
            timestamps = [
                timestamp.replace(tzinfo=reference.tzinfo) for timestamp in timestamps
            ]
        timestamps = [timestamp for timestamp in timestamps if timestamp >= reference]
    if timestamps:
        intervals = sorted(
            (current - previous).total_seconds() / 3600
            for previous, current in pairwise(timestamps)
            if current > previous
        )
        step = min(3.0, max(1.0, intervals[0])) if intervals else 1.0
        reference = now or timestamps[0]
        if reference.tzinfo is None and timestamps[0].tzinfo is not None:
            reference = reference.replace(tzinfo=timestamps[0].tzinfo)
        elif reference.tzinfo is not None and timestamps[0].tzinfo is None:
            timestamps = [
                stamp.replace(tzinfo=reference.tzinfo) for stamp in timestamps
            ]
        if timestamps[0] - reference > timedelta(hours=step):
            hourly_coverage = 0
        else:
            contiguous_end = timestamps[0]
            for timestamp in timestamps[1:]:
                if timestamp - contiguous_end > timedelta(hours=step * 1.5):
                    break
                contiguous_end = timestamp
            hourly_coverage = min(
                maximum_hours,
                int((contiguous_end - timestamps[0]).total_seconds() / 3600 + step),
            )
    elif had_timestamps:
        hourly_coverage = 0
    else:
        # Undated legacy inputs can only support an approximate count when
        # there is no reference time to establish actual future coverage.
        hourly_coverage = min(maximum_hours, len(hourly_forecast)) if now is None else 0
    daily_rows = (
        _daily_forecast_window(daily_forecast, now, math.ceil(maximum_hours / 24))
        if now is not None
        else daily_forecast
    )
    daily_coverage = min(maximum_hours, len(daily_rows) * 24)
    return max(hourly_coverage, daily_coverage)


def next_forecast_rain_at(
    forecast: list[dict[str, Any]], now: datetime | None = None
) -> str | None:
    """Return the timestamp of the next meaningful hourly precipitation."""
    dated: list[tuple[datetime, dict[str, Any]]] = []
    undated: list[dict[str, Any]] = []
    for item in forecast:
        raw = item.get("datetime")
        if not raw:
            undated.append(item)
            continue
        try:
            dated.append((_forecast_datetime(str(raw).replace("Z", "+00:00")), item))
        except ValueError:
            continue
    dated.sort(key=lambda value: value[0])
    if now is not None and dated:
        reference = now
        if reference.tzinfo is None and dated[0][0].tzinfo is not None:
            reference = reference.replace(tzinfo=dated[0][0].tzinfo)
        elif reference.tzinfo is not None and dated[0][0].tzinfo is None:
            dated = [
                (timestamp.replace(tzinfo=reference.tzinfo), item)
                for timestamp, item in dated
            ]
        dated = [
            (timestamp, item) for timestamp, item in dated if timestamp >= reference
        ]
    for _timestamp, item in dated:
        value = item.get("precipitation", item.get("native_precipitation"))
        if value is None:
            continue
        try:
            if float(value) >= 0.1:
                timestamp = item.get("datetime")
                return str(timestamp) if timestamp else None
        except (TypeError, ValueError):
            continue
    for item in undated:
        value = item.get("precipitation", item.get("native_precipitation"))
        if value is None:
            continue
        try:
            if float(value) >= 0.1:
                return None
        except (TypeError, ValueError):
            continue
    return None


def recommended_watering_window(
    forecast: list[dict[str, Any]],
    now: datetime,
    *,
    wind_speed_unit: str = "m/s",
) -> dict[str, Any]:
    """Choose a cool, calm and dry forecast hour for watering.

    Reject wet, freezing, invalid or windy candidates, and rank usable
    future hours by local time, temperature and wind. Return a one-hour
    elapsed window plus its reason; the controller must still validate
    current observations and local schedule before starting.
    """
    candidates: list[tuple[float, datetime, dict[str, Any], float | None]] = []
    for item in forecast:
        raw_timestamp = item.get("datetime")
        if not raw_timestamp:
            continue
        try:
            timestamp = _forecast_datetime(str(raw_timestamp).replace("Z", "+00:00"))
        except ValueError:
            continue
        reference = now
        if timestamp.tzinfo is not None and reference.tzinfo is not None:
            timestamp = timestamp.astimezone(reference.tzinfo)
        elif timestamp.tzinfo is not None:
            reference = reference.replace(tzinfo=timestamp.tzinfo)
        elif reference.tzinfo is not None:
            timestamp = timestamp.replace(tzinfo=reference.tzinfo)
        actual_start = timestamp.astimezone(timezone.utc)
        actual_now = reference.astimezone(timezone.utc)
        actual_end = actual_start + timedelta(hours=1)
        if actual_start > actual_now + timedelta(hours=48) or actual_end <= actual_now:
            continue
        raw_precipitation = item.get("precipitation", item.get("native_precipitation"))
        if raw_precipitation is None:
            continue
        try:
            precipitation = float(raw_precipitation)
            if not math.isfinite(precipitation) or precipitation < 0:
                continue
        except (TypeError, ValueError):
            continue
        try:
            probability = max(
                0.0, min(100.0, float(item.get("precipitation_probability", 0)))
            )
        except (TypeError, ValueError):
            probability = 0.0
        if precipitation >= 0.2 or probability >= 50:
            continue
        try:
            temperature = float(item["temperature"])
        except (KeyError, TypeError, ValueError):
            continue
        try:
            wind = float(item["wind_speed"])
        except (KeyError, TypeError, ValueError):
            continue
        normalized_unit = wind_speed_unit.lower()
        if "km/h" in normalized_unit or "kmh" in normalized_unit:
            wind /= 3.6
        elif "mph" in normalized_unit:
            wind *= 0.44704
        elif "kn" in normalized_unit:
            wind *= 0.514444
        if (
            wind < 0
            or temperature <= 0
            or not math.isfinite(wind)
            or (temperature is not None and not math.isfinite(temperature))
            or wind > 6
        ):
            continue
        hour_penalty = abs(timestamp.hour + timestamp.minute / 60 - 6)
        if not 4 <= timestamp.hour < 10:
            hour_penalty += 5
        temperature_penalty = max(0.0, (temperature or 18.0) - 24) * 0.8
        score = hour_penalty + wind * 1.5 + temperature_penalty + probability / 25
        if actual_start <= actual_now < actual_end:
            score -= 100
        candidates.append((score, timestamp, item, wind))
    if not candidates:
        return {
            "start": None,
            "end": None,
            "reason": "no_suitable_window",
            "temperature": None,
            "wind_speed_m_s": None,
        }
    _, start, item, selected_wind = min(candidates, key=lambda candidate: candidate[0])
    try:
        selected_temperature: float | None = round(float(item["temperature"]), 1)
    except (KeyError, TypeError, ValueError):
        selected_temperature = None
    return {
        "start": start.isoformat(),
        "end": (start.astimezone(timezone.utc) + timedelta(hours=1))
        .astimezone(start.tzinfo)
        .isoformat(),
        "reason": "cool_calm_dry_period"
        if 4 <= start.hour < 10
        else "best_available_period",
        "temperature": selected_temperature,
        "wind_speed_m_s": round(selected_wind, 1)
        if selected_wind is not None
        else None,
    }


def precipitation_rate_amounts(
    *,
    rate_mm_per_hour: float,
    now: datetime,
    last_sample: datetime | None,
    maximum_hours: float = 2.0,
    day_start: datetime | None = None,
) -> tuple[float, float]:
    """Return total and current-day rain represented by a rate sample.

    Integrate a rate only over a bounded elapsed sample interval. Split
    the part belonging to the current local day from the full interval;
    the first reading has no known preceding interval to integrate.
    """
    if last_sample is None:
        return 0.0, 0.0
    elapsed_hours = min(
        maximum_hours,
        max(0.0, (now - last_sample).total_seconds() / 3600),
    )
    amount = max(0.0, rate_mm_per_hour) * elapsed_hours
    midnight = day_start or now.replace(hour=0, minute=0, second=0, microsecond=0)
    current_day_hours = min(
        elapsed_hours,
        max(0.0, (now - midnight).total_seconds() / 3600),
    )
    return amount, max(0.0, rate_mm_per_hour) * current_day_hours
