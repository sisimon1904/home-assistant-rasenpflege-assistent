"""Calculate irrigation recommendations from weather and soil evidence.

File: custom_components/rasenpflege_assistent/watering.py

Pure calculations do not call Home Assistant services or control devices.
"""

from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any

from .care_rules import days_since
from .weather import (
    _daily_forecast_window,
    _forecast_datetime,
    forecast_coverage_hours,
    next_forecast_rain_at,
    sum_forecast_rain,
    sum_hourly_forecast_rain,
)


def watering_recommendation(
    *,
    today: date,
    area_m2: float,
    sun_exposure: str,
    soil_type: str,
    current_temperature: float | None,
    forecast: list[dict[str, Any]],
    last_watering: date | None,
    hourly_forecast: list[dict[str, Any]] | None = None,
    soil_temperature: float | None = None,
    soil_moisture_percent: float | None = None,
    soil_water_mm: float | None = None,
    soil_capacity_mm: float | None = None,
    growth: str | None = None,
    now: datetime | None = None,
    expected_et_24h_mm: float = 0.0,
    rain_efficiency: float = 0.8,
) -> dict[str, Any]:
    """Calculate a conservative weather-based watering recommendation.

    Prefer sufficiently covered hourly rain, otherwise use daily totals.
    Combine soil deficit, expected ET and effective rain with seasonal
    constraints. All branches include reasons and confidence so unknown
    inputs are visible rather than silently treated as dry/calm weather.
    """
    hourly_forecast = hourly_forecast or []
    # Runtime forecasts must cover consecutive local dates. Preserve the
    # undated, standalone helper API when no reference time was supplied.
    if now is not None or any(item.get("datetime") for item in forecast):
        forecast = _daily_forecast_window(forecast, now or today)
    coverage_hours = forecast_coverage_hours(hourly_forecast, forecast, now=now)
    hourly_coverage_hours = forecast_coverage_hours(hourly_forecast, [], now=now)
    daily_rain = sum_forecast_rain(forecast, 3)
    rain_24h = (
        sum_hourly_forecast_rain(hourly_forecast, 24, now)
        if hourly_coverage_hours >= 24
        else None
    )
    rain_48h = (
        sum_hourly_forecast_rain(hourly_forecast, 48, now)
        if hourly_coverage_hours >= 48
        else None
    )
    rain_72h = (
        sum_hourly_forecast_rain(hourly_forecast, 72, now)
        if hourly_coverage_hours >= 72
        else None
    )
    if rain_24h is None and forecast:
        rain_24h = sum_forecast_rain(forecast, 1)
    if rain_48h is None and len(forecast) >= 2:
        rain_48h = sum_forecast_rain(forecast, 2)
    if rain_72h is None and len(forecast) >= 3:
        rain_72h = daily_rain
    rain: float | None
    if rain_72h is not None:
        rain = rain_72h
    elif rain_48h is not None:
        rain = rain_48h
    else:
        rain = rain_24h
    probability_adjusted_rain_24h = (
        sum_hourly_forecast_rain(hourly_forecast, 24, now, probability_adjusted=True)
        if hourly_coverage_hours >= 24
        else None
    )
    if probability_adjusted_rain_24h is None and forecast:
        probability_adjusted_rain_24h = sum_forecast_rain(
            forecast, 1, probability_adjusted=True
        )
    probability_adjusted_rain = (
        sum_hourly_forecast_rain(
            hourly_forecast,
            72 if hourly_coverage_hours >= 72 else 48,
            now,
            probability_adjusted=True,
        )
        if hourly_coverage_hours >= 48
        else None
    )
    if probability_adjusted_rain is None and forecast:
        probability_adjusted_rain = sum_forecast_rain(
            forecast, min(3, len(forecast)), probability_adjusted=True
        )
    elapsed = days_since(last_watering, today)
    month = today.month

    frost = any(
        value is not None and math.isfinite(value) and value <= 0
        for value in (current_temperature, soil_temperature)
    )
    temperature_unknown = current_temperature is None or not math.isfinite(
        current_temperature
    )
    if (
        frost
        or temperature_unknown
        or growth == "winter_dormancy"
        or month in (12, 1, 2)
        or (growth is None and month not in (4, 5, 6, 7, 8, 9, 10))
    ):
        return {
            "recommended": False,
            "status": "season_pause",
            "mm": 0.0,
            "liters": 0.0,
            "reasons": [
                "frost"
                if frost
                else "weather_unavailable"
                if temperature_unknown
                else "outside_watering_season"
            ],
            "rain": rain,
            "rain_24h": rain_24h,
            "rain_48h": rain_48h,
            "rain_72h": rain_72h,
            "next_rain_at": next_forecast_rain_at(hourly_forecast, now),
            "hours_until_rain": None,
            "effective_rain_24h": 0.0,
            "probability_adjusted_rain_24h": probability_adjusted_rain_24h,
            "expected_et_24h": round(max(0.0, expected_et_24h_mm), 1),
            "forecast_72h_estimated": (
                hourly_coverage_hours < 72 and rain_72h is not None
            ),
            "forecast_coverage_hours": coverage_hours,
            "confidence": (
                "high"
                if hourly_coverage_hours >= 24 and rain_24h is not None
                else "medium"
                if rain is not None
                else "low"
            ),
        }

    interval = 7
    target_mm = 15.0
    if soil_type == "sandy":
        interval = 4
        target_mm = 10.0
    elif soil_type == "clayey":
        interval = 9
        target_mm = 15.0

    if sun_exposure == "sunny":
        interval -= 1
    elif sun_exposure == "shade":
        interval += 2
        target_mm = max(10.0, target_mm - 3.0)

    hot = current_temperature is not None and current_temperature >= 28.0
    if hot:
        interval = max(3, interval - 2)

    deficit = target_mm
    if soil_water_mm is not None and soil_capacity_mm:
        target_water = soil_capacity_mm * 0.8
        deficit = max(0.0, target_water - soil_water_mm)
        target_mm = min(20.0, max(5.0, round(deficit))) if deficit > 0 else 0.0
    next_rain = next_forecast_rain_at(hourly_forecast, now)
    hours_until_rain: float | None = None
    if next_rain and now is not None:
        try:
            rain_at = _forecast_datetime(next_rain.replace("Z", "+00:00"))
            reference = now
            if reference.tzinfo is None and rain_at.tzinfo is not None:
                reference = reference.replace(tzinfo=rain_at.tzinfo)
            elif reference.tzinfo is not None and rain_at.tzinfo is None:
                rain_at = rain_at.replace(tzinfo=reference.tzinfo)
            hours_until_rain = max(0.0, (rain_at - reference).total_seconds() / 3600)
        except ValueError:
            pass
    # Calendar-day totals may include rain that has already fallen. They
    # remain visible as estimates, but cannot suppress a current watering
    # recommendation without a sufficiently covered rolling hourly window.
    decision_rain_24h = (
        probability_adjusted_rain_24h
        if now is None or hourly_coverage_hours >= 24
        else None
    )
    effective_rain_24h = (
        max(0.0, decision_rain_24h) * max(0.0, min(1.0, rain_efficiency))
        if decision_rain_24h is not None
        else 0.0
    )
    near_term_need = max(0.0, deficit + max(0.0, expected_et_24h_mm))
    enough_rain_24h = rain_24h is not None and effective_rain_24h >= min(
        8.0, max(3.0, near_term_need)
    )
    enough_later_rain = (
        (now is None or hourly_coverage_hours >= 48)
        and (soil_moisture_percent is None or soil_moisture_percent >= 35.0)
        and probability_adjusted_rain is not None
        and probability_adjusted_rain * max(0.0, min(1.0, rain_efficiency)) >= 8.0
    )
    enough_rain = enough_rain_24h or enough_later_rain

    due_by_time = elapsed is None or elapsed >= interval
    if soil_moisture_percent is None:
        water_now = due_by_time
        water_soon = False
    else:
        critical = soil_moisture_percent < 25.0
        rain_very_soon = hours_until_rain is not None and hours_until_rain <= 12
        water_now = soil_moisture_percent < 35.0 and not (
            critical and rain_very_soon and enough_rain_24h
        )
        water_soon = (
            soil_moisture_percent < 45.0
            or (due_by_time and soil_moisture_percent < 55.0)
        ) and not water_now

    recommended = water_now and not enough_rain

    reasons: list[str] = []
    if elapsed is None:
        reasons.append("last_watering_unknown")
    else:
        reasons.append("last_watering_known")
    if rain is None:
        reasons.append("forecast_precipitation_unavailable")
    elif enough_rain:
        reasons.append("sufficient_rain_forecast")
    else:
        reasons.append("insufficient_rain_forecast")
    if hot:
        reasons.append("heat_increases_water_demand")
    if soil_moisture_percent is not None:
        reasons.append("modeled_soil_moisture_used")

    adjusted_deficit = max(0.0, near_term_need - effective_rain_24h)
    adjusted_amount = (
        min(20.0, max(5.0, round(adjusted_deficit))) if adjusted_deficit > 0 else 0.0
    )
    if enough_rain and (water_now or water_soon):
        status = "wait_for_rain"
        mm = 0.0
    elif recommended:
        status = "water_now"
        mm = adjusted_amount or target_mm
    elif water_soon:
        status = "water_soon"
        mm = adjusted_amount or target_mm
    else:
        status = "not_due"
        mm = 0.0

    return {
        "recommended": recommended,
        "status": status,
        "mm": mm,
        "liters": round(mm * area_m2),
        "reasons": reasons,
        "rain": rain,
        "rain_24h": rain_24h,
        "rain_48h": rain_48h,
        "rain_72h": rain_72h,
        "next_rain_at": next_rain,
        "hours_until_rain": (
            round(hours_until_rain, 1) if hours_until_rain is not None else None
        ),
        "effective_rain_24h": round(effective_rain_24h, 1),
        "probability_adjusted_rain_24h": probability_adjusted_rain_24h,
        "expected_et_24h": round(max(0.0, expected_et_24h_mm), 1),
        "forecast_72h_estimated": (hourly_coverage_hours < 72 and rain_72h is not None),
        "forecast_coverage_hours": coverage_hours,
        "confidence": (
            "high"
            if hourly_coverage_hours >= 24
            and rain_24h is not None
            and elapsed is not None
            else "medium"
            if rain is not None and elapsed is not None
            else "low"
        ),
    }
