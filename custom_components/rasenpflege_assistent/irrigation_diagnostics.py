"""Read-only views of irrigation controller state and safety conditions.

File: custom_components/rasenpflege_assistent/irrigation_diagnostics.py

These functions expose estimates and explanations without issuing valve
commands or modifying persisted sessions. The controller owns all state,
locks and live interlocks. Estimates never authorize a start or continuation.
"""

from __future__ import annotations

import math
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

from .const import (
    CONF_AREA,
    CONF_DAILY_WATER_LIMIT,
    CONF_IRRIGATION_FLOW,
    CONF_MAX_IRRIGATION_MINUTES,
    CONF_MIN_IRRIGATION_MINUTES,
    CONF_WEEKLY_WATER_LIMIT,
    DEFAULT_AREA,
    DEFAULT_MAX_IRRIGATION_MINUTES,
    DEFAULT_MIN_IRRIGATION_MINUTES,
    IRRIGATION_WATCHDOG_INTERVAL,
)
from .everyday import cycle_guidance
from .explanations import reason_text
from .inputs import meter_reading as _meter_reading
from .insights import aware_time, finite_number
from .outlook import irrigation_comparison, irrigation_context
from .planning import (
    allocate_volume,
    consumption_summary,
    next_schedule_time,
    schedule_allowed,
)
from .review import irrigation_balance
from .soil_model import soil_profile

if TYPE_CHECKING:
    from .irrigation import IrrigationController


def budget_details(self: IrrigationController, session: dict | None = None) -> dict:
    """Budgets count all recorded watering; incomplete totals block automation.

    Include delivered water from the current session as well as committed
    ledger records. Missing volume or measurement gaps make the relevant
    budget uncertain, blocking automatic starts instead of assuming zero.
    """

    from .irrigation import _session_timestamp

    records = list(self.state.water_usage)
    if session:
        records.append(
            {
                "date": dt_util.as_local(dt_util.now()).date().isoformat(),
                "liters": session["liters"]
                if session["meter_kind"] != "timer"
                else None,
                "allocations": session.get("allocations", []),
                "measurement_gap": session.get("measurement_gap", False),
                "uncertainty_dates": [
                    item["date"]
                    for item in allocate_volume(
                        dt_util.as_local(_session_timestamp(session["started_at"])),
                        dt_util.as_local(dt_util.now()),
                        1,
                    )
                ]
                if session.get("measurement_gap")
                else [],
            }
        )
    summary = consumption_summary(records, dt_util.as_local(dt_util.now()).date())
    remaining = []
    uncertain = False
    for period, key in (
        ("day", CONF_DAILY_WATER_LIMIT),
        ("week", CONF_WEEKLY_WATER_LIMIT),
    ):
        limit = float(self.coordinator.settings.get(key, 0))
        if limit > 0:
            remaining.append(max(0.0, limit - summary[f"{period}_liters"]))
            uncertain |= bool(
                summary[f"{period}_unmetered_sessions"]
                or summary[f"{period}_measurement_gap_sessions"]
            )
    return {
        "remaining_liters": min(remaining) if remaining else None,
        "uncertain": uncertain,
        "day_liters": summary["day_liters"],
        "week_liters": summary["week_liters"],
    }


def next_check_details(self: IrrigationController) -> dict[str, Any]:
    """Describe local safety rechecks and slower model refresh separately.

    Boundaries are reasons to re-evaluate, not promises that watering starts.
    State events may trigger earlier checks; reads do not schedule work.
    """
    now = dt_util.now()
    boundaries = []
    for reason, raw in (
        ("automation_suspended", self.state.irrigation_suspended_until),
        ("retry_cooldown", self.state.irrigation_retry_after),
        (
            "waiting_for_window",
            self.coordinator.data.watering_window_start
            if self.coordinator.data
            else None,
        ),
    ):
        at = dt_util.parse_datetime(raw or "")
        if at and at.tzinfo is not None and at > now:
            boundaries.append({"at": at.isoformat(), "reason": reason})
    boundaries.sort(key=lambda item: dt_util.parse_datetime(item["at"]) or now)
    from .const import UPDATE_INTERVAL
    from .insights import aware_time

    last_update = aware_time(self.coordinator.update_diagnostics()["last_success_at"])
    model_at = max(now, last_update + UPDATE_INTERVAL) if last_update else None
    return {
        "estimated": True,
        "local_check_within_seconds": IRRIGATION_WATCHDOG_INTERVAL.total_seconds()
        if self.configured and not self._shutting_down
        else None,
        "model_refresh_at": model_at.isoformat() if model_at else None,
        "model_interval_minutes": UPDATE_INTERVAL.total_seconds() / 60,
        "waiting_reason": self.automatic_blocker(),
        "boundaries": boundaries,
        "earlier_state_events_possible": True,
    }


