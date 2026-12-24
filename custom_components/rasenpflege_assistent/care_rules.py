"""Calculate fertilizing and overall lawn-care recommendations.

File: custom_components/rasenpflege_assistent/care_rules.py

Pure calculations do not call Home Assistant services or control devices.
"""

from __future__ import annotations

import math
from calendar import monthrange
from datetime import date
from typing import Any


def days_since(value: date | None, today: date) -> int | None:
    """Return full days since a date."""
    if value is None:
        return None
    return max(0, (today - value).days)


def next_lawn_action(
    *,
    watering_status: str,
    fertilizing_recommended: bool,
    mower_status: str,
) -> str:
    """Return the single most useful next lawn-care action.

    Choose one primary action from the calculated watering, fertilizing
    and mowing states. Inputs already contain the detailed safety/quality
    decisions, so this helper does not independently start any equipment.
    """
    if watering_status == "water_now":
        return "water_lawn"
    if watering_status == "water_soon":
        return "prepare_watering"
    if watering_status == "wait_for_rain":
        return "wait_for_rain"
    if mower_status == "start_mower":
        return "start_mower"
    if mower_status == "winter_off":
        return "winterize_mower"
    if fertilizing_recommended:
        return "fertilize_lawn"
    if mower_status in {"mow_regularly", "mow_less", "reduce_mowing"}:
        return "mow_lawn"
    if mower_status in {"pause_wet", "pause_frost"}:
        return "wait_to_mow"
    if mower_status == "collecting_data":
        return "collecting_data"
    return "no_action"


def _window(
    today: date,
    start_month: int,
    start_day: int,
    end_month: int,
    end_day: int,
) -> str:
    """Return a human-readable fertilizing window."""
    year = today.year
    end = date(year, end_month, min(end_day, monthrange(year, end_month)[1]))
    if today > end:
        year += 1
    return (
        f"{start_day:02d}.{start_month:02d}.{year}–{end_day:02d}.{end_month:02d}.{year}"
    )


def _next_fertilizing_window(today: date) -> str:
    """Return the current or next advertised seasonal window."""
    for start_month, start_day, end_month, end_day in (
        (3, 15, 4, 30),
        (5, 15, 6, 30),
        (9, 1, 10, 15),
    ):
        if today <= date(today.year, end_month, end_day):
            return _window(today, start_month, start_day, end_month, end_day)
    return _window(today, 3, 15, 4, 30)


