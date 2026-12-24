"""Calculate root-zone water balance and reference evapotranspiration.

File: custom_components/rasenpflege_assistent/soil_model.py

Pure calculations do not call Home Assistant services or control devices.
"""

from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta, timezone

from .diagnostic_types import ModelConfidence, SoilBalance


def assess_soil_confidence(
    *,
    modeled_percent: float,
    measured_percent: float | None,
    rain_known: bool,
    weather_stale: bool,
    model_gap_hours: float,
    method: str,
) -> ModelConfidence:
    """Assess input quality before blending a sensor into the water model.

    A fresh sensor alone does not validate the entire root-zone model. Large
    disagreement requires calibration/source review; missing rain and model
    gaps remain visible even with a sensor. Twenty percentage points is a
    diagnostic rule, not a calibrated uncertainty interval.
    """
    reasons: list[str] = []
    severe: list[str] = []
    if not rain_known:
        severe.append("observed_rain_unknown")
    if weather_stale:
        severe.append("weather_stale")
    if model_gap_hours > 0:
        severe.append("model_interval_gap")
    if method in {"estimated_fallback", "unavailable"}:
        severe.append("evapotranspiration_fallback")
    deviation = (
        round(measured_percent - modeled_percent, 2)
        if measured_percent is not None
        else None
    )
    if deviation is not None and abs(deviation) >= 20:
        severe.append("soil_sensor_model_disagreement")
    if measured_percent is None:
        reasons.append("soil_sensor_not_available")
    if method == "penman_monteith_estimated_radiation":
        reasons.append("solar_radiation_estimated")
    elif method == "hargreaves_samani":
        reasons.append("temperature_based_evapotranspiration")
    reasons = severe + reasons
    return {
        "level": "low" if severe else "medium" if measured_percent is None else "high",
        "reasons": reasons,
        "sensor_deviation_percentage_points": deviation,
        "disagreement_threshold_percentage_points": 20.0,
    }


SOIL_PROFILES = {
    "sandy": {
        "capacity_mm": 22.0,
        "wilting_point_fraction": 0.12,
        "readily_available_fraction": 0.45,
        "infiltration_mm_per_hour": 18.0,
        "interception_mm": 0.25,
    },
    "loamy": {
        "capacity_mm": 40.0,
        "wilting_point_fraction": 0.18,
        "readily_available_fraction": 0.50,
        "infiltration_mm_per_hour": 12.0,
        "interception_mm": 0.35,
    },
    "clayey": {
        "capacity_mm": 46.0,
        "wilting_point_fraction": 0.25,
        "readily_available_fraction": 0.55,
        "infiltration_mm_per_hour": 7.0,
        "interception_mm": 0.45,
    },
}


def soil_capacity(soil_type: str, root_depth_cm: float = 10.0) -> float:
    """Return the approximate plant-available root-zone water in mm.

    Scale the soil profile's plant-available millimeters by root depth
    relative to 10 cm, bounded to the supported model range. The result is
    a bucket capacity estimate, not total geological water storage.
    """
    base = float(SOIL_PROFILES.get(soil_type, SOIL_PROFILES["loamy"])["capacity_mm"])
    return round(base * max(0.5, min(3.0, root_depth_cm / 10.0)), 2)


def soil_profile(soil_type: str) -> dict[str, float]:
    """Return hydrological properties for a lawn root zone."""
    return dict(SOIL_PROFILES.get(soil_type, SOIL_PROFILES["loamy"]))


def extraterrestrial_radiation(day: date, latitude: float) -> float:
    """Return daily extraterrestrial radiation in MJ m-2 day-1.

    Use day-of-year solar geometry and latitude in degrees to estimate
    energy above the atmosphere. Latitude and inverse-cosine arguments are
    bounded to keep the lawn model usable near its supported range.
    """
    day_of_year = day.timetuple().tm_yday
    phi = math.radians(max(-65.0, min(65.0, latitude)))
    dr = 1 + 0.033 * math.cos(2 * math.pi * day_of_year / 365)
    delta = 0.409 * math.sin(2 * math.pi * day_of_year / 365 - 1.39)
    sunset_angle = math.acos(max(-1.0, min(1.0, -math.tan(phi) * math.tan(delta))))
    return (
        24
        * 60
        / math.pi
        * 0.0820
        * dr
        * (
            sunset_angle * math.sin(phi) * math.sin(delta)
            + math.cos(phi) * math.cos(delta) * math.sin(sunset_angle)
        )
    )