def next_start_details(self: IrrigationController) -> dict:
    """Intersect the cached forecast window with schedule, hold and cooldown.

    Intersect forecast suitability with local schedule permission, daily
    locks, retries and suspension. The result is a diagnostic estimate;
    async_start still rechecks all actual start conditions.
    """
    data = self.coordinator.data
    if data is None or data.forecast_stale:
        return {"at": None, "reason": "weather_unavailable", "estimated": True}
    start = dt_util.parse_datetime(data.watering_window_start or "")
    end = dt_util.parse_datetime(data.watering_window_end or "")
    if start is None or end is None:
        return {"at": None, "reason": "no_suitable_window", "estimated": True}
    earliest = max(dt_util.now(), start)
    for value in (
        self.state.irrigation_suspended_until,
        self.state.irrigation_retry_after,
    ):
        at = dt_util.parse_datetime(value or "")
        if at:
            earliest = max(earliest, at)
    # Safety and demand prerequisites can change; do not advertise an
    # executable start while a non-time prerequisite is currently blocked.
    blocker = self.automatic_blocker()
    temporal = {
        "outside_schedule",
        "automation_suspended",
        "retry_cooldown",
        "waiting_for_window",
    }
    if blocker and blocker not in temporal:
        return {"at": None, "reason": blocker, "estimated": True}
    conditions = self.automatic_conditions()
    temporal_conditions = {
        "not_suspended",
        "schedule_allowed",
        "retry_allowed",
        "forecast_window_active",
    }
    failed = [
        key
        for key, passed in conditions.items()
        if not passed and key not in temporal_conditions
    ]
    if failed:
        return {"at": None, "reason": failed[0], "estimated": True}
    candidate = next_schedule_time(
        self.coordinator.settings, dt_util.as_local(earliest), dt_util.as_local(end)
    )
    return {
        "at": candidate.isoformat() if candidate else None,
        "reason": "planned_start" if candidate else "no_schedule_overlap",
        "estimated": True,
    }


