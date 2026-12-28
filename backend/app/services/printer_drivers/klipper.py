"""The Klipper driver: Moonraker's API, for the Elegoo OrangeStorm Giga and other Klipper printers.

The connection, files and camera are in ``klipper_local``. Moonraker doesn't
report a serial number or a model: the add-printer form only needs the
address, the stored id is read from the printer (see
``klipper_local.printer_id_from_system_info``), and the model is picked from
the list or typed in. ``access_code`` is an optional Moonraker API key.
"""

from __future__ import annotations

from typing import Any

from backend.app.services import klipper_hardware, klipper_local
from backend.app.services.klipper_hardware import KlipperHardware
from backend.app.services.klipper_models import ORANGESTORM_GIGA, PROFILES, profile_for
from backend.app.services.printer_drivers.base import (
    CameraSource,
    ConnectionSettings,
    PrinterCallbacks,
    PrinterCapabilities,
    PrinterDriver,
    PrinterFiles,
)
from backend.app.services.printer_drivers.registry import DriverSpec, register_driver

VENDOR = "klipper"
GIGA = ORANGESTORM_GIGA.name


def create(settings: ConnectionSettings, callbacks: PrinterCallbacks) -> PrinterDriver:
    return klipper_local.KlipperLocalClient(
        ip_address=settings.ip_address,
        serial_number=settings.serial_number,
        access_code=settings.access_code,
        model=settings.model,
        on_state_change=callbacks.on_state_change,
        on_print_start=callbacks.on_print_start,
        on_print_complete=callbacks.on_print_complete,
        on_layer_change=callbacks.on_layer_change,
        on_print_progress=callbacks.on_print_progress,
        on_bed_temp_update=callbacks.on_bed_temp_update,
    )


async def probe(settings: ConnectionSettings) -> dict[str, Any]:
    return await klipper_local.probe_klipper_connection(settings.ip_address, settings.access_code)


def capabilities(
    model: str | None,
    *,
    hardware: KlipperHardware | None = None,
    has_light: bool | None = None,
) -> PrinterCapabilities:
    """What a Klipper printer can do from LayerPal.

    Once connected, from what the printer has (``hardware``, see
    ``klipper_hardware``): its lights, the fans that can be set, a chamber
    heater, object exclusion. Before that, from the model's profile: a light
    when the profile names one (the Giga's ``caselight``), or ``has_light``.
    """
    profile = profile_for(model)
    if hardware is not None and hardware.objects:
        light = bool(hardware.lights)
        fans = any(fan.settable for fan in hardware.fans)
        skip = hardware.can_exclude_objects
        chamber = any(h.kind == klipper_hardware.CHAMBER and h.settable for h in hardware.heaters)
    else:
        light = has_light if has_light is not None else bool(profile and profile.light_pins)
        fans = skip = chamber = False
    return PrinterCapabilities(
        start_print=True,
        stop_print=True,
        pause_resume=True,
        send_gcode=True,
        set_temperatures=True,
        chamber_light=light,
        print_speed=True,
        # FIRMWARE_RESTART brings a shut-down Klipper back.
        clear_errors=True,
        motion=True,
        fan_control=fans,
        skip_objects=skip,
        machine_actions=True,
        chamber_temperature=chamber,
        file_upload=True,
        file_list=True,
        file_download=True,
        file_delete=True,
        file_browse=True,
        camera=True,
    )


def files(settings: ConnectionSettings) -> PrinterFiles:
    return klipper_local.KlipperFiles(settings.ip_address, settings.access_code)


def camera(settings: ConnectionSettings) -> CameraSource | None:
    return klipper_local.klipper_camera_source(settings.ip_address, settings.access_code)


def cameras(settings: ConnectionSettings) -> list[CameraSource]:
    return klipper_local.klipper_camera_sources(settings.ip_address, settings.access_code)


def matches_model(model: str | None) -> bool:
    return profile_for(model) is not None


SPEC = DriverSpec(
    vendor=VENDOR,
    display_name="Klipper (Moonraker)",
    create=create,
    probe=probe,
    capabilities=capabilities,
    models=tuple(profile.name for profile in PROFILES),
    other_models=True,
    files=files,
    camera=camera,
    cameras=cameras,
    matches_model=matches_model,
    serial_number_required=False,
    access_code_required=False,
    # Moonraker API keys are 32 hex characters.
    access_code_max_length=64,
    address_has_port=True,
    plain_gcode=True,
    # Bambu Studio has no profiles for Klipper printers; OrcaSlicer does.
    slicer="orcaslicer",
)


def register() -> None:
    register_driver(SPEC)
