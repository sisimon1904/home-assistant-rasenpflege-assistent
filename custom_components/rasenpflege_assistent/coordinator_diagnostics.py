"""Read-only coordinator diagnostics and evidence snapshots.

File: custom_components/rasenpflege_assistent/coordinator_diagnostics.py

These functions inspect the coordinator's current observations and stored
calculation evidence without commanding equipment or mutating model state.
"""

from __future__ import annotations

import math
from copy import deepcopy
from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

from .const import (
    CONF_FLOW_START_GRACE,
    CONF_LEAF_WETNESS_ENTITY,
    CONF_PRECIPITATION_ENTITY,
    CONF_SOIL_MOISTURE_ENTITY,
    CONF_SOIL_SENSOR_DRY,
    CONF_SOIL_SENSOR_MAX_AGE,
    CONF_SOIL_SENSOR_WET,
    CONF_SOIL_TEMPERATURE_ENTITY,
    CONF_TEMPERATURE_ENTITY,
    CONF_WEATHER_ENTITY,
    DEFAULT_FLOW_START_GRACE,
    DEFAULT_SOIL_SENSOR_DRY,
    DEFAULT_SOIL_SENSOR_MAX_AGE,
    DEFAULT_SOIL_SENSOR_WET,
    PRECIPITATION_RATE_STALE_AFTER,
    SOIL_SENSOR_BLEND_FACTOR,
    UPDATE_INTERVAL,
)
from .everyday import sensor_review, weekly_comparison
from .explanations import reason_text
from .guidance import (
    soil_explanation,
)
from .inputs import meter_observation
from .insights import (
    HISTORY_DAYS,
    HISTORY_LIMIT,
    aware_time,
    calibration_advice,
    restore_history,
    watering_response,
)

if TYPE_CHECKING:
    from .coordinator import LawnCoordinator


