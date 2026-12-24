"""Calculate mowing recommendations without commanding equipment.

File: custom_components/rasenpflege_assistent/mowing_rules.py

Pure calculations do not call Home Assistant services or control devices.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from typing import Any


def mower_state(*, growth: str, mower_started_year: int | None, year: int) -> str:
    """Return an actionable mower recommendation for the current phase."""
    if growth == "collecting_data":
        return "collecting_data"
    if growth == "winter_dormancy":
        return "winter_off"
    if growth == "heat_drought_stress":
        return "pause_drought"
    if growth == "autumn_slowdown":
        return "reduce_mowing"
    if growth == "first_awakening":
        return "keep_off" if mower_started_year != year else "mow_less"
    if growth == "sustained_growth_start":
        return "start_mower"
    if growth == "active_growth":
        return "mow_regularly"
    return "mow_less"


def mower_recommendation(
    *,
    growth: str,
    mower_started_year: int | None,
    year: int,
    last_mowing: date | None,
    today: date,
    mode: str = "manual",
    interval_factor: float = 1.0,
    last_mowing_at: datetime | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return mower state, interval and next recommended mowing date.

    Robots use shorter growth-dependent intervals than manual mowing.
    Prefer an exact last-mowing timestamp when present; otherwise use a
    calendar date. Return a recommendation only, never a device command.
    """
    base_state = mower_state(
        growth=growth, mower_started_year=mower_started_year, year=year
    )
    # Mild winter growth alone does not establish a mowing season. Keep
    # missing-data and drought states distinct for their existing consumers.
    if today.month in (12, 1, 2) and growth != "collecting_data":
        return {
            "status": "keep_off" if growth == "first_awakening" else "winter_off",
            "interval": None,
            "next_date": None,
            "next_at": None,
        }
    intervals = {
        "active_growth": 4,
        "slow_growth": 7,
        "autumn_slowdown": 10,
        "first_awakening": 10,
    }
    if mode == "robot":
        intervals = {
            "active_growth": 1,
            "slow_growth": 3,
            "autumn_slowdown": 5,
            "first_awakening": 5,
        }
    interval: float | None = intervals.get(growth)
    if interval is not None:
        interval = round(interval * max(0.5, min(2.0, interval_factor)), 2)
    next_date = None
    next_at = None
    if interval is not None and last_mowing_at is not None and now is not None:
        next_at = last_mowing_at + timedelta(days=interval)
    if interval is not None and last_mowing is not None:
        next_date = last_mowing + timedelta(days=math.ceil(interval))
        waiting = (
            now < next_at
            if next_at is not None and now is not None
            else today < next_date
        )
        if waiting and base_state in {
            "mow_regularly",
            "mow_less",
            "reduce_mowing",
        }:
            base_state = "wait_to_mow"
    return {
        "status": base_state,
        "interval": interval,
        "next_date": next_date,
        "next_at": next_at,
    }
