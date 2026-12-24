"""Regression tests for seasonal growth and dated observation evidence.

File: tests/test_growth_model.py

These scenarios exercise the pure model with local dates and normalized
temperatures. Device services and physical equipment are never involved.
"""

from datetime import date, timedelta

import pytest

from custom_components.rasenpflege_assistent.growth import evaluate_growth


def history(today: date, mean: float, count: int = 7) -> list[dict]:
    """Build consecutive completed local days for the same outdoor source."""
    return [
        {
            "date": (today - timedelta(days=offset)).isoformat(),
            "mean": mean,
            "minimum": mean - 2,
            "source": "sensor.outdoor",
        }
        for offset in range(1, count + 1)
    ]


def assess(today: date, **changes: object) -> dict:
    """Evaluate the same well-observed lawn with scenario overrides."""
    values = {
        "today": today,
        "gts": 250.0,
        "gts_complete": True,
        "air_temperature": 9.9,
        "soil_temperature": None,
        "soil_moisture_percent": 60.0,
        "mower_started_year": today.year,
        "previous_state": None,
        "daily_history": history(today, 7.7),
        "air_source": "sensor.outdoor",
    }
    values.update(changes)
    return evaluate_growth(**values)


@pytest.mark.parametrize("previous", [None, "active_growth", "winter_dormancy"])
def test_december_case_cannot_retain_active_growth(previous: str | None) -> None:
    """The reported 7.7 degree case remains slow even after active growth."""
    result = assess(date(2026, 12, 24), previous_state=previous)
    assert result["status"] == "slow_growth"
    assert result["outdoor_mean_7d"] == 7.7
    assert result["reason"] == "winter_slow_growth"
    assert result["season"] == "winter"


@pytest.mark.parametrize("month", [12, 1, 2])
def test_warm_winter_never_starts_active_growth(month: int) -> None:
    """Even high GTS and persistent warmth cannot start regular winter growth."""
    today = date(2027, month, 20)
    result = assess(today, gts=300, daily_history=history(today, 12))
    assert result["status"] in {"slow_growth", "first_awakening"}
    assert result["status"] != "sustained_growth_start"


def test_late_winter_awakening_requires_persistent_warmth() -> None:
    """February can show first awakening after a sustained warm period."""
    today = date(2027, 2, 20)
    assert (
        assess(today, gts=90, daily_history=history(today, 8))["status"]
        == "first_awakening"
    )
    assert (
        assess(today, gts=90, daily_history=history(today, 8, 2))["status"]
        == "slow_growth"
    )


def test_spring_requires_gts_and_sustained_observations() -> None:
    """A threshold crossing and persistent warmth can request the spring start."""
    today = date(2027, 4, 10)
    warm = history(today, 9)
    assert (
        assess(today, gts=199, daily_history=warm, mower_started_year=None)["status"]
        == "first_awakening"
    )
    assert (
        assess(today, gts=220, daily_history=warm, mower_started_year=None)["status"]
        == "sustained_growth_start"
    )
    assert assess(today, gts=220, daily_history=warm)["status"] == "active_growth"


def test_missing_gts_days_block_spring_start() -> None:
    """An incomplete GTS must not start regular spring growth."""
    today = date(2027, 4, 10)
    assert (
        assess(today, gts=190, gts_complete=False)["reason"] == "spring_gts_incomplete"
    )
    result = assess(today, gts=220, gts_complete=False, daily_history=history(today, 9))
    assert result["status"] == "first_awakening"
    assert result["reason"] == "spring_gts_incomplete"


def test_missing_or_changed_history_cannot_establish_active_growth() -> None:
    """Legacy values, gaps and mixed sources do not prove sustained warmth."""
    today = date(2027, 6, 10)
    rows = history(today, 12)
    rows[0]["source"] = "sensor.other"
    assert assess(today, daily_history=rows)["status"] == "slow_growth"
    result = assess(today, daily_history=[])
    assert result["status"] == "slow_growth"
    assert result["outdoor_mean_7d"] is None
    assert result["history_days"] == 0


def test_soil_temperature_is_visible_and_frost_blocks_growth() -> None:
    """Current soil observations constrain decisions and expose their source."""
    today = date(2027, 6, 10)
    result = assess(today, soil_temperature=3)
    assert result["temperature"] == 3
    assert result["source"] == "soil"
    assert result["status"] == "winter_dormancy"
    assert assess(today, air_temperature=-1)["reason"] == "frost"


def test_recent_frost_blocks_active_growth() -> None:
    """A recent observed frost prevents the active-growth transition."""
    today = date(2027, 6, 10)
    rows = history(today, 12)
    rows[0]["minimum"] = -0.5
    assert assess(today, daily_history=rows)["reason"] == "recent_frost"


def test_missing_current_temperature_does_not_use_stale_history() -> None:
    """Stored warmth cannot mask an unavailable current outdoor observation."""
    assert (
        assess(date(2027, 6, 10), air_temperature=None)["status"] == "collecting_data"
    )


def test_january_does_not_inherit_active_state_across_year() -> None:
    """The year change and a high configured GTS cannot start the mower."""
    today = date(2027, 1, 1)
    result = assess(
        today, gts=300, daily_history=history(today, 12), previous_state="active_growth"
    )
    assert result["status"] == "slow_growth"


@pytest.mark.parametrize(
    "samples,source", [(1, "sensor.outdoor"), (48, "mixed"), (48, None)]
)
def test_partial_or_mixed_day_does_not_inflate_gts(
    samples: int, source: str | None
) -> None:
    """Unverified daily means cannot increase GTS or establish growth history."""
    from types import SimpleNamespace

    from custom_components.rasenpflege_assistent.coordinator import LawnCoordinator
    from custom_components.rasenpflege_assistent.models import RuntimeState

    state = RuntimeState(
        year=2027,
        gts=100,
        sample_date="2027-03-01",
        temperature_sum=10 * samples,
        temperature_samples=samples,
        temperature_sample_source=source,
    )
    coordinator = SimpleNamespace(_state=state, state=state)
    LawnCoordinator._finalize_previous_day(coordinator, date(2027, 3, 1))
    assert state.gts == 100
    assert state.missing_temperature_days == 1
    assert state.growth_daily_history == []