def input_diagnostics(self: LawnCoordinator) -> dict[str, Any]:
    """Explain why physical measurements are accepted or discarded.

    Report source selection, availability and freshness from current HA
    states. These attributes help explain blockers without requesting
    replacement readings from devices or weather providers.
    """
    result = {}
    for key in (
        CONF_SOIL_MOISTURE_ENTITY,
        CONF_SOIL_TEMPERATURE_ENTITY,
        CONF_LEAF_WETNESS_ENTITY,
    ):
        entity_id = self.settings.get(key)
        state = self.hass.states.get(entity_id) if entity_id else None
        age = (
            max(
                0,
                round(
                    (dt_util.now() - self._reported_at(state)).total_seconds() / 60,
                    1,
                ),
            )
            if state
            else None
        )
        reason = (
            "not_configured"
            if not entity_id
            else "missing"
            if state is None
            else "unavailable"
            if state.state in {"unknown", "unavailable"}
            else "stale"
            if not self._soil_sensor_fresh(state)
            else "accepted"
        )
        if reason == "accepted" and state is not None:
            if key == CONF_LEAF_WETNESS_ENTITY:
                valid = state.state in {"on", "off"}
            elif key == CONF_SOIL_MOISTURE_ENTITY:
                valid = self._read_soil_moisture()[0] is not None
            else:
                valid = self._read_soil_temperature() is not None
            if not valid:
                reason = "invalid"
        result[key] = {
            "entity_id": entity_id,
            "value": state.state if state else None,
            "unit": state.attributes.get("unit_of_measurement") if state else None,
            "age_minutes": age,
            "maximum_age_minutes": self.settings.get(
                CONF_SOIL_SENSOR_MAX_AGE, DEFAULT_SOIL_SENSOR_MAX_AGE
            ),
            "reason": reason,
            "reported_at": self._reported_at(state).isoformat() if state else None,
            "normalized_value": (
                self._read_soil_moisture()[0]
                if key == CONF_SOIL_MOISTURE_ENTITY
                else self._read_soil_temperature()
                if key == CONF_SOIL_TEMPERATURE_ENTITY
                else state.state == "on"
                if state and reason == "accepted"
                else None
            ),
            "normalized_unit": "°C"
            if key == CONF_SOIL_TEMPERATURE_ENTITY
            else "%"
            if key == CONF_SOIL_MOISTURE_ENTITY
            else None,
        }
    now = dt_util.now()
    temperature, selected_temperature_source, _ = self._read_temperature(now)
    weather = self._read_weather_conditions(now)
    rain_id = (
        self.settings.get(CONF_PRECIPITATION_ENTITY)
        or self._find_openweathermap_precipitation_entity()
    )
    sources = {
        CONF_WEATHER_ENTITY: self.settings.get(CONF_WEATHER_ENTITY),
        CONF_TEMPERATURE_ENTITY: self.settings.get(CONF_TEMPERATURE_ENTITY),
        CONF_PRECIPITATION_ENTITY: rain_id,
        "irrigation_flow": self.settings.get("irrigation_flow"),
        "irrigation_valve": self.settings.get("irrigation_valve"),
        "other_valve": self.settings.get("other_valve"),
        "mower_location": self.settings.get("mower_location"),
    }
    for key, entity_id in sources.items():
        state = self.hass.states.get(entity_id) if entity_id else None
        reason = (
            "not_configured"
            if not entity_id
            else "missing"
            if state is None
            else "unavailable"
            if state.state in {"unknown", "unavailable"}
            else "accepted"
        )
        normalized: Any = None
        normalized_unit: str | None = None
        if state and reason == "accepted":
            if key == CONF_WEATHER_ENTITY:
                normalized = {
                    name: weather.get(name)
                    for name in (
                        "humidity",
                        "wind_speed_m_s",
                        "cloud_coverage",
                        "pressure_hpa",
                        "dew_point",
                    )
                }
                reason = "stale" if weather.get("stale", True) else "accepted"
            elif key == CONF_TEMPERATURE_ENTITY:
                normalized = (
                    temperature if selected_temperature_source == entity_id else None
                )
                normalized_unit = "°C"
                reason = "accepted" if normalized is not None else "invalid_or_stale"
            elif key == "irrigation_flow":
                observation = meter_observation(
                    state,
                    now,
                    int(
                        self.settings.get(
                            CONF_FLOW_START_GRACE, DEFAULT_FLOW_START_GRACE
                        )
                    ),
                )
                reading = observation.reading
                normalized = reading[1] if reading else None
                normalized_unit = (
                    "L"
                    if reading and reading[0] == "volume"
                    else "L/min"
                    if reading
                    else None
                )
                reason = observation.reason
            elif key == CONF_PRECIPITATION_ENTITY:
                try:
                    value = float(state.state)
                    unit = state.attributes.get("unit_of_measurement", "mm")
                    if (
                        not math.isfinite(value)
                        or value < 0
                        or unit not in {"mm", "mm/h", "in", "in/h"}
                    ):
                        raise ValueError("Invalid rain input")
                    normalized = value * 25.4 if unit.startswith("in") else value
                    normalized_unit = "mm/h" if unit.endswith("/h") else "mm"
                    if self._reported_at(state) > now or (
                        unit.endswith("/h")
                        and now - self._reported_at(state)
                        > PRECIPITATION_RATE_STALE_AFTER
                    ):
                        reason = "stale"
                except (TypeError, ValueError):
                    reason = "invalid"
            else:
                normalized = state.state
        result[key] = {
            "entity_id": entity_id,
            "value": state.state if state else None,
            "unit": state.attributes.get("unit_of_measurement") if state else None,
            "reported_at": self._reported_at(state).isoformat() if state else None,
            "age_minutes": round(
                (now - self._reported_at(state)).total_seconds() / 60, 1
            )
            if state
            else None,
            "normalized_value": normalized,
            "normalized_unit": normalized_unit,
            "reason": reason,
        }
    weather_id = sources[CONF_WEATHER_ENTITY]
    weather_state = self.hass.states.get(weather_id) if weather_id else None
    result[CONF_WEATHER_ENTITY]["raw_attributes"] = {
        name: weather_state.attributes.get(name) if weather_state else None
        for name in (
            "temperature",
            "temperature_unit",
            "humidity",
            "wind_speed",
            "wind_speed_unit",
            "cloud_coverage",
            "pressure",
            "pressure_unit",
            "dew_point",
        )
    }
    # Preserve invalid provider evidence as text; JSON has no NaN/infinity.
    raw_attributes = result[CONF_WEATHER_ENTITY]["raw_attributes"]
    for name, value in raw_attributes.items():
        if isinstance(value, float) and not math.isfinite(value):
            raw_attributes[name] = str(value)
    result[CONF_TEMPERATURE_ENTITY]["effective_source"] = selected_temperature_source
    return result


def model_diagnostics(self: LawnCoordinator) -> dict[str, Any]:
    """Explain the last soil calculation; never trigger a refresh or write."""
    return {
        "confidence": deepcopy(self._last_model_confidence),
        "last_balance": deepcopy(self._last_soil_trace),
        "explanation": soil_explanation(
            self._last_soil_trace,
            self.state.maintenance_history,
            dt_util.now(),
            self.hass.config.language,
        ),
        "moisture_basis": "percentage_of_modeled_plant_available_capacity",
        "field_validated": False,
        "assumptions": [
            "single_root_zone_bucket",
            "profile_based_soil_parameters",
            "estimated_solar_radiation",
            "estimated_day_night_distribution",
        ],
    }


