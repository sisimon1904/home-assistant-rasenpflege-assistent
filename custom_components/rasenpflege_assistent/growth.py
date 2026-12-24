"""Seasonal lawn growth assessment based on observed temperature history.

File: custom_components/rasenpflege_assistent/growth.py

Temperature thresholds are conservative guidance for temperate lawns. A
single warm day and a retained summer state cannot start the spring season.
Daily observations refer to completed local days with sufficient samples.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from statistics import fmean
from typing import Any, TypedDict


class GrowthResult(TypedDict):
    """Explain the growth decision and its actual temperature input."""

    status: str
    temperature: float | None
    source: str
    history_days: int
    reason: str
    season: str
    outdoor_mean_7d: float | None


def _finite(value: object) -> float | None:
    """Accept only finite numeric observations."""
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        return None
    return float(value) if math.isfinite(value) else None


def evaluate_growth(
    *,
    today: date,
    gts: float,
    gts_complete: bool,
    air_temperature: float | None,
    soil_temperature: float | None,
    soil_moisture_percent: float,
    mower_started_year: int | None,
    previous_state: str | None,
    daily_history: list[dict[str, Any]],
    air_source: str = "outdoor",
) -> GrowthResult:
    """Evaluate a temperate lawn using recent, dated daily observations.

    Daily means must come from the same outdoor source and cover at least
    half a day of regular sampling. Soil temperature is an additional current
    constraint, never a substitute for evidence of sustained outdoor warmth.
    """
    month = today.month
    season = (
        "winter"
        if month in (12, 1, 2)
        else "spring"
        if month in (3, 4, 5)
        else "summer"
        if month in (6, 7, 8)
        else "autumn"
    )
    air = _finite(air_temperature)
    soil = _finite(soil_temperature)
    entries: dict[date, tuple[float, float | None]] = {}
    for item in daily_history:
        if not isinstance(item, dict) or item.get("source") != air_source:
            continue
        try:
            day = date.fromisoformat(item["date"])
        except (KeyError, TypeError, ValueError):
            continue
        mean = _finite(item.get("mean"))
        if mean is None or not today - timedelta(days=7) <= day < today:
            continue
        entries[day] = (mean, _finite(item.get("minimum")))
    # Only consecutive recent completed days can demonstrate persistence.
    recent: list[tuple[float, float | None]] = []
    for offset in range(1, 8):
        record = entries.get(today - timedelta(days=offset))
        if record is None:
            break
        recent.append(record)
    mean = round(fmean(row[0] for row in recent), 1) if recent else air
    used = soil if soil is not None else mean
    source = (
        "soil"
        if soil is not None
        else "outdoor_history"
        if recent
        else "outdoor_current"
    )

    def result(status: str, reason: str) -> GrowthResult:
        return {
            "status": status,
            "temperature": used,
            "source": source,
            "history_days": len(recent),
            "reason": reason,
            "season": season,
            "outdoor_mean_7d": mean if len(recent) == 7 else None,
        }

    if air is None:
        return result("collecting_data", "outdoor_temperature_unavailable")
    if air <= 0 or (soil is not None and soil <= 0):
        return result("winter_dormancy", "frost")
    if used is None or used < 7 and season == "winter":
        return result("winter_dormancy", "winter_cold")
    if used < (6 if previous_state == "winter_dormancy" else 5):
        return result("winter_dormancy", "cold_temperature")
    if season == "winter":
        if (
            month == 2
            and gts_complete
            and gts >= 80
            and len(recent) >= 5
            and all(row[0] >= 5 for row in recent[:5])
        ):
            return result("first_awakening", "late_winter_awakening")
        return result("slow_growth", "winter_slow_growth")
    if season == "autumn" and used < (
        11 if previous_state == "autumn_slowdown" else 10
    ):
        return result("autumn_slowdown", "autumn_cooling")
    if (
        soil_moisture_percent < (25 if previous_state == "heat_drought_stress" else 20)
        and used >= 8
        and season != "autumn"
    ):
        return result("heat_drought_stress", "dry_soil")
    # Require a complete or explicitly configured baseline for a spring start.
    if season == "spring" and (not gts_complete or gts < 200):
        return result(
            "first_awakening",
            "spring_gts_incomplete"
            if not gts_complete
            else "spring_gts_below_threshold",
        )
    # Require five complete recent days of warmth before active growth.
    # A previous active state can use a slightly lower exit threshold.
    threshold = 7 if previous_state == "active_growth" else 8
    warm = len(recent) >= 5 and all(row[0] >= threshold for row in recent[:5])
    recent_frost = any(row[1] is not None and row[1] <= 0 for row in recent[:3])
    if used >= threshold and warm and not recent_frost:
        if season == "spring" and mower_started_year != today.year:
            return result("sustained_growth_start", "spring_sustained_growth")
        return result("active_growth", "sustained_warmth")
    if season == "spring" and used >= 5:
        return result("first_awakening", "spring_warmth_not_sustained")
    return result(
        "slow_growth", "recent_frost" if recent_frost else "warmth_not_sustained"
    )


# Compatibility helpers for callers using the original calculation API.


def grassland_temperature_increment(day: date, mean_temperature: float) -> float:
    """Return the weighted GTS contribution for one day.

    Positive daily mean temperatures count with January/February weights
    of 0.5/0.75 and weight 1 from March onwards. The coordinator accumulates
    these contributions and separately records missing daily observations.
    """
    if mean_temperature <= 0:
        return 0.0
    if day.month == 1:
        factor = 0.5
    elif day.month == 2:
        factor = 0.75
    else:
        factor = 1.0
    return mean_temperature * factor


def growth_state(
    *,
    today: date,
    gts: float,
    growth_temperature: float | None,
    soil_moisture_percent: float,
    mower_started_year: int | None,
    previous_state: str | None = None,
) -> str:
    """Classify the vegetation phase of the lawn.

    Season, temperature, GTS and soil water determine a stable phase code.
    Different entry/exit thresholds provide hysteresis so minor sensor
    fluctuations do not repeatedly switch growth recommendations.
    """
    if growth_temperature is None:
        return "collecting_data"
    winter_limit = 6 if previous_state == "winter_dormancy" else 5
    if growth_temperature < winter_limit or (
        today.month in (11, 12, 1, 2) and growth_temperature < 7
    ):
        return "winter_dormancy"
    # Compatibility callers lack the dated observations required to establish
    # sustained growth. Winter warmth can therefore only imply slow growth.
    if today.month in (12, 1, 2):
        return "slow_growth"
    drought_limit = 25 if previous_state == "heat_drought_stress" else 20
    if (
        today.month in range(3, 11)
        and soil_moisture_percent < drought_limit
        and growth_temperature >= 8
    ):
        return "heat_drought_stress"
    autumn_limit = 11 if previous_state == "autumn_slowdown" else 10
    if today.month in (9, 10, 11) and growth_temperature < autumn_limit:
        return "autumn_slowdown"
    if today.month <= 5 and gts < 200:
        if growth_temperature >= 5 or gts >= 80:
            return "first_awakening"
        return "winter_dormancy"
    if (
        today.month in (2, 3, 4, 5)
        and gts >= 200
        and growth_temperature >= 8
        and mower_started_year != today.year
    ):
        return "sustained_growth_start"
    active_limit = 7 if previous_state == "active_growth" else 8
    if growth_temperature >= active_limit:
        return "active_growth"
    return "slow_growth"
