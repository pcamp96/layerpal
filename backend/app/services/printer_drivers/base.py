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

from collections.abc import Callable
from dataclasses import dataclass, fields
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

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
    # Hardware the printer reports
    chamber_temperature: bool = False
    multi_material: bool = False  # AMS, CFS, IFS or another filament changer
    # Files and camera
    file_upload: bool = False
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
