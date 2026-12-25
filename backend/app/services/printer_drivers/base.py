"""The contract every printer driver meets, whatever brand it talks to.

LayerPal grew out of Bambuddy, where every printer was a Bambu printer and
``BambuMQTTClient`` was the only kind of connection. This module names the part
of that client the rest of the app relies on for *any* printer, so a FlashForge,
Elegoo or other driver can stand in for it.

Two rules keep the layer honest:

* ``PrinterState`` stays the one state model. Every driver reports into it, so
  the UI, WebSocket, notifications and queue need no per-brand branches. Fields a
  brand has no equivalent for keep their defaults.
* Brand-specific features (AMS, K-profiles, HMS, drying, xcam...) are not in the
  protocol. Code that needs them asks ``PrinterManager.get_client()``, which only
  ever returns a Bambu client, so a Bambu-only command can never be sent to a
  printer that would not understand it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, fields
from pathlib import Path
from typing import TYPE_CHECKING, Any, ParamSpec, Protocol, TypeVar, runtime_checkable

if TYPE_CHECKING:
    from backend.app.services.bambu_mqtt import MQTTLogEntry, PrinterState


@dataclass(frozen=True)
class PrinterCapabilities:
    """What a printer can do, so the API and UI can hide what it cannot.

    Defaults are all off: a new driver opts in to each feature it implements.
    """

    # Control
    start_print: bool = False
    stop_print: bool = False
    pause_resume: bool = False
    send_gcode: bool = False
    set_temperatures: bool = False
    chamber_light: bool = False
    print_speed: bool = False  # set_print_speed's four speed modes
    clear_errors: bool = False  # clear_hms_errors does something on this printer
    motion: bool = False  # home and jog the axes through send_gcode (GcodeControl)
    fan_control: bool = False  # set fans one by one (FanControl)
    skip_objects: bool = False  # leave objects of the running print out (ObjectSkipping)
    machine_actions: bool = False  # calibrations, restarts and macros (MachineActions)
    # Hardware the printer reports
    chamber_temperature: bool = False
    multi_material: bool = False  # AMS, CFS, IFS or another filament changer
    # The printer reports the filament it has loaded (trays, an external
    # spool), so the queue checks a job's filament against it. Without it the
    # printer prints whatever is loaded and gets no tray mapping.
    filament_status: bool = False
    # Files and camera
    file_upload: bool = False
    file_list: bool = False  # list the files stored on the printer
    file_download: bool = False  # copy a stored file back
    file_delete: bool = False
    file_browse: bool = False  # folders, not one flat list
    file_preview: bool = False  # 3MF plate previews of stored files
    camera: bool = False
    # Diagnostics
    protocol_log: bool = False  # the printer-traffic log on the debug page


@dataclass
class PrinterCallbacks:
    """Events a driver raises. Each is called from the driver's own thread.

    The names match ``BambuMQTTClient``'s keyword arguments, so the Bambu driver
    can pass them straight through. A driver raises the events it can detect and
    ignores the rest.
    """

    on_state_change: Callable[[PrinterState], None] | None = None
    on_print_start: Callable[[dict], None] | None = None
    on_print_complete: Callable[[dict], None] | None = None
    on_print_running_observed: Callable[[dict], None] | None = None
    on_finish_photo_moment: Callable[[dict], None] | None = None
    on_ams_change: Callable[[list], None] | None = None
    on_fts_inlet_change: Callable[[int, str], None] | None = None
    on_ams_presence_change: Callable[[int, int, bool], None] | None = None
    on_layer_change: Callable[[int], None] | None = None
    on_print_progress: Callable[[int], None] | None = None
    on_bed_temp_update: Callable[[float], None] | None = None
    on_drying_complete: Callable[[int], None] | None = None
    on_drying_cycle_end: Callable[[Any], None] | None = None
    on_assignment_verified: Callable[[int, int, bool, dict], None] | None = None
    on_tray_change: Callable[[int, int], None] | None = None

    def as_kwargs(self) -> dict[str, Any]:
        """All callbacks as keyword arguments, for a client that takes them that way."""
        return {f.name: getattr(self, f.name) for f in fields(self)}


@dataclass(frozen=True)
class ConnectionSettings:
    """What a driver needs to reach one printer.

    ``access_code`` is whatever secret the brand uses: Bambu's LAN access code,
    FlashForge's check code, or empty for printers with no authentication.
    """

    ip_address: str
    serial_number: str
    access_code: str = ""
    model: str | None = None


@dataclass(frozen=True)
class CameraSource:
    """Where a printer's own camera serves pictures over plain HTTP.

    For printers whose camera is not Bambu's RTSPS or chamber-image protocol.
    ``snapshot_url`` answers one JPEG per request; ``stream_url`` is an MJPEG
    stream (``multipart/x-mixed-replace``). Either may be missing.

    A printer with several cameras (Klipper's Moonraker lists them) names each:
    ``id`` stays the same between connections and goes in URLs, ``name`` is
    the printer's own name for it. ``rotation`` (degrees clockwise) and the
    flips are how the printer's configuration says to show it.
    """

    stream_url: str | None = None
    snapshot_url: str | None = None
    id: str = ""
    name: str = ""
    rotation: int = 0
    flip_horizontal: bool = False
    flip_vertical: bool = False


@runtime_checkable
class PrinterFiles(Protocol):
    """The file storage of a printer that has no Bambu FTPS server.

    Blocking calls: run them off the event loop. Paths are as the file browser
    and the queue use them (``/name.gcode``). Calls the printer cannot do
    return their failure value; ``PrinterCapabilities`` says which those are.
    """

    def upload(
        self,
        local_path: Path,
        remote_path: str,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> bool: ...

    def list_files(self, path: str = "/") -> list[dict] | None:
        """Entries with ``name``, ``is_directory``, ``size`` and ``mtime``; None if unreachable."""
        ...

    def delete_file(self, remote_path: str) -> bool:
        """True once deleted. Raises ``FileNotFoundError`` when the file isn't on the printer."""
        ...

    def download_file(self, remote_path: str) -> bytes | None: ...

    def storage_info(self) -> dict | None:
        """``used_bytes`` and ``free_bytes``, either of them None when unknown."""
        ...

    def thumbnail(self, remote_path: str) -> tuple[bytes, str] | None:
        """A stored file's preview image and its media type."""
        ...


@runtime_checkable
class TemperatureControl(Protocol):
    """A driver that sets heater targets itself (Bambu's client has its own methods)."""

    state: PrinterState

    def set_temperature(self, heater: str, target: int) -> bool:
        """``heater`` is ``nozzle``, ``bed`` or ``chamber``; returns False for one it lacks."""
        ...


@runtime_checkable
class HeaterControl(Protocol):
    """A driver that reports each heater (``state.heaters``) and sets any of them.

    For printers with more than a nozzle, a bed and a chamber: several print
    heads, a bed in zones. ``heater_id`` is an ``id`` from ``state.heaters``.
    """

    state: PrinterState

    def set_heater(self, heater_id: str, target: int) -> bool: ...


@runtime_checkable
class FanControl(Protocol):
    """A driver that reports each fan (``state.fans``) and sets the ones it can."""

    state: PrinterState

    def set_fan(self, fan_id: str, percent: int) -> bool: ...


@runtime_checkable
class GcodeControl(Protocol):
    """A driver that runs G-code it is given: homing and jogging use it.

    Blocking; True once the printer runs it (homing may go on for minutes).
    """

    state: PrinterState

    def send_gcode(self, gcode: str) -> bool: ...


@runtime_checkable
class ObjectSkipping(Protocol):
    """A driver that fills ``state.printable_objects`` and leaves objects out of the running print."""

    state: PrinterState

    def skip_objects(self, object_ids: list[int]) -> bool: ...


@runtime_checkable
class MachineActions(Protocol):
    """Things to run on an idle printer: calibrations, restarts, the printer's macros.

    ``machine_actions`` lists them as dicts with ``id``, ``kind``, ``name``,
    ``description``, ``needs_idle`` (moves the printer, so not while printing)
    and ``available`` (it can run now).
    """

    def machine_actions(self) -> list[dict]: ...

    def run_machine_action(self, action_id: str) -> bool: ...


@runtime_checkable
class FilamentSensorControl(Protocol):
    """A driver whose filament sensors (``state.filament_sensors``) can be switched off and on."""

    state: PrinterState

    def set_filament_sensor(self, sensor_id: str, enabled: bool) -> bool: ...


@runtime_checkable
class PrinterDriver(Protocol):
    """A live connection to one printer.

    ``BambuMQTTClient`` already satisfies this protocol; other drivers implement
    it directly.
    """

    state: PrinterState

    def connect(self) -> None:
        """Start connecting. Returns at once; progress shows in ``state.connected``."""
        ...

    def disconnect(self, timeout: float = 0) -> None:
        """Stop and release the connection, waiting up to ``timeout`` seconds."""
        ...

    def check_staleness(self) -> bool:
        """Mark the printer offline if it has gone quiet. Returns ``state.connected``."""
        ...

    def request_status_update(self) -> bool:
        """Ask the printer for a full status report now."""
        ...

    # Starts printing a file already on the printer:
    # ``start_print(filename, plate_id=1, **options) -> bool``. ``options`` carries
    # brand-specific settings (Bambu's AMS mapping, bed levelling and so on), so
    # each driver declares the ones it takes and accepts the rest as ``**_``.
    # Typed loosely because Bambu's method spells its options out one by one.
    start_print: Callable[..., bool]

    def stop_print(self) -> bool: ...

    def pause_print(self) -> bool: ...

    def resume_print(self) -> bool: ...

    def set_chamber_light(self, on: bool) -> bool: ...

    def set_print_speed(self, mode: int) -> bool:
        """Bambu's speed modes: 1 silent, 2 standard, 3 sport, 4 ludicrous."""
        ...

    def clear_hms_errors(self) -> bool:
        """Clear the printer's error state (Bambu HMS, FlashForge's platform alert)."""
        ...

    def mark_power_off(self) -> bool:
        """Presume the printer lost power (its smart plug was switched off).

        Returns True when that changed the state, so the caller broadcasts it.
        """
        ...

    def begin_upload(self) -> None:
        """A file upload started: silence from the printer is expected until ``end_upload``."""
        ...

    def end_upload(self) -> None: ...

    def enable_logging(self, enabled: bool = True) -> None: ...

    def get_logs(self) -> list[MQTTLogEntry]: ...

    def clear_logs(self) -> None: ...

    @property
    def logging_enabled(self) -> bool: ...


# A driver whose calls wait on the printer (blocking HTTP: FlashForge's API,
# Klipper's Moonraker) sets ``blocking_io = True`` on its class. Async code calls
# such a driver through ``call_driver``, so a slow answer (a PAUSE macro's parking
# move, say) stalls neither the event loop nor every other printer. Bambu's MQTT
# client doesn't set it: its calls only queue a publish.

_Params = ParamSpec("_Params")
_Result = TypeVar("_Result")


def blocks(driver: object | None) -> bool:
    """Whether ``driver`` declares that its calls wait on the printer."""
    return driver is not None and getattr(type(driver), "blocking_io", False) is True


async def call_driver(
    driver: object | None,
    call: Callable[_Params, _Result],
    /,
    *args: _Params.args,
    **kwargs: _Params.kwargs,
) -> _Result:
    """``call(*args, **kwargs)`` from async code, for ``driver``'s printer.

    ``call`` is one of ``driver``'s methods, or a ``PrinterManager`` method that
    ends in one (``printer_manager.start_print``). It runs in a worker thread when
    ``driver`` blocks, and directly otherwise, as before.
    """
    if blocks(driver):
        return await asyncio.to_thread(call, *args, **kwargs)
    return call(*args, **kwargs)


# A driver may also have a ``capabilities`` attribute: a ``PrinterCapabilities``
# from what the connected printer reported (its objects list, say), or None
# until it knows. ``PrinterManager.get_capabilities`` prefers it to the
# model-based answer of ``DriverSpec.capabilities``.