def hargreaves_evapotranspiration(
    *, day: date, latitude: float, temperature_min: float, temperature_max: float
) -> float:
    """Estimate reference evapotranspiration using Hargreaves-Samani.

    Temperature extrema and extraterrestrial radiation yield daily ET0
    in millimeters. Radiation is converted to water equivalent before
    applying the empirical coefficient; negative estimates are clipped.
    """
    t_min = min(temperature_min, temperature_max)
    t_max = max(temperature_min, temperature_max)
    t_mean = (t_min + t_max) / 2
    radiation = extraterrestrial_radiation(day, latitude)
    radiation_water_equivalent = radiation * 0.408
    et0 = (
        0.0023
        * (t_mean + 17.8)
        * math.sqrt(max(0.0, t_max - t_min))
        * radiation_water_equivalent
    )
    return round(max(0.0, et0), 2)


def _saturation_vapor_pressure(temperature: float) -> float:
    """Return saturation vapor pressure in kPa."""
    return 0.6108 * math.exp(17.27 * temperature / (temperature + 237.3))


def penman_monteith_evapotranspiration(
    *,
    day: date,
    latitude: float,
    elevation: float,
    temperature_min: float,
    temperature_max: float,
    humidity: float,
    wind_speed_m_s: float,
    cloud_coverage: float,
    pressure_hpa: float | None = None,
    dew_point: float | None = None,
    wind_measurement_height_m: float = 10.0,
) -> float:
    """Estimate daily reference ET with FAO-56 Penman-Monteith inputs.

    Temperatures use Celsius, humidity percent, wind m/s and optional
    pressure hPa. Adjust wind to 2 m height, estimate radiation from clouds,
    then combine energy and aerodynamic terms. Cloud-derived radiation
    makes this an estimate even when other inputs are measured.
    """
    t_min = min(temperature_min, temperature_max)
    t_max = max(temperature_min, temperature_max)
    t_mean = (t_min + t_max) / 2
    relative_humidity = max(1.0, min(100.0, humidity))
    wind = max(0.0, min(25.0, wind_speed_m_s))
    height = max(0.2, wind_measurement_height_m)
    if abs(height - 2.0) > 0.01:
        wind *= 4.87 / math.log(67.8 * height - 5.42)
    clouds = max(0.0, min(100.0, cloud_coverage))

    es = (_saturation_vapor_pressure(t_min) + _saturation_vapor_pressure(t_max)) / 2
    ea = (
        _saturation_vapor_pressure(dew_point)
        if dew_point is not None
        else _saturation_vapor_pressure(t_mean) * relative_humidity / 100
    )
    vapor_pressure_deficit = max(0.0, es - ea)
    delta = 4098 * _saturation_vapor_pressure(t_mean) / (t_mean + 237.3) ** 2
    pressure_kpa = (
        max(80.0, min(110.0, pressure_hpa / 10))
        if pressure_hpa is not None
        else 101.3 * ((293 - 0.0065 * max(-100.0, elevation)) / 293) ** 5.26
    )
    gamma = 0.000665 * pressure_kpa

    ra = extraterrestrial_radiation(day, latitude)
    sunshine_fraction = 1 - clouds / 100
    solar_radiation = ra * (0.25 + 0.5 * sunshine_fraction)
    clear_sky_radiation = max(0.1, (0.75 + 0.00002 * elevation) * ra)
    net_shortwave = (1 - 0.23) * solar_radiation
    cloud_factor = max(
        0.05,
        min(1.0, 1.35 * solar_radiation / clear_sky_radiation - 0.35),
    )
    net_longwave = (
        4.903e-9
        * (((t_max + 273.16) ** 4 + (t_min + 273.16) ** 4) / 2)
        * max(0.05, 0.34 - 0.14 * math.sqrt(max(0.0, ea)))
        * cloud_factor
    )
    net_radiation = max(0.0, net_shortwave - net_longwave)
    numerator = (
        0.408 * delta * net_radiation
        + gamma * (900 / (t_mean + 273)) * wind * vapor_pressure_deficit
    )
    denominator = delta + gamma * (1 + 0.34 * wind)
    return round(max(0.0, numerator / denominator), 2) if denominator else 0.0