def insight_diagnostics(
    self: LawnCoordinator, include_history: bool = False
) -> dict[str, Any]:
    """Return bounded evidence and advice; attribute reads never add samples."""
    now = dt_util.now()
    history = restore_history(self.state.model_observations, now)
    advice = calibration_advice(history)
    response = watering_response(history, self.state.irrigation_last_session)
    language = self.hass.config.language
    review = sensor_review(history, bool(self.settings.get(CONF_SOIL_MOISTURE_ENTITY)))
    weather = self._read_weather_conditions(now)
    gaps = []
    if self.state.daily_rain_unknown:
        gaps.append("observed_rain_unknown")
    if weather.get("stale", True):
        gaps.append("weather_stale")
    if self.data and self.data.forecast_stale:
        gaps.append("forecast_stale")
    if self.state.last_soil_model_gap_hours > 0:
        gaps.append("model_interval_gap")
    measured, _ = self._read_soil_moisture()
    basis = "soil_sensor_supported" if measured is not None else "soil_model_only"
    return {
        "soil_evidence": {
            "basis": basis,
            "basis_text": reason_text(basis, language),
            "current_sensor_percent": measured,
            "input_reason": self.input_diagnostics()[CONF_SOIL_MOISTURE_ENTITY][
                "reason"
            ],
            "sensor_blend_fraction": SOIL_SENSOR_BLEND_FACTOR,
            "last_correction_at": self.state.soil_sensor_last_calibrated_at
            if (correction := aware_time(self.state.soil_sensor_last_calibrated_at))
            is not None
            and correction <= now
            else None,
            "model_still_used": True,
            "field_accuracy_confirmed": False,
        },
        "weekly_comparison": weekly_comparison(history, self.state.water_usage, now),
        "sensor_review": {
            **review,
            "reasons_text": [reason_text(code, language) for code in review["reasons"]],
        },
        "initialization": {
            "model_initialized_at": self.state.model_initialized_at,
            "creation_time_known": self.state.model_initialized_at is not None,
            "diagnostic_recording_since": self.state.diagnostic_recording_since,
            "missing_historical_temperature_days": self.state.missing_temperature_days,
            "history_retention_days": HISTORY_DAYS,
            "history_limit": HISTORY_LIMIT,
        },
        "data_gaps": {
            "reasons": gaps,
            "reasons_text": [reason_text(code, language) for code in gaps],
            "last_model_gap_at": self.state.last_soil_model_gap_at,
            "unintegrated_hours": self.state.last_soil_model_gap_hours,
            "history_contains_gap": self.state.last_soil_model_gap_at is not None,
            "impact_text": reason_text("model_gap_impact", language)
            if self.state.last_soil_model_gap_at is not None
            else None,
            "recovery_basis": "fresh_soil_measurement"
            if measured is not None
            else "model_estimate",
            "interval_gap_cause": "not_recorded"
            if self.state.last_soil_model_gap_hours
            else None,
        },
        "calibration": {
            **advice,
            "soil_sensor_entity": self.settings.get(CONF_SOIL_MOISTURE_ENTITY),
            "dry_reference": self.settings.get(
                CONF_SOIL_SENSOR_DRY, DEFAULT_SOIL_SENSOR_DRY
            ),
            "wet_reference": self.settings.get(
                CONF_SOIL_SENSOR_WET, DEFAULT_SOIL_SENSOR_WET
            ),
            "reasons_text": [reason_text(code, language) for code in advice["reasons"]],
        },
        "watering_response": {
            **response,
            "reasons_text": [
                reason_text(code, language) for code in response["reasons"]
            ],
        },
        "history": deepcopy(history if include_history else history[-24:]),
        "stored_history_count": len(history),
    }


def update_diagnostics(self: LawnCoordinator) -> dict[str, Any]:
    """Separate successful calculation evidence from current HA inputs.

    Live diagnostics may already reflect a new sensor report while the
    recommendation still comes from the previous scheduled calculation.
    Keep its original evidence stable even during live irrigation updates.
    """
    now = dt_util.now()
    air, source, _ = self._read_temperature(now)
    last = aware_time(self._last_calculation_success_at)
    age = max(0.0, (now - last).total_seconds() / 60) if last else None
    failed = bool(
        self._last_calculation_failure_at
        and (
            last is None
            or (failure := aware_time(self._last_calculation_failure_at)) is not None
            and failure > last
        )
    )
    return {
        "last_success_at": self._last_calculation_success_at,
        "last_failure_at": self._last_calculation_failure_at,
        "last_error_type": self._last_calculation_error_type,
        "last_update_success": self.last_update_success,
        "calculation_age_minutes": round(age, 1) if age is not None else None,
        "last_attempt_failed": failed or not self.last_update_success,
        "recommendations_stale": failed
        or not self.last_update_success
        or age is None
        or last is not None
        and last > now
        or age > UPDATE_INTERVAL.total_seconds() / 60 + 2,
        "calculated_inputs": dict(self._last_calculated_inputs)
        if self._last_calculated_inputs is not None
        else None,
        "live_inputs": {
            "observed_at": now.isoformat(),
            "air_temperature_c": air,
            "temperature_source": source,
            "soil_temperature_c": self._read_soil_temperature(),
        },
    }