def fertilizing_recommendation(
    *,
    today: date,
    gts: float,
    area_m2: float,
    lawn_type: str,
    last_fertilizing: date | None,
    growth: str | None = None,
    gts_complete: bool = True,
    current_temperature: float | None = None,
    soil_temperature: float | None = None,
    soil_moisture_percent: float | None = None,
) -> dict[str, Any]:
    """Return seasonal NPK type and product quantity recommendation.

    Use vegetation phase, season, temperature and time since the last
    application to choose a fertilizer recommendation. NPK and dose are
    guidance values; area scales grams/m² into the total kilograms. When
    growth evidence is supplied, require usable air temperature and modeled
    root-zone water before recommending a dose. The water percentage is
    plant-available capacity, so a high value is a precautionary signal and
    does not establish physical waterlogging.
    """
    elapsed = days_since(last_fertilizing, today)
    month = today.month
    reasons: list[str] = []

    dose = 30.0
    if lawn_type == "play":
        dose = 35.0
    elif lawn_type == "ornamental":
        dose = 25.0
    elif lawn_type == "shade":
        dose = 22.0

    due = False
    status = "not_due"
    npk = "–"
    next_window = "–"

    frost = any(
        value is not None and math.isfinite(value) and value <= 0
        for value in (current_temperature, soil_temperature)
    )
    unsafe_growth = growth in {
        "collecting_data",
        "winter_dormancy",
        "heat_drought_stress",
    }

    if frost or unsafe_growth:
        status = "postpone_fertilizing_frost" if frost else "wait_for_growth"
        reasons.append("care_wait_frost" if frost else "wait_for_growth")
        next_window = _next_fertilizing_window(today)
    elif month in (3, 4):
        npk = "20-5-8"
        next_window = _window(today, 3, 15, 4, 30)
        if today < date(today.year, 3, 15):
            reasons.append("outside_fertilizing_season")
        elif not gts_complete or not math.isfinite(gts):
            status = "wait_for_growth"
            reasons.append("gts_incomplete")
        elif gts < 200:
            status = "wait_for_growth"
            reasons.append("gts_below_200")
        elif elapsed is None or elapsed >= 42:
            due = True
            status = "spring_fertilizing_recommended"
            reasons.append("gts_reached_200")
        else:
            status = "spring_fertilizing_recorded"
    elif month in (5, 6):
        npk = "20-5-8"
        next_window = _window(today, 5, 15, 6, 30)
        if today < date(today.year, 5, 15):
            reasons.append("outside_fertilizing_season")
        elif not gts_complete or not math.isfinite(gts):
            status = "wait_for_growth"
            reasons.append("gts_incomplete")
        elif gts < 200:
            status = "wait_for_growth"
            reasons.append("gts_below_200")
        elif elapsed is None or elapsed >= 56:
            due = True
            status = "summer_fertilizing_recommended"
            reasons.append("main_growth_and_interval_reached")
        else:
            status = "fertilizing_not_due_yet"
    elif month in (7, 8):
        npk = "15-5-15"
        next_window = _next_fertilizing_window(today)
        status = "fertilize_only_if_needed"
        reasons.append("avoid_nitrogen_during_heat_or_drought")
    elif month in (9, 10):
        npk = "8-4-15"
        next_window = _window(today, 9, 1, 10, 15)
        if today > date(today.year, 10, 15):
            next_window = _next_fertilizing_window(today)
            reasons.append("outside_fertilizing_season")
        elif elapsed is None or elapsed >= 42:
            due = True
            status = "autumn_fertilizing_recommended"
            reasons.append("potassium_supports_winter_hardiness")
        else:
            status = "autumn_fertilizing_recorded"
    else:
        npk = "–"
        next_window = _next_fertilizing_window(today)
        reasons.append("outside_fertilizing_season")

    # Apply environmental checks only when a seasonal dose would otherwise
    # be due. Legacy standalone calls without growth evidence remain usable.
    if due:
        temperature_unknown = current_temperature is None or not math.isfinite(
            current_temperature
        )
        moisture_unknown = (
            soil_moisture_percent is None
            or not math.isfinite(soil_moisture_percent)
            or not 0 <= soil_moisture_percent <= 100
        )
        if (
            (
                (
                    growth is not None
                    or current_temperature is not None
                    or soil_temperature is not None
                    or soil_moisture_percent is not None
                )
                and (temperature_unknown or moisture_unknown)
            )
            or (soil_temperature is not None and not math.isfinite(soil_temperature))
            or not math.isfinite(area_m2)
            or area_m2 <= 0
        ):
            due = False
            status = "fertilizing_data_unavailable"
            reasons.insert(0, "fertilizing_data_unavailable")
        elif current_temperature is not None and current_temperature >= 28:
            due = False
            status = "postpone_fertilizing_heat"
            reasons.insert(0, "postpone_fertilizing_above_28c")
        elif soil_moisture_percent is not None and soil_moisture_percent >= 95:
            due = False
            status = "postpone_fertilizing_wet"
            reasons.insert(0, "fertilizing_high_soil_water")
        elif soil_moisture_percent is not None and soil_moisture_percent < 35:
            due = False
            status = "water_before_fertilizing"
            reasons.insert(0, "avoid_fertilizing_dry_lawn")

    if elapsed is not None:
        reasons.append("last_fertilizing_known")
    else:
        reasons.append("last_fertilizing_unknown")

    product_kg = round(dose * area_m2 / 1000, 2) if due else 0.0
    return {
        "recommended": due,
        "status": status,
        "npk": npk,
        "dose": dose if due else 0.0,
        "total_kg": product_kg,
        "reasons": reasons,
        "next_window": next_window,
    }


def lawn_status(
    *,
    growth: str,
    watering_status: str,
    fertilizing_due: bool,
    mower_status: str,
) -> str:
    """Return a concise overall lawn status."""
    if growth == "collecting_data":
        return "collecting_data"
    if growth == "heat_drought_stress":
        return "drought_stress"
    if watering_status == "water_now":
        return "water_now"
    if watering_status == "water_soon":
        return "water_soon"
    if watering_status == "wait_for_rain":
        return "wait_for_rain"
    if fertilizing_due:
        return "fertilizing_recommended"
    if mower_status in {"start_mower", "mow_regularly", "mow_less", "reduce_mowing"}:
        return "mowing_recommended"
    if growth == "winter_dormancy":
        return "winter_dormancy"
    if growth in {"first_awakening", "sustained_growth_start"}:
        return "early_spring"
    return "good_condition"