def remaining_time_details(self: IrrigationController) -> dict:
    """Estimate completion from current measured flow, including soak pauses.

    Estimate active time from remaining volume and usable flow, then add
    soak delays and report schedule/runtime limits. Missing flow leaves
    the estimate unknown; an ETA is not permission to bypass safety limits.
    """

    from .irrigation import _session_timestamp

    session = self.state.irrigation_session
    result: dict[str, Any] = {
        "session_remaining_active_minutes": None,
        "session_estimated_end": None,
        "session_eta_reason": "no_active_session",
        "session_eta_estimated": True,
    }
    if not session:
        return result
    if session.get("closing_reason"):
        result["session_eta_reason"] = "stopping"
        return result
    if session.get("paused_at") and session.get("pause_reason") != "soak_pause":
        result["session_eta_reason"] = "other_valve_open"
        return result
    meter_id = session.get("meter_entity_id")
    meter = self.hass.states.get(meter_id) if meter_id else None
    reading = _meter_reading(meter)
    if self._meter_observation(meter).reason in {"stale", "invalid_timestamp"}:
        result["session_eta_reason"] = "meter_stale"
        return result
    rate = (
        reading[1]
        if reading and reading[0] == "rate" and not session.get("paused_at")
        else session.get("measured_flow_l_min") or session.get("meter_rate_l_min")
    )
    if session["meter_kind"] == "timer":
        active = float(session.get("active_seconds", 0))
        if not session.get("paused_at"):
            active += (
                dt_util.now()
                - _session_timestamp(
                    session.get("segment_started_at") or session["started_at"]
                )
            ).total_seconds()
        minutes = max(
            0,
            float(
                self.coordinator.settings.get(
                    CONF_MIN_IRRIGATION_MINUTES, DEFAULT_MIN_IRRIGATION_MINUTES
                )
            )
            - active / 60,
        )
    elif (
        not rate
        or rate <= 0
        or not session.get("flow_seen")
        and not session.get("paused_at")
    ):
        result["session_eta_reason"] = "waiting_for_flow"
        return result
    else:
        minutes = max(0, session["target_liters"] - session["liters"]) / rate
        if session["source"] == "manual" and not session.get("explicit_target"):
            active = float(session.get("active_seconds", 0)) + (
                0
                if session.get("paused_at")
                else (
                    dt_util.now()
                    - _session_timestamp(
                        session.get("segment_started_at") or session["started_at"]
                    )
                ).total_seconds()
            )
            minutes = max(
                minutes,
                float(
                    self.coordinator.settings.get(
                        CONF_MIN_IRRIGATION_MINUTES, DEFAULT_MIN_IRRIGATION_MINUTES
                    )
                )
                - active / 60,
            )
    cycle = float(self.coordinator.settings.get("irrigation_cycle_minutes", 0))
    pauses = 0
    if cycle > 0 and minutes > 0:
        segment_minutes = (
            0
            if session.get("paused_at")
            else (
                dt_util.now()
                - _session_timestamp(
                    session.get("segment_started_at") or session["started_at"]
                )
            ).total_seconds()
            / 60
        )
        first = max(0, cycle - segment_minutes)
        pauses = max(0, math.ceil((minutes - first) / cycle))
    delay = 0.0
    resume = dt_util.parse_datetime(session.get("resume_after") or "")
    if resume:
        delay = max(0, (resume - dt_util.now()).total_seconds() / 60)
    end = dt_util.utcnow() + timedelta(
        minutes=minutes
        + delay
        + pauses * float(self.coordinator.settings.get("irrigation_soak_minutes", 15))
    )
    deadline = _session_timestamp(session["started_at"]) + timedelta(
        minutes=float(
            self.coordinator.settings.get(
                CONF_MAX_IRRIGATION_MINUTES, DEFAULT_MAX_IRRIGATION_MINUTES
            )
        )
    )
    if session["source"] == "auto" and not schedule_allowed(
        self.coordinator.settings, dt_util.as_local(end - timedelta(microseconds=1))
    ):
        result["session_remaining_active_minutes"] = round(minutes, 1)
        result["session_eta_reason"] = "schedule_ends_before_target"
        return result
    result.update(
        session_remaining_active_minutes=round(minutes, 1),
        session_estimated_end=end.isoformat() if end <= deadline else None,
        session_eta_reason="estimated_completion"
        if end <= deadline
        else "maximum_runtime_before_target",
    )
    return result


def automatic_conditions(self: IrrigationController) -> dict[str, bool]:
    """Expose every independently checked start condition together.

    Expose individual prerequisite booleans for diagnostics. These help
    explain a failed decision but do not replace the final live checks
    performed immediately before commanding a valve.
    """
    data = self.coordinator.data
    now = dt_util.now()
    meter_id = self.coordinator.settings.get(CONF_IRRIGATION_FLOW)
    meter = self.hass.states.get(meter_id) if meter_id else None
    reading = _meter_reading(meter)
    meter_fresh = self._meter_observation(meter).reason == "accepted"
    suspended = dt_util.parse_datetime(self.state.irrigation_suspended_until or "")
    start = dt_util.parse_datetime(data.watering_window_start or "") if data else None
    end = dt_util.parse_datetime(data.watering_window_end or "") if data else None
    today = dt_util.as_local(now).date().isoformat()
    retry = dt_util.parse_datetime(self.state.irrigation_retry_after or "")
    return {
        "configured": self.configured,
        "automation_enabled": self.state.irrigation_enabled,
        "no_active_session": not self.active,
        "homeassistant_running": not self._shutting_down,
        "storage_available": not self._storage_error,
        "mower_docked": self._mower_is_docked(),
        "valve_closed": self._valve_state() == "off",
        "other_valve_closed": self._other_valve_state() == "off",
        "meter_available": reading is not None,
        "meter_fresh": meter_fresh,
        "weather_available": bool(
            data
            and not data.forecast_stale
            and data.current_temperature is not None
            and self.coordinator._read_temperature(now)[0] is not None
            and not self.coordinator._read_weather_conditions(now).get("stale", True)
        ),
        "rain_available": bool(data and data.observed_rain_today_mm is not None),
        "confidence_sufficient": bool(
            data
            and data.watering_confidence != "low"
            and data.soil_model_confidence != "low"
        ),
        "frost_free": not self._frost_detected(),
        "water_budget_available": self._budget_blocker() is None,
        "current_weather_safe": self._weather_start_blocker() is None,
        "not_suspended": suspended is None or now >= suspended,
        "schedule_allowed": schedule_allowed(
            self.coordinator.settings, dt_util.as_local(now)
        ),
        "not_watered_today": self.state.irrigation_last_auto_date != today
        and self.state.last_watering != today,
        "retry_allowed": retry is None or now >= retry,
        "watering_due": bool(
            data
            and data.watering_status == "water_now"
            and data.watering_recommended
            and data.watering_mm > 0
        ),
        "forecast_window_active": bool(start and end and start <= now < end),
    }


