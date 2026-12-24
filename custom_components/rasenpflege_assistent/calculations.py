"""Compatibility exports for the original calculation API.

File: custom_components/rasenpflege_assistent/calculations.py

New callers may import the individual domain modules directly.
"""

from .care_rules import (
    days_since,
    fertilizing_recommendation,
    lawn_status,
    next_lawn_action,
)
from .growth import (
    grassland_temperature_increment,
    growth_state,
)
from .mowing_rules import (
    mower_recommendation,
    mower_state,
)
from .soil_model import (
    SOIL_PROFILES,
    assess_soil_confidence,
    extraterrestrial_radiation,
    hargreaves_evapotranspiration,
    interval_evapotranspiration,
    penman_monteith_evapotranspiration,
    soil_capacity,
    soil_profile,
    update_soil_water,
    update_soil_water_balance,
)
from .watering import (
    watering_recommendation,
)
from .weather import (
    forecast_coverage_hours,
    next_forecast_rain_at,
    precipitation_rate_amounts,
    recommended_watering_window,
    sum_forecast_rain,
    sum_hourly_forecast_rain,
)

__all__ = [
    "SOIL_PROFILES",
    "assess_soil_confidence",
    "days_since",
    "extraterrestrial_radiation",
    "fertilizing_recommendation",
    "forecast_coverage_hours",
    "grassland_temperature_increment",
    "growth_state",
    "hargreaves_evapotranspiration",
    "interval_evapotranspiration",
    "lawn_status",
    "mower_recommendation",
    "mower_state",
    "next_forecast_rain_at",
    "next_lawn_action",
    "penman_monteith_evapotranspiration",
    "precipitation_rate_amounts",
    "recommended_watering_window",
    "soil_capacity",
    "soil_profile",
    "sum_forecast_rain",
    "sum_hourly_forecast_rain",
    "update_soil_water",
    "update_soil_water_balance",
    "watering_recommendation",
]
