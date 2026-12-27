"""Pytest fixtures for Hyperice BLE."""

from collections.abc import Generator
from unittest.mock import patch

import pytest

import custom_components  # noqa: F401
from custom_components.hyperice_ble.const import DOMAIN

from .sim import SimNetwork

USAGE_REPORT_LOGGER = "homeassistant.helpers.frame"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable loading custom_components/ in every test."""
    del enable_custom_integrations


@pytest.fixture(autouse=True)
def auto_enable_bluetooth(
    auto_enable_custom_integrations: None, enable_bluetooth: None
) -> None:
    """Enable Home Assistant's mocked Bluetooth manager."""
    del auto_enable_custom_integrations, enable_bluetooth


@pytest.fixture(autouse=True)
def fail_on_usage_report(caplog: pytest.LogCaptureFixture) -> Generator[None]:
    """Fail if Home Assistant logs any deprecated API usage for hyperice_ble."""
    yield
    reports = [
        record.getMessage()
        for when in ("setup", "call")
        for record in caplog.get_records(when)
        if record.name == USAGE_REPORT_LOGGER and DOMAIN in record.getMessage()
    ]
    assert not reports


@pytest.fixture(autouse=True)
def auto_mock_storage(hass_storage: dict[str, object]) -> None:
    """Keep Home Assistant storage in memory."""
    del hass_storage


@pytest.fixture
def network() -> Generator[SimNetwork]:
    """Provide a simulated Bluetooth network with fast retry timers."""
    simulated = SimNetwork()
    with (
        patch(
            "custom_components.hyperice_ble.coordinator.establish_connection",
            simulated.establish_connection,
        ),
        patch(
            "custom_components.hyperice_ble.verify.establish_connection",
            simulated.establish_connection,
        ),
        patch("custom_components.hyperice_ble.coordinator.RECONNECT_MIN", 0.01),
        patch("custom_components.hyperice_ble.coordinator.RECONNECT_MAX", 0.05),
        patch(
            "custom_components.hyperice_ble.coordinator.GREETING_REJECTED_RETRY",
            0.05,
        ),
        patch(
            "custom_components.hyperice_ble.coordinator.READ_ONLY_POLL_INTERVAL",
            0.05,
        ),
    ):
        yield simulated