def action_hint(self: IrrigationController, language: str) -> str | None:
    """Pair the current blocker with a concrete user action."""
    blocker = self.automatic_blocker()
    hints = {
        "meter_stale": (
            "Durchflusssensor und dessen letzte Meldung prüfen.",
            "Check the flow sensor and its last report.",
        ),
        "meter_unavailable": (
            "Wasserzähler und Verbindung prüfen.",
            "Check the water meter and its connection.",
        ),
        "mower_not_docked": (
            "Mäher zur Station schicken und Stationsstatus prüfen.",
            "Return the mower to its dock and check its dock status.",
        ),
        "other_valve_open": (
            "Warten, bis das zweite Ventil geschlossen ist.",
            "Wait until the other valve is closed.",
        ),
        "other_valve_unavailable": (
            "Statusquelle des zweiten Ventils prüfen.",
            "Check the other valve's state source.",
        ),
        "budget_uncertain": (
            "Unvollständige Verbrauchseinträge prüfen. Automatik wartet bis zum nächsten Budgetzeitraum.",
            "Review incomplete consumption records. Automation waits for the next budget period.",
        ),
        "water_budget_exhausted": (
            "Verbrauchslimit prüfen oder nächsten Budgetzeitraum abwarten.",
            "Review the consumption limit or wait for the next budget period.",
        ),
        "outside_schedule": (
            "Erlaubte Wochentage und Uhrzeiten prüfen.",
            "Review allowed weekdays and hours.",
        ),
        "weather_unavailable": (
            "Wetterentität und Vorhersage prüfen.",
            "Check the weather entity and forecast.",
        ),
        "automation_suspended": (
            "Ende der Automatikpause abwarten oder Pause aufheben.",
            "Wait for the automation hold to end or clear it.",
        ),
        "frost": (
            "Auf frostfreie Luft- und Bodentemperaturen warten.",
            "Wait for frost-free air and soil temperatures.",
        ),
    }
    return (
        hints[blocker][
            0 if language.lower().replace("_", "-").split("-", 1)[0] == "de" else 1
        ]
        if blocker in hints
        else reason_text(blocker, language)
    )


