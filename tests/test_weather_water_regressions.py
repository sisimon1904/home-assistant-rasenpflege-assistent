"""Regression tests for weather coverage, frost and seasonal recommendations.

File: tests/test_weather_water_regressions.py

Pure calculations require no Home Assistant instance or physical devices.
"""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from custom_components.rasenpflege_assistent.calculations import (
    fertilizing_recommendation,
    forecast_coverage_hours,
    sum_hourly_forecast_rain,
    watering_recommendation,
)


def test_daily_coverage_rejects_expired_duplicate_and_disconnected_days() -> None:
    """Only consecutive, distinct future local dates establish coverage."""
    now = datetime(2026, 12, 24, 12, tzinfo=ZoneInfo("Europe/Berlin"))
    first = {"datetime": "2026-12-24T00:00:00+01:00", "precipitation": 1}
    forecast = [
        {"datetime": "2020-01-01T00:00:00Z", "precipitation": 9},
        first,
        first.copy(),
        {"datetime": "2026-12-26T00:00:00+01:00", "precipitation": 2},
        {},
    ]
    assert forecast_coverage_hours([], forecast, now=now) == 24
    forecast.append({"datetime": "2026-12-25T00:00:00+01:00", "precipitation": 3})
    assert forecast_coverage_hours([], forecast, now=now) == 72


def test_conflicting_daily_forecasts_do_not_establish_coverage() -> None:
    """Conflicting reports for one local day leave that day unknown."""
    now = datetime(2026, 12, 24, 12, tzinfo=timezone.utc)
    forecast = [
        {"datetime": "2026-12-24T00:00:00Z", "precipitation": 0},
        {"datetime": "2026-12-24T00:00:00Z", "precipitation": 10},
    ]
    assert forecast_coverage_hours([], forecast, now=now) == 0


def test_daily_forecast_uses_local_dates_at_utc_boundary() -> None:
    """A UTC timestamp may belong to the following local calendar day."""
    now = datetime(2026, 12, 24, 12, tzinfo=ZoneInfo("Europe/Berlin"))
    forecast = [
        {"datetime": "2026-12-23T23:00:00Z", "precipitation": 0},
        {"datetime": "2026-12-24T23:00:00Z", "precipitation": 2},
    ]
    assert forecast_coverage_hours([], forecast, now=now) == 48


def test_expired_rain_does_not_suppress_current_watering() -> None:
    """Old rainfall forecasts cannot postpone a current recommendation."""
    now = datetime(2026, 7, 20, 12, tzinfo=timezone.utc)
    result = watering_recommendation(
        today=now.date(),
        now=now,
        area_m2=100,
        sun_exposure="sunny",
        soil_type="loamy",
        current_temperature=20,
        forecast=[
            {"datetime": (now - timedelta(days=1)).isoformat(), "precipitation": 50}
        ],
        last_watering=date(2026, 7, 1),
        soil_moisture_percent=30,
        growth="active_growth",
    )
    assert result["rain_24h"] is None
    assert result["forecast_coverage_hours"] == 0
    assert result["confidence"] == "low"


def test_frost_blocks_watering_for_air_and_soil() -> None:
    """Both air and soil frost block recommendations independently."""
    for air, soil in ((-2, None), (5, -0.1), (0, 3)):
        result = watering_recommendation(
            today=date(2026, 12, 24),
            area_m2=100,
            sun_exposure="sunny",
            soil_type="loamy",
            current_temperature=air,
            soil_temperature=soil,
            forecast=[],
            last_watering=None,
            soil_moisture_percent=30,
            growth="slow_growth",
        )
        assert result["status"] == "season_pause"
        assert not result["recommended"]
        assert result["liters"] == 0
        assert "frost" in result["reasons"]


def test_unknown_air_temperature_blocks_watering() -> None:
    """Missing temperature evidence cannot authorize watering."""
    result = watering_recommendation(
        today=date(2026, 7, 20),
        area_m2=100,
        sun_exposure="sunny",
        soil_type="loamy",
        current_temperature=None,
        forecast=[],
        last_watering=None,
        growth="active_growth",
    )
    assert result["status"] == "season_pause"
    assert "weather_unavailable" in result["reasons"]


def test_fertilizer_respects_frost_growth_and_calendar_windows() -> None:
    """Unsafe conditions and dates outside the advertised windows block dosing."""
    common = {
        "gts": 300,
        "area_m2": 100,
        "lawn_type": "family",
        "last_fertilizing": None,
    }
    assert not fertilizing_recommendation(
        **common, today=date(2026, 4, 10), current_temperature=-1
    )["recommended"]
    assert not fertilizing_recommendation(
        **common, today=date(2026, 5, 20), growth="heat_drought_stress"
    )["recommended"]
    for day in (date(2026, 3, 1), date(2026, 5, 1), date(2026, 10, 16)):
        assert not fertilizing_recommendation(**common, today=day)["recommended"]
    assert fertilizing_recommendation(**common, today=date(2026, 4, 10))["recommended"]
    assert not fertilizing_recommendation(
        **{**common, "gts": 50}, today=date(2026, 5, 20)
    )["recommended"]


def test_duplicate_hourly_rain_is_not_counted_twice() -> None:
    """Conflicting readings are unknown; identical retries count once."""
    now = datetime(2026, 7, 20, 12, tzinfo=timezone.utc)
    row = {"datetime": now.isoformat(), "precipitation": 2}
    assert sum_hourly_forecast_rain([row, row.copy()], 24, now) == 2
    assert sum_hourly_forecast_rain([row, {**row, "precipitation": 4}], 24, now) is None
    assert sum_hourly_forecast_rain([{"precipitation": 2}], 24, now) is None
