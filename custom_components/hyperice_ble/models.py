"""Runtime state models for Hyperice BLE."""

from dataclasses import dataclass
import datetime as dt

from .protocol import FaultKind, HeatChoice, SessionState, VibrationChoice


@dataclass(slots=True)
class VenomState:
    """Current telemetry and session state of one Hyperice Venom 2 wrap."""

    name: str
    firmware_version: str | None = None
    battery: int | None = None
    resting_battery: int | None = None
    raw_battery: int | None = None
    wrap_temperature_f: float | None = None
    heat: HeatChoice | None = None
    vibration: VibrationChoice | None = None
    remaining_seconds: int | None = None
    duration_minutes: int | None = None
    session_state: SessionState | None = None
    fault: FaultKind | None = None
    rssi: int | None = None
    last_sync: dt.datetime | None = None
    in_range: bool = False
    in_session: bool = False