def cycle_plan_details(self: IrrigationController) -> dict[str, Any]:
    """Use owned measured flow only; shared-meter traffic while closed is excluded."""
    session = self.state.irrigation_session
    rate = None
    flow_source = "unknown"
    if (
        session
        and not session.get("paused_at")
        and not session.get("closing_reason")
        and not session.get("measurement_gap")
        and session.get("flow_seen")
        and self._valve_state() == "on"
        and self._other_valve_state() == "off"
    ):
        meter_id = session.get("meter_entity_id") or self.coordinator.settings.get(
            CONF_IRRIGATION_FLOW
        )
        observation = self._meter_observation(
            self.hass.states.get(meter_id) if meter_id else None
        )
        if observation.reason == "accepted":
            rate = finite_number(
                session.get("measured_flow_l_min") or session.get("meter_rate_l_min")
            )
        if rate is not None and rate > 0:
            flow_source = "owned_session"
    last = self.state.irrigation_last_session
    if (
        (rate is None or rate <= 0)
        and last
        and not last.get("measurement_gap")
        and not last.get("undone")
    ):
        finished = aware_time(last.get("finished_at"))
        amount, seconds = (
            finite_number(last.get("liters")),
            finite_number(last.get("active_seconds")),
        )
        if (
            finished
            and timedelta(0) <= dt_util.now() - finished <= timedelta(days=7)
            and amount is not None
            and amount > 0
            and seconds is not None
            and seconds >= 60
        ):
            rate = amount / (seconds / 60)
            flow_source = "recent_complete_session"
    soil = self.coordinator.settings.get("soil_type", "loamy")
    infiltration = soil_profile(soil)["infiltration_mm_per_hour"]
    infiltration *= (
        0.65 if self.coordinator.settings.get("compaction") == "compacted" else 1.0
    )
    infiltration *= {"flat": 1.0, "gentle": 0.85, "steep": 0.6}.get(
        self.coordinator.settings.get("slope", "flat"), 1.0
    )
    liters = (
        max(0.0, session["target_liters"] - session["liters"])
        if session
        else self.coordinator.data.watering_liters
        if self.coordinator.data
        else 0.0
    )
    maximum_minutes = float(
        self.coordinator.settings.get(
            CONF_MAX_IRRIGATION_MINUTES, DEFAULT_MAX_IRRIGATION_MINUTES
        )
    )
    if session and (started := aware_time(session.get("started_at"))) is not None:
        maximum_minutes = max(
            0.0,
            maximum_minutes - max(0.0, (dt_util.now() - started).total_seconds()) / 60,
        )
    cycle_minutes = float(self.coordinator.settings.get("irrigation_cycle_minutes", 0))
    first_remaining = None
    soak_remaining = 0.0
    minimum_active = 0.0
    pause_unknown = False
    if session:
        active_seconds = finite_number(session.get("active_seconds")) or 0.0
        active_since = aware_time(session.get("segment_started_at"))
        if not session.get("paused_at") and active_since:
            active_seconds += max(0.0, (dt_util.now() - active_since).total_seconds())
        if session.get("source") == "manual" and not session.get("explicit_target"):
            minimum_active = max(
                0.0,
                float(
                    self.coordinator.settings.get(
                        CONF_MIN_IRRIGATION_MINUTES, DEFAULT_MIN_IRRIGATION_MINUTES
                    )
                )
                - active_seconds / 60,
            )
        segment = aware_time(session.get("segment_started_at"))
        if session.get("paused_at"):
            resume = aware_time(session.get("resume_after"))
            if session.get("pause_reason") == "soak_pause" and resume:
                soak_remaining = max(0.0, (resume - dt_util.now()).total_seconds() / 60)
                first_remaining = cycle_minutes
            else:
                pause_unknown = True
        elif segment and cycle_minutes > 0:
            first_remaining = max(
                0.0,
                cycle_minutes
                - max(0.0, (dt_util.now() - segment).total_seconds()) / 60,
            )
    result = cycle_guidance(
        liters=liters,
        area_m2=float(self.coordinator.settings.get(CONF_AREA, DEFAULT_AREA)),
        flow_l_min=rate,
        infiltration_mm_h=infiltration,
        cycle_minutes=float(
            self.coordinator.settings.get("irrigation_cycle_minutes", 0)
        ),
        soak_minutes=float(self.coordinator.settings.get("irrigation_soak_minutes", 0)),
        maximum_minutes=maximum_minutes,
        first_cycle_remaining_minutes=first_remaining,
        current_soak_remaining_minutes=soak_remaining,
        minimum_active_minutes=minimum_active,
    )
    if pause_unknown:
        result["total_minutes"] = None
        result["review_reasons"].append("cycle_resume_unknown")
    return {
        **result,
        "flow_l_min": rate,
        "flow_source": flow_source,
        "remaining_runtime_minutes": round(maximum_minutes, 1),
        "amount_basis": "remaining_session_target"
        if session
        else "current_recommendation",
        "cycle_phase_estimated": bool(session),
        "current_cycle_remaining_minutes": round(first_remaining, 1)
        if first_remaining is not None
        else None,
        "current_soak_remaining_minutes": round(soak_remaining, 1),
        "resume_time_unknown": pause_unknown,
        "reasons_text": [
            reason_text(code, self.hass.config.language)
            for code in result["review_reasons"]
        ],
    }


