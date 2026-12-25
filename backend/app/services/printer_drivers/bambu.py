"""The Bambu Lab driver: Bambuddy's MQTT client, registered as one driver among several.

``BambuMQTTClient`` already meets ``PrinterDriver``, so this module only builds
it, probes a connection, and says what Bambu printers can do.
"""

from __future__ import annotations

import asyncio
from typing import Any

from backend.app.services import bambu_mqtt
from backend.app.services.printer_drivers.base import (
    ConnectionSettings,
    PrinterCallbacks,
    PrinterCapabilities,
    PrinterDriver,
)
from backend.app.services.printer_drivers.registry import DriverSpec, register_driver

VENDOR = "bambu"

# Bambu's MQTT broker on P1/A1 models can take several seconds to finish the
# TLS handshake, so a probe waits this long before calling the printer
# unreachable. Happy-path connections still finish in about 1-2 s.
PROBE_TIMEOUT_SECONDS = 8.0
PROBE_POLL_INTERVAL_SECONDS = 0.2


def create(settings: ConnectionSettings, callbacks: PrinterCallbacks) -> PrinterDriver:
    return bambu_mqtt.BambuMQTTClient(
        ip_address=settings.ip_address,
        serial_number=settings.serial_number,
        access_code=settings.access_code,
        model=settings.model,
        **callbacks.as_kwargs(),
    )


async def probe(settings: ConnectionSettings) -> dict[str, Any]:
    """Test a connection without saving anything.

    Tears the probe client down off the event loop: ``disconnect()`` ends in
    paho's ``loop_stop()``, which joins the network thread. If that thread is
    still mid-handshake with a slow printer, a join on the loop would stall
    every other request (#1445).
    """
    client = bambu_mqtt.BambuMQTTClient(
        ip_address=settings.ip_address,
        serial_number=settings.serial_number,
        access_code=settings.access_code,
    )
    try:
        client.connect()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + PROBE_TIMEOUT_SECONDS
        while not client.state.connected and loop.time() < deadline:
            await asyncio.sleep(PROBE_POLL_INTERVAL_SECONDS)

        return {
            "success": client.state.connected,
            "state": client.state.state if client.state.connected else None,
            "model": client.state.raw_data.get("device_model"),
            # One of the CONNECT_ERROR_* slugs when the printer said why it
            # refused, so the UI can say "wrong access code" (#2698).
            "reason": None if client.state.connected else client.last_connect_error,
        }
    finally:
        await asyncio.to_thread(client.disconnect)


def capabilities(model: str | None) -> PrinterCapabilities:
    # Imported here: printer_manager imports this package.
    from backend.app.services.printer_manager import supports_chamber_temp

    return PrinterCapabilities(
        start_print=True,
        stop_print=True,
        pause_resume=True,
        send_gcode=True,
        set_temperatures=True,
        chamber_light=True,
        print_speed=True,
        clear_errors=True,
        chamber_temperature=supports_chamber_temp(model),
        multi_material=True,
        filament_status=True,
        file_upload=True,
        file_list=True,
        file_download=True,
        file_delete=True,
        file_browse=True,
        file_preview=True,
        camera=True,
        protocol_log=True,
    )


SPEC = DriverSpec(
    vendor=VENDOR,
    display_name="Bambu Lab",
    create=create,
    probe=probe,
    capabilities=capabilities,
)


def register() -> None:
    register_driver(SPEC)
