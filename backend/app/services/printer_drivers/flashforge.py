"""The FlashForge driver: the Creator 5 Pro's LAN HTTP API (port 8898).

The printer is polled over HTTP with its serial number and check code; see
``docs/flashforge-local-api.md``. It has no AMS, no MQTT and no FTP, so the
Bambu-only features stay off for it.
"""

from __future__ import annotations

from typing import Any

from backend.app.services import flashforge_local
from backend.app.services.printer_drivers.base import (
    ConnectionSettings,
    PrinterCallbacks,
    PrinterCapabilities,
    PrinterDriver,
)
from backend.app.services.printer_drivers.registry import DriverSpec, register_driver

VENDOR = "flashforge"


def create(settings: ConnectionSettings, callbacks: PrinterCallbacks) -> PrinterDriver:
    return flashforge_local.FlashForgeLocalClient(
        ip_address=settings.ip_address,
        serial_number=settings.serial_number,
        access_code=settings.access_code,
        model=settings.model,
        on_state_change=callbacks.on_state_change,
        on_print_start=callbacks.on_print_start,
        on_print_complete=callbacks.on_print_complete,
    )


async def probe(settings: ConnectionSettings) -> dict[str, Any]:
    result = await flashforge_local.probe_flashforge_connection(
        settings.ip_address, settings.serial_number, settings.access_code
    )
    result.setdefault("reason", None)
    return result


def capabilities(model: str | None) -> PrinterCapabilities:
    return PrinterCapabilities(
        start_print=True,
        stop_print=True,
        pause_resume=True,
        set_temperatures=True,
        chamber_light=True,
        chamber_temperature=True,
        file_upload=True,
        camera=True,
    )


SPEC = DriverSpec(
    vendor=VENDOR,
    display_name="FlashForge",
    create=create,
    probe=probe,
    capabilities=capabilities,
)


def register() -> None:
    register_driver(SPEC)
