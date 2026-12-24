"""Check seasonal soil assumptions, integrated ET and calibration persistence.

File: tests/test_soil_contracts.py

The ET checks cover clock boundaries and daylight-saving transitions. The
calibration check simulates a restored model receiving the same sensor report.
"""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from custom_components.rasenpflege_assistent.soil_model import (
    interval_evapotranspiration,
    soil_crop_coefficient,
)
from tests.test_irrigation import _controller
from tests.test_release_3120 import NOW


@pytest.mark.parametrize(
    "day,temperature,exposure,expected",
    [
        (date(2026, 12, 24), 9.9, "sunny", 0.385),
        (date(2026, 1, 15), None, "shade", 0.28),
        (date(2026, 3, 1), 4.9, "partial_shade", 0.35),
        (date(2026, 3, 1), 5.0, "partial_shade", 0.8),
        (date(2026, 7, 1), None, "sunny", 0.88),
        (date(2026, 10, 31), 10, "shade", 0.64),
        (date(2026, 11, 1), 20, "partial_shade", 0.35),
    ],
)
def test_seasonal_crop_coefficient(day, temperature, exposure, expected):
    """Warm winter days do not silently select the summer coefficient."""
    assert soil_crop_coefficient(
        day=day, temperature=temperature, sun_exposure=exposure
    ) == pytest.approx(expected)


@pytest.mark.parametrize(
    "day",
    [
        date(2026, 1, 15),
        date(2026, 3, 29),  # Spring clock change in Berlin
        date(2026, 6, 21),
        date(2026, 10, 25),  # Autumn clock change in Berlin
    ],
)
def test_daily_et_integrates_to_daily_total(day):
    """A complete local day receives exactly the supplied daily ET."""
    zone = ZoneInfo("Europe/Berlin")
    start = datetime.combine(day, datetime.min.time(), zone)
    end = datetime.combine(day + timedelta(days=1), datetime.min.time(), zone)
    hours = (
        end.astimezone(timezone.utc) - start.astimezone(timezone.utc)
    ).total_seconds() / 3600
    assert interval_evapotranspiration(
        daily_et_mm=4, end=end, interval_hours=hours, latitude=51.5
    ) == pytest.approx(4, abs=0.0001)


def test_et_is_additive_across_sunrise_and_midnight():
    """Splitting an interval must not reassign whole intervals to day or night."""
    zone = ZoneInfo("Europe/Berlin")
    start = datetime(2026, 1, 15, 23, tzinfo=zone)
    split = datetime(2026, 1, 16, 8, tzinfo=zone)
    end = datetime(2026, 1, 16, 10, tzinfo=zone)
    whole = interval_evapotranspiration(
        daily_et_mm=3, end=end, interval_hours=11, latitude=51.5
    )
    first = interval_evapotranspiration(
        daily_et_mm=3, end=split, interval_hours=9, latitude=51.5
    )
    second = interval_evapotranspiration(
        daily_et_mm=3, end=end, interval_hours=2, latitude=51.5
    )
    assert start + timedelta(hours=11) == end
    assert first + second == pytest.approx(whole, abs=0.0002)


@pytest.mark.parametrize(
    "hours,et,latitude",
    [(0, 3, 51), (-1, 3, 51), (1, float("nan"), 51), (1, 3, float("inf"))],
)
def test_invalid_et_inputs_return_zero(hours, et, latitude):
    """Invalid environmental input cannot produce negative or nonfinite loss."""
    assert (
        interval_evapotranspiration(
            daily_et_mm=et, end=NOW, interval_hours=hours, latitude=latitude
        )
        == 0
    )


async def test_restored_calibration_does_not_reuse_same_report(hass, freezer):
    """Persisting the calibration timestamp prevents repeated blending on restart."""
    freezer.move_to(NOW)
    first = _controller(hass, soil_moisture_entity="sensor.soil")
    first.state.soil_water_mm = 10
    hass.states.async_set("sensor.soil", "50")
    first.coordinator._calibrate_soil_model(NOW, 100, 50)
    assert first.state.soil_water_mm == 20
    assert first.state.soil_sensor_last_calibrated_at is not None

    freezer.move_to(NOW + timedelta(hours=3))
    restored = _controller(hass, soil_moisture_entity="sensor.soil")
    restored.state.soil_water_mm = first.state.soil_water_mm
    restored.state.soil_sensor_last_calibrated_at = (
        first.state.soil_sensor_last_calibrated_at
    )
    restored.coordinator._calibrate_soil_model(NOW + timedelta(hours=3), 100, 50)
    assert restored.state.soil_water_mm == 20
