"""Seasonal fertilizer safety and care-priority contracts.

File: tests/test_care_safety_contracts.py

The modeled percentage describes plant-available root-zone water. A high
value is a precautionary signal, not proof of waterlogging. Tests exercise
boundaries and preserve the original standalone calculation API.
"""

from datetime import date

import pytest

from custom_components.rasenpflege_assistent.care_rules import (
    fertilizing_recommendation,
    next_lawn_action,
)
from custom_components.rasenpflege_assistent.explanations import reason_text


def _recommend(**overrides):
    """Provide an otherwise eligible spring recommendation."""
    values = {
        "today": date(2026, 4, 20),
        "gts": 250.0,
        "area_m2": 120.0,
        "lawn_type": "family",
        "last_fertilizing": date(2026, 1, 1),
        "growth": "active_growth",
        "gts_complete": True,
        "current_temperature": 15.0,
        "soil_temperature": 12.0,
        "soil_moisture_percent": 60.0,
    }
    return fertilizing_recommendation(**(values | overrides))


@pytest.mark.parametrize(
    "inputs,status,reason",
    [
        ({"current_temperature": 0.0}, "postpone_fertilizing_frost", "care_wait_frost"),
        ({"soil_temperature": -0.01}, "postpone_fertilizing_frost", "care_wait_frost"),
        (
            {"current_temperature": 28.0},
            "postpone_fertilizing_heat",
            "postpone_fertilizing_above_28c",
        ),
        (
            {"soil_moisture_percent": 95.0},
            "postpone_fertilizing_wet",
            "fertilizing_high_soil_water",
        ),
        (
            {"soil_moisture_percent": 34.9},
            "water_before_fertilizing",
            "avoid_fertilizing_dry_lawn",
        ),
        (
            {"current_temperature": None},
            "fertilizing_data_unavailable",
            "fertilizing_data_unavailable",
        ),
        (
            {"soil_moisture_percent": None},
            "fertilizing_data_unavailable",
            "fertilizing_data_unavailable",
        ),
        (
            {"soil_moisture_percent": float("nan")},
            "fertilizing_data_unavailable",
            "fertilizing_data_unavailable",
        ),
        (
            {"soil_moisture_percent": 101.0},
            "fertilizing_data_unavailable",
            "fertilizing_data_unavailable",
        ),
        (
            {"current_temperature": float("inf")},
            "fertilizing_data_unavailable",
            "fertilizing_data_unavailable",
        ),
        (
            {"soil_temperature": float("nan")},
            "fertilizing_data_unavailable",
            "fertilizing_data_unavailable",
        ),
        (
            {"area_m2": -1.0},
            "fertilizing_data_unavailable",
            "fertilizing_data_unavailable",
        ),
        (
            {"area_m2": float("nan")},
            "fertilizing_data_unavailable",
            "fertilizing_data_unavailable",
        ),
    ],
)
def test_unsafe_or_unknown_evidence_never_recommends_a_dose(inputs, status, reason):
    """A blocked recommendation carries no usable dose."""
    result = _recommend(**inputs)
    assert result["recommended"] is False
    assert result["status"] == status
    assert result["dose"] == result["total_kg"] == 0
    assert reason in result["reasons"]
    assert reason_text(reason, "de") != reason
    assert reason_text(reason, "en") != reason


@pytest.mark.parametrize("moisture", [35.0, 60.0, 94.9])
def test_acceptable_moisture_preserves_dose_and_units(moisture):
    """The boundary permits the existing 30 g/m² family-lawn guidance."""
    result = _recommend(soil_moisture_percent=moisture)
    assert result["recommended"] is True
    assert result["dose"] == 30
    assert result["total_kg"] == 3.6


def test_frost_and_missing_gts_block_spring_even_with_good_moisture():
    """Seasonal and environmental restrictions are both enforced."""
    assert not _recommend(gts_complete=False)["recommended"]
    assert not _recommend(gts=float("nan"))["recommended"]
    assert not _recommend(growth="heat_drought_stress")["recommended"]
    assert not _recommend(growth="collecting_data")["recommended"]
    assert not _recommend(today=date(2026, 3, 10))["recommended"]
    assert not _recommend(today=date(2026, 10, 16))["recommended"]
    assert not _recommend(last_fertilizing=date(2026, 4, 19))["recommended"]


def test_legacy_call_without_environmental_evidence_remains_supported():
    """Existing pure callers may omit all optional observations."""
    result = fertilizing_recommendation(
        today=date(2026, 9, 20),
        gts=900,
        area_m2=120,
        lawn_type="family",
        last_fertilizing=date(2026, 6, 1),
    )
    assert result["recommended"] is True
    assert result["total_kg"] == 3.6


@pytest.mark.parametrize(
    "today,expected",
    [
        (date(2026, 7, 10), "01.09.2026–15.10.2026"),
        (date(2026, 10, 16), "15.03.2027–30.04.2027"),
        (date(2026, 12, 24), "15.03.2027–30.04.2027"),
    ],
)
def test_next_window_does_not_point_to_an_elapsed_season(today, expected):
    """Deferred work points to the next advertised seasonal window."""
    assert _recommend(today=today)["next_window"] == expected


@pytest.mark.parametrize(
    "watering,mower,fertilizing,expected",
    [
        ("water_now", "mow_regularly", True, "water_lawn"),
        ("water_soon", "mow_regularly", True, "prepare_watering"),
        ("wait_for_rain", "mow_regularly", True, "wait_for_rain"),
        ("not_due", "start_mower", False, "start_mower"),
        ("not_due", "mow_regularly", True, "fertilize_lawn"),
        ("not_due", "pause_frost", False, "wait_to_mow"),
    ],
)
def test_care_priority_uses_blocked_fertilizer_result(
    watering, mower, fertilizing, expected
):
    """Primary actions respect watering, mowing and fertilizing priorities."""
    due = _recommend()["recommended"] if fertilizing else False
    assert (
        next_lawn_action(
            watering_status=watering,
            mower_status=mower,
            fertilizing_recommended=due,
        )
        == expected
    )
    assert (
        next_lawn_action(
            watering_status=watering,
            mower_status=mower,
            fertilizing_recommended=_recommend(soil_moisture_percent=98)["recommended"],
        )
        != "fertilize_lawn"
    )
