"""A stand-in printer driver of another brand, for testing the driver contract.

It meets ``PrinterDriver`` and the optional controls (temperatures, heaters and
fans by id, G-code, machine actions) with calls that only record what they
were asked, and serves files and cameras from lists a test fills in. Register
it with ``registered_standin()``; it is gone again afterwards.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from backend.app.services.bambu_mqtt import PrinterState
from backend.app.services.printer_drivers import (
    CameraSource,
    ConnectionSettings,
    DriverSpec,
    PrinterCallbacks,
    PrinterCapabilities,
    register_driver,
    registry,
)

STANDIN = "standin"
STANDIN_MODEL = "Stand-in 1"


@dataclass
class StandinDriver:
    """A connection to a stand-in printer. Its calls wait on the printer, as HTTP drivers' do."""

    settings: ConnectionSettings
    callbacks: PrinterCallbacks | None = None
    state: PrinterState = field(default_factory=PrinterState)
    calls: list[tuple[Any, ...]] = field(default_factory=list)
    answer: bool = True

    blocking_io = True

    def _record(self, *call: Any) -> bool:
        self.calls.append(call)
        return self.answer

    def connect(self) -> None:
        self.state.connected = True

    def disconnect(self, timeout: float = 0) -> None:
        self.state.connected = False

    def check_staleness(self) -> bool:
        return self.state.connected

    def request_status_update(self) -> bool:
        return self._record("request_status_update")

    def start_print(self, filename: str, plate_id: int = 1, **options: Any) -> bool:
        return self._record("start_print", filename, plate_id)

    def stop_print(self) -> bool:
        return self._record("stop_print")

    def pause_print(self) -> bool:
        return self._record("pause_print")

    def resume_print(self) -> bool:
        return self._record("resume_print")

    def set_chamber_light(self, on: bool) -> bool:
        return self._record("set_chamber_light", on)

    def set_print_speed(self, mode: int) -> bool:
        return self._record("set_print_speed", mode)

    def clear_hms_errors(self) -> bool:
        return self._record("clear_hms_errors")

    def mark_power_off(self) -> bool:
        return False

    def begin_upload(self) -> None:
        pass

    def end_upload(self) -> None:
        pass

    def enable_logging(self, enabled: bool = True) -> None:
        pass

    def get_logs(self) -> list:
        return []

    def clear_logs(self) -> None:
        pass

    @property
    def logging_enabled(self) -> bool:
        return False

    # Optional controls
    def set_temperature(self, heater: str, target: int) -> bool:
        return self._record("set_temperature", heater, target)

    def set_heater(self, heater_id: str, target: int) -> bool:
        return self._record("set_heater", heater_id, target)

    def set_fan(self, fan_id: str, percent: int) -> bool:
        return self._record("set_fan", fan_id, percent)

    def send_gcode(self, gcode: str) -> bool:
        return self._record("send_gcode", gcode)


class StandinFiles:
    """A stand-in printer's file storage."""

    def __init__(self, settings: ConnectionSettings) -> None:
        self.settings = settings

    def upload(self, local_path: Path, remote_path: str, progress_callback=None) -> bool:
        return True

    def list_files(self, path: str = "/") -> list[dict] | None:
        return []

    def delete_file(self, remote_path: str) -> bool:
        return True

    def download_file(self, remote_path: str) -> bytes | None:
        return None

    def storage_info(self) -> dict | None:
        return {"used_bytes": None, "free_bytes": None}

    def thumbnail(self, remote_path: str) -> tuple[bytes, str] | None:
        return None


async def _probe(settings: ConnectionSettings) -> dict[str, Any]:
    return {"success": True, "state": "IDLE", "model": None, "reason": None, "serial_number": "STANDIN-1"}


def _capabilities(model: str | None) -> PrinterCapabilities:
    return PrinterCapabilities(
        start_print=True,
        stop_print=True,
        pause_resume=True,
        send_gcode=True,
        set_temperatures=True,
        chamber_light=True,
        print_speed=True,
        clear_errors=True,
        motion=True,
        fan_control=True,
        file_upload=True,
        file_list=True,
        file_download=True,
        file_delete=True,
        camera=True,
    )


def standin_spec(cameras: list[CameraSource] | None = None, **overrides: Any) -> DriverSpec:
    """The stand-in brand: no serial or access code needed, a port in the address, a typed model.

    ``cameras`` is read at each call, so a test can change it.
    """
    shown = cameras if cameras is not None else []
    spec = DriverSpec(
        vendor=STANDIN,
        display_name="Stand-in (HTTP)",
        create=lambda settings, callbacks: StandinDriver(settings, callbacks),
        probe=_probe,
        capabilities=_capabilities,
        models=(STANDIN_MODEL,),
        other_models=True,
        files=StandinFiles,
        camera=lambda settings: shown[0] if shown else None,
        cameras=lambda settings: list(shown),
        matches_model=lambda model: "".join((model or "").lower().split()) == "stand-in1",
        serial_number_required=False,
        access_code_required=False,
        access_code_max_length=64,
        address_has_port=True,
        slicer="orcaslicer",
    )
    return replace(spec, **overrides)


@contextmanager
def registered_standin(cameras: list[CameraSource] | None = None, **overrides: Any) -> Iterator[DriverSpec]:
    """Register the stand-in brand for the duration of a test."""
    spec = standin_spec(cameras, **overrides)
    register_driver(spec)
    try:
        yield spec
    finally:
        registry._drivers.pop(STANDIN, None)
