"""Cross-model checks for seasonal care and water accounting.

File: tests/test_model_contract_regressions.py

The recommendation layer must respect incomplete evidence. The soil balance
uses millimeters and permits only rounding-sized accounting differences.
"""

from datetime import date, datetime, timezone

import pytest

from custom_components.rasenpflege_assistent.care_rules import (
    fertilizing_recommendation,
)
from custom_components.rasenpflege_assistent.soil_model import update_soil_water_balance
from custom_components.rasenpflege_assistent.watering import watering_recommendation


@pytest.mark.parametrize("month", [3, 4, 5, 6])
def test_incomplete_gts_cannot_recommend_fertilizing(month):
    """A partial GTS above the threshold is not a verified spring start."""
    result = fertilizing_recommendation(
        today=date(2026, month, 20),
        gts=240,
        gts_complete=False,
        area_m2=100,
        lawn_type="family",
        last_fertilizing=None,
        growth="first_awakening",
        current_temperature=12,
    )
    assert result["recommended"] is False
    assert "gts_incomplete" in result["reasons"]


@pytest.mark.parametrize("month", [12, 1, 2])
def test_winter_watering_cannot_be_triggered_by_legacy_growth(month):
    """A legacy growth state cannot start routine winter irrigation."""
    result = watering_recommendation(
        today=date(2026, month, 20),
        area_m2=100,
        sun_exposure="sunny",
        soil_type="loamy",
        current_temperature=10,
        forecast=[],
        last_watering=None,
        soil_moisture_percent=20,
        growth="active_growth",
    )
    assert result["status"] == "season_pause"
    assert result["recommended"] is False


def test_calendar_rain_cannot_suppress_current_watering():
    """A daily total at night may describe rain that has already fallen."""
    now = datetime(2026, 7, 20, 23, tzinfo=timezone.utc)
    result = watering_recommendation(
        today=now.date(),
        now=now,
        area_m2=100,
        sun_exposure="sunny",
        soil_type="loamy",
        current_temperature=20,
        forecast=[{"datetime": "2026-07-20T00:00:00+00:00", "precipitation": 20}],
        last_watering=None,
        soil_moisture_percent=30,
        soil_water_mm=12,
        soil_capacity_mm=40,
        growth="active_growth",
    )
    assert result["status"] == "water_now"
    assert result["effective_rain_24h"] == 0


@pytest.mark.parametrize("soil", ["sandy", "loamy", "clayey"])
@pytest.mark.parametrize("rain,irrigation,et", [(0, 0, 3), (30, 0, 2), (5, 20, 1)])
def test_soil_balance_conserves_water(soil, rain, irrigation, et):
    """Rain is partitioned and water leaves only via ET, runoff or drainage."""
    initial = 15.0
    result = update_soil_water_balance(
        water_mm=initial,
        soil_type=soil,
        precipitation_mm=rain,
        precipitation_intensity_mm_h=30,
        interval_hours=1,
        irrigation_mm=irrigation,
        reference_et_mm=et,
        crop_coefficient=1,
    )
    accounted = (
        result["water_mm"]
        + result["actual_et_mm"]
        + result["runoff_mm"]
        + result["drainage_mm"]
        + result["interception_mm"]
    )
    assert accounted == pytest.approx(initial + rain + irrigation, abs=0.004)
    assert result["effective_rain_mm"] + result["runoff_mm"] + result[
        "interception_mm"
    ] == pytest.approx(rain, abs=0.002)
    assert result["water_mm"] >= 0