def soil_crop_coefficient(
    *, day: date, temperature: float | None, sun_exposure: str
) -> float:
    """Return the existing seasonal lawn coefficient, adjusted for exposure.

    These are model assumptions, not site-calibrated crop measurements.
    When temperature is unavailable, the calendar supplies the seasonal
    estimate. The caller must retain the weather-quality warning.
    """
    growing_season = 3 <= day.month <= 10 and (temperature is None or temperature >= 5)
    base = 0.8 if growing_season else 0.35
    exposure = {"sunny": 1.1, "partial_shade": 1.0, "shade": 0.8}
    return base * exposure.get(sun_exposure, 1.0)


def interval_evapotranspiration(
    *, daily_et_mm: float, end: datetime, interval_hours: float, latitude: float
) -> float:
    """Distribute daily ET with most loss occurring during daylight.

    Assign 85 percent of estimated daily loss to daylight and 15 percent
    to night. Integrate across day/night and local midnight boundaries.
    Clock noon approximates solar noon because longitude is unavailable.
    Elapsed durations use UTC for timezone-aware timestamps, including
    daylight-saving changes. The supplied daily ET is held constant over
    the interval; callers with daily estimates can split at midnight.
    """
    if (
        not math.isfinite(interval_hours)
        or not math.isfinite(daily_et_mm)
        or not math.isfinite(latitude)
        or interval_hours <= 0
        or daily_et_mm <= 0
    ):
        return 0.0
    zone = end.tzinfo

    def instant(value: datetime) -> datetime:
        return value.astimezone(timezone.utc) if zone is not None else value

    last = instant(end)
    cursor = last - timedelta(hours=interval_hours)
    total = 0.0
    phi = math.radians(max(-65.0, min(65.0, latitude)))
    while cursor < last:
        local = cursor.astimezone(zone) if zone is not None else cursor
        day = local.date()
        midnight = datetime.combine(day, time(), tzinfo=zone)
        next_midnight = datetime.combine(day + timedelta(days=1), time(), tzinfo=zone)
        day_of_year = day.timetuple().tm_yday
        delta = 0.409 * math.sin(2 * math.pi * day_of_year / 365 - 1.39)
        angle = math.acos(max(-1.0, min(1.0, -math.tan(phi) * math.tan(delta))))
        daylight_hours = max(1.0, min(23.0, 24 * angle / math.pi))
        noon = datetime.combine(day, time(12), tzinfo=zone)
        sunrise = instant(noon - timedelta(hours=daylight_hours / 2))
        sunset = instant(noon + timedelta(hours=daylight_hours / 2))
        day_start, day_end = instant(midnight), instant(next_midnight)
        edge = min(last, day_end)
        daylight_seconds = (sunset - sunrise).total_seconds()
        night_seconds = (day_end - day_start).total_seconds() - daylight_seconds
        daylight_overlap = max(
            0.0, (min(edge, sunset) - max(cursor, sunrise)).total_seconds()
        )
        night_overlap = (edge - cursor).total_seconds() - daylight_overlap
        total += daily_et_mm * (
            0.85 * daylight_overlap / daylight_seconds
            + 0.15 * night_overlap / max(1.0, night_seconds)
        )
        cursor = edge
    return round(total, 4)