def diagnostic_attributes(self: IrrigationController) -> dict[str, Any]:
    """Expose live safety inputs without additional weather requests."""

    from .irrigation import _session_timestamp

    session = self.state.irrigation_session
    meter_id = self.coordinator.settings.get(CONF_IRRIGATION_FLOW)
    meter = self.hass.states.get(meter_id) if meter_id else None
    report = (
        (getattr(meter, "last_reported", None) or meter.last_updated) if meter else None
    )
    reading = _meter_reading(meter)
    return {
        "automatic_blocker": self.automatic_blocker(),
        "next_check": self.next_check_details(),
        "cycle_plan": self.cycle_plan_details(),
        "watering_explanation": dict(self.coordinator.data.watering_explanation)
        if self.coordinator.data
        else {},
        "next_automatic_start": self.next_start_details()["at"],
        "next_start_plan": self.next_start_details(),
        "water_budget": self.budget_details(session),
        "quantity_comparison": irrigation_comparison(
            self.state.water_usage,
            irrigation_context(
                self.coordinator.settings,
                reading[0] if reading else None,
                meter.attributes.get("unit_of_measurement") if meter else None,
            )
            if reading and meter
            else None,
            dt_util.now(),
            self.hass.config.language,
        ),
        "recent_sessions": [
            item
            for item in reversed(self.state.water_usage)
            if item.get("source") == "irrigation"
        ][:10],
        **self.remaining_time_details(),
        "valve_state": self._valve_state(),
        "other_valve_state": self._other_valve_state(),
        "mower_docked": self._mower_is_docked(),
        "meter_reading": meter.state if meter else None,
        "meter_unit": meter.attributes.get("unit_of_measurement") if meter else None,
        "meter_age_seconds": max(0, round((dt_util.now() - report).total_seconds()))
        if report
        else None,
        "meter_attribution": "all_flow_while_lawn_valve_open",
        "session_source": session.get("source") if session else None,
        "session_liters": round(session["liters"], 1)
        if session and session["meter_kind"] != "timer"
        else None,
        "session_target_liters": session.get("target_liters") if session else None,
        "session_elapsed_seconds": round(
            (dt_util.now() - _session_timestamp(session["started_at"])).total_seconds()
        )
        if session
        else None,
        "session_active_seconds": round(
            float(session.get("active_seconds", 0))
            + (
                0
                if session.get("paused_at") or session.get("closing_reason")
                else (
                    dt_util.now()
                    - _session_timestamp(
                        session.get("segment_started_at") or session["started_at"]
                    )
                ).total_seconds()
            )
        )
        if session
        else None,
        "session_paused_seconds": round(
            float(session.get("paused_seconds", 0))
            + (
                (
                    dt_util.now() - _session_timestamp(session["paused_at"])
                ).total_seconds()
                if session.get("paused_at")
                else 0
            )
        )
        if session
        else None,
        "session_measurement_gap": session.get("measurement_gap", False)
        if session
        else None,
        "session_remaining_liters": max(
            0.0, round(session["target_liters"] - session["liters"], 1)
        )
        if session and session["target_liters"] > 0 and session["meter_kind"] != "timer"
        else None,
        "session_progress_percent": min(
            100.0, round(100 * session["liters"] / session["target_liters"], 1)
        )
        if session and session["target_liters"] > 0 and session["meter_kind"] != "timer"
        else None,
        "session_delivered_mm": round(
            session["liters"]
            / float(self.coordinator.settings.get(CONF_AREA, DEFAULT_AREA)),
            2,
        )
        if session and session["meter_kind"] != "timer"
        else None,
        "storage_error": self._storage_error,
        "automatic_conditions": self.automatic_conditions(),
        "automatic_blockers": [
            key for key, passed in self.automatic_conditions().items() if not passed
        ],
        "automation_suspended_until": self.state.irrigation_suspended_until,
        "session_cycle_number": session.get("cycle_number", 1) if session else None,
        "session_pause_reason": session.get("pause_reason") if session else None,
        "session_resume_after": session.get("resume_after") if session else None,
        "session_flow_l_min": (
            reading[1]
            if reading and reading[0] == "rate"
            else session.get("measured_flow_l_min")
        )
        if session
        and not session.get("paused_at")
        and not session.get("closing_reason")
        and self._valve_state() == "on"
        else None,
        "session_remaining_seconds": max(
            0,
            round(
                float(
                    self.coordinator.settings.get(
                        CONF_MAX_IRRIGATION_MINUTES, DEFAULT_MAX_IRRIGATION_MINUTES
                    )
                )
                * 60
                - (
                    dt_util.now() - _session_timestamp(session["started_at"])
                ).total_seconds()
            ),
        )
        if session
        else None,
        "last_session": self.state.irrigation_last_session,
        "water_balance": irrigation_balance(
            self.state.irrigation_last_session, self.hass.config.language
        ),
        "last_stop_reason": self.state.irrigation_last_reason,
        "last_session_liters": self.state.irrigation_last_liters,
        "last_active_seconds": self.state.irrigation_last_active_seconds,
        "last_paused_seconds": self.state.irrigation_last_paused_seconds,
        "last_measurement_gap": self.state.irrigation_last_measurement_gap,
    }
