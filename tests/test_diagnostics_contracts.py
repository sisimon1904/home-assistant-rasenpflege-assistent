"""Verify extracted diagnostic views retain the public read-only contracts.

File: tests/test_diagnostics_contracts.py

The controller and coordinator remain responsible for state changes. Reading
these views must not command hardware or persist a new state.
"""

from copy import deepcopy
from unittest.mock import AsyncMock, patch

from custom_components.rasenpflege_assistent import (
    coordinator_diagnostics,
    irrigation_diagnostics,
)
from tests.test_irrigation import _controller


async def test_extracted_views_match_public_interfaces_without_writes(hass, freezer):
    """Both public wrappers and extracted views expose the same evidence."""
    from tests.test_release_3120 import NOW

    freezer.move_to(NOW)
    controller = _controller(hass)
    coordinator = controller.coordinator
    before = deepcopy(coordinator.state)
    with patch.object(
        type(hass.services), "async_call", new_callable=AsyncMock
    ) as service_calls:
        for name in (
            "input_diagnostics",
            "model_diagnostics",
            "insight_diagnostics",
            "update_diagnostics",
        ):
            assert getattr(coordinator, name)() == getattr(
                coordinator_diagnostics, name
            )(coordinator)
        assert coordinator.insight_diagnostics(True) == (
            coordinator_diagnostics.insight_diagnostics(coordinator, True)
        )
        for name in (
            "budget_details",
            "next_check_details",
            "next_start_details",
            "remaining_time_details",
            "automatic_conditions",
            "cycle_plan_details",
            "diagnostic_attributes",
        ):
            assert getattr(controller, name)() == getattr(irrigation_diagnostics, name)(
                controller
            )
        assert controller.action_hint("de") == irrigation_diagnostics.action_hint(
            controller, "de"
        )
    service_calls.assert_not_called()
    coordinator._store.async_save.assert_not_called()
    assert coordinator.state == before
