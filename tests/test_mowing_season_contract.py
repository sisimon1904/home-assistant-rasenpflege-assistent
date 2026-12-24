"""Seasonal mowing contracts and read-only scheduling regressions.

File: tests/test_mowing_season_contract.py

A mild winter can support slow biological growth without implying that
regular mowing is due. These checks cover both mower modes and verify that
the scheduling layer respects the recommendation's eligibility.
"""

from datetime import date, datetime, timezone

import pytest

from custom_components.rasenpflege_assistent.calculations import (
    mower_recommendation,
    next_lawn_action,
)
from custom_components.rasenpflege_assistent.mowing_plan import mowing_window


@pytest.mark.parametrize("mode", ["manual", "robot"])
@pytest.mark.parametrize("month", [12, 1, 2])
@pytest.mark.parametrize("growth", ["slow_growth", "active_growth"])
def test_winter_growth_does_not_schedule_regular_mowing(mode, month, growth):
    """Even a restored legacy active state cannot trigger regular winter mowing."""
    today = date(2026, month, 20)
    result = mower_recommendation(
        growth=growth,
        mower_started_year=today.year,
        year=today.year,
        last_mowing=date(2025, 11, 1),
        today=today,
        mode=mode,
    )
    assert result["status"] in {"winter_off", "keep_off"}
    assert result["next_date"] is None
    assert result["next_at"] is None
    assert (
        next_lawn_action(
            watering_status="season_pause",
            fertilizing_recommended=False,
            mower_status=result["status"],
        )
        != "mow_lawn"
    )


def test_winter_ineligible_window_cannot_be_promoted_by_good_weather():
    """A suitable weather hour cannot override a blocked mowing season."""
    now = datetime(2026, 12, 20, 10, tzinfo=timezone.utc)
    result = mowing_window(
        now=now,
        hourly=[],
        current={
            "temperature": 12,
            "humidity": 45,
            "dew_point": 1,
            "wind_speed_m_s": 1,
            "condition": "sunny",
            "stale": False,
        },
        due_at=None,
        eligible=False,
        wet_until=None,
        irrigation_active=False,
        soil_frost=False,
        leaf_wetness="dry",
    )
    assert result["status"] == "blocked"
    assert result["start"] is None


@pytest.mark.parametrize("mode", ["manual", "robot"])
def test_summer_active_growth_keeps_regular_mowing(mode):
    """The winter guard leaves ordinary summer schedules intact."""
    result = mower_recommendation(
        growth="active_growth",
        mower_started_year=2026,
        year=2026,
        last_mowing=date(2026, 7, 1),
        today=date(2026, 7, 20),
        mode=mode,
    )
    assert result["status"] == "mow_regularly"
    assert result["interval"] == (1 if mode == "robot" else 4)
