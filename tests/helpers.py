"""Home Assistant test helpers across 2026.10 and 2026.12 releases."""

from importlib.util import find_spec

if find_spec("pytest_homeassistant") is not None:
    from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
    from pytest_homeassistant.components.diagnostics import (
        get_diagnostics_for_config_entry,
    )
    from pytest_homeassistant.typing import ClientSessionGenerator
else:
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        async_fire_time_changed,
    )
    from pytest_homeassistant_custom_component.components.diagnostics import (
        get_diagnostics_for_config_entry,
    )
    from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

__all__ = [
    "ClientSessionGenerator",
    "MockConfigEntry",
    "async_fire_time_changed",
    "get_diagnostics_for_config_entry",
]