def update_soil_water_balance(
    *,
    water_mm: float,
    soil_type: str,
    precipitation_mm: float,
    precipitation_intensity_mm_h: float,
    interval_hours: float,
    irrigation_mm: float = 0.0,
    reference_et_mm: float,
    crop_coefficient: float,
    root_depth_cm: float = 10.0,
    slope: str = "flat",
    compaction: str = "normal",
    interception_available_mm: float | None = None,
) -> SoilBalance:
    """Update a bounded lawn root-zone balance with infiltration and ET stress.

    Separate canopy interception from throughfall, limit infiltration
    by soil/slope/compaction, and expose excess as runoff. Water above
    capacity drains; dry soil reduces actual ET via a stress factor.
    Return each term in millimeters so diagnostics explain the balance.
    """
    profile = soil_profile(soil_type)
    capacity = soil_capacity(soil_type, root_depth_cm)
    rain = max(0.0, precipitation_mm)
    hours = max(0.0, interval_hours)
    interception_limit = (
        profile["interception_mm"]
        if interception_available_mm is None
        else max(0.0, interception_available_mm)
    )
    interception = min(rain, interception_limit)
    throughfall = max(0.0, rain - interception)
    infiltration_rate = profile["infiltration_mm_per_hour"]
    infiltration_rate *= 0.65 if compaction == "compacted" else 1.0
    infiltration_rate *= {"flat": 1.0, "gentle": 0.85, "steep": 0.6}.get(slope, 1.0)
    infiltration_limit = infiltration_rate * max(hours, 1 / 60)
    if precipitation_intensity_mm_h <= infiltration_rate:
        infiltration_limit = throughfall
    infiltrated = min(throughfall, infiltration_limit)
    runoff = max(0.0, throughfall - infiltrated)

    available_before_et = max(0.0, water_mm) + infiltrated + max(0.0, irrigation_mm)
    drainage = max(0.0, available_before_et - capacity)
    available_before_et = min(capacity, available_before_et)
    readily_available = capacity * profile["readily_available_fraction"]
    stress_factor = min(1.0, available_before_et / max(0.1, readily_available))
    potential_et = max(0.0, reference_et_mm * crop_coefficient)
    # Integrate dW/dD = -min(1, W / threshold), where D is cumulative
    # potential ET demand. Applying the initial stress factor to an entire
    # interval overdraws dry soil when callers use a longer update interval.
    # Linear loss above the threshold followed by exponential loss below it
    # gives the same dry-down for one long or several shorter intervals.
    threshold = max(0.1, readily_available)
    unstressed_loss = min(potential_et, max(0.0, available_before_et - threshold))
    stressed_demand = potential_et - unstressed_loss
    updated = (available_before_et - unstressed_loss) * math.exp(
        -stressed_demand / threshold
    )
    actual_et = available_before_et - updated
    if potential_et > 0:
        stress_factor = actual_et / potential_et
    return {
        "water_mm": round(updated, 3),
        "actual_et_mm": round(actual_et, 3),
        "effective_rain_mm": round(infiltrated, 3),
        "interception_mm": round(interception, 3),
        "runoff_mm": round(runoff, 3),
        "drainage_mm": round(drainage, 3),
        "water_stress_factor": round(stress_factor, 3),
    }


def update_soil_water(
    *,
    water_mm: float,
    capacity_mm: float,
    precipitation_mm: float,
    irrigation_mm: float = 0.0,
    reference_et_mm: float,
    crop_coefficient: float,
    rain_efficiency: float = 0.8,
) -> tuple[float, float]:
    """Update a simple root-zone bucket and return water plus actual ET."""
    effective_rain = max(0.0, precipitation_mm) * max(0.0, min(1.0, rain_efficiency))
    actual_et = max(0.0, reference_et_mm * crop_coefficient)
    updated = water_mm + effective_rain + max(0.0, irrigation_mm) - actual_et
    return round(max(0.0, min(capacity_mm, updated)), 2), round(actual_et, 2)
