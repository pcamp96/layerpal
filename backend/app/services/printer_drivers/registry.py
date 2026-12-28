"""Which driver handles which printer brand.

Each driver module registers a ``DriverSpec`` under a short vendor key
(``"bambu"``, ``"flashforge"``, ``"klipper"``...). The key is stored on the
printer row (``printers.vendor``), so choosing a driver never depends on
guessing from a model name.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from backend.app.services.printer_drivers.base import (
    CameraSource,
    ConnectionSettings,
    PrinterCallbacks,
    PrinterCapabilities,
    PrinterDriver,
    PrinterFiles,
)

DEFAULT_VENDOR = "bambu"


@dataclass(frozen=True)
class DriverSpec:
    """How to create, probe and describe printers of one brand."""

    vendor: str
    display_name: str
    # Builds an unconnected driver for one printer.
    create: Callable[[ConnectionSettings, PrinterCallbacks], PrinterDriver]
    # Tries a connection without saving anything. Resolves to a dict with
    # ``success`` (bool), ``state`` (str | None), ``model`` (str | None) and
    # ``reason`` (str | None, a short slug saying why it failed).
    probe: Callable[[ConnectionSettings], Awaitable[dict[str, Any]]]
    # What a printer of this brand can do, given its model when known.
    capabilities: Callable[[str | None], PrinterCapabilities]
    # The models the add-printer form offers for this brand, as stored in
    # ``printers.model``. Empty lets people type the model instead.
    models: tuple[str, ...] = ()
    # ``models`` is a list of suggestions; other models may be typed in.
    other_models: bool = False
    # The printer's file storage, for a brand without Bambu's FTPS server.
    # None: files go over FTPS (Bambu).
    files: Callable[[ConnectionSettings], PrinterFiles] | None = None
    # Where the printer's camera serves JPEG frames over HTTP. Blocking (it
    # may ask the printer); None: Bambu's own camera protocols.
    camera: Callable[[ConnectionSettings], CameraSource | None] | None = None
    # Every camera of a printer that can have several, the main one first.
    # Blocking. None: the printer has at most the one ``camera`` gives.
    cameras: Callable[[ConnectionSettings], list[CameraSource]] | None = None
    # Recognises this brand's printers by model, for rows and clients from
    # before vendors existed. None: only the stored vendor key counts.
    matches_model: Callable[[str | None], bool] | None = None
    # What the add-printer form must ask for. A brand that reads an id from
    # the printer itself returns it as ``serial_number`` from ``probe``, and
    # the printer is stored under that when the form leaves it blank.
    serial_number_required: bool = True
    access_code_required: bool = True
    access_code_max_length: int = 20
    # The address may carry a port ("host:7125").
    address_has_port: bool = False
    # This brand's printers print a plain ``.gcode`` file, so ``files`` stores
    # one as it is. False: G-code reaches them only inside a sliced 3MF.
    plain_gcode: bool = False
    # The slicer sidecar that slices for this brand's printers
    # ("orcaslicer" or "bambu_studio"), whatever the ``preferred_slicer``
    # setting says. None: the setting decides.
    slicer: str | None = None


_drivers: dict[str, DriverSpec] = {}

# Printer id -> (address, vendor) of every saved printer, connected or not:
# noted at startup, on connect and when a printer is added or changed,
# forgotten once its delete is committed. Code that only has an address and a
# model (the file transfer and camera helpers, which take Bambu's FTPS
# parameters) finds the printer's driver through this. Keyed by printer, so a
# changed address replaces the old one, and deleting one of two printers at
# the same address leaves the other's.
_printer_addresses: dict[int, tuple[str, str]] = {}


def register_driver(spec: DriverSpec) -> None:
    """Add a driver. Registering the same vendor twice is a bug, so it raises."""
    if spec.vendor in _drivers:
        raise ValueError(f"A printer driver is already registered for vendor {spec.vendor!r}")
    _drivers[spec.vendor] = spec


def get_driver_spec(vendor: str) -> DriverSpec:
    """The driver for a vendor key. Raises ``KeyError`` for an unknown vendor."""
    _ensure_builtin_drivers()
    try:
        return _drivers[vendor]
    except KeyError:
        raise KeyError(f"No printer driver registered for vendor {vendor!r}") from None


def available_vendors() -> list[DriverSpec]:
    """Every registered driver, Bambu first, then by display name."""
    _ensure_builtin_drivers()
    return sorted(_drivers.values(), key=lambda s: (s.vendor != DEFAULT_VENDOR, s.display_name.lower()))


def is_known_vendor(vendor: str) -> bool:
    _ensure_builtin_drivers()
    return vendor in _drivers


def vendor_of(printer: Any) -> str:
    """The vendor key of a printer row, or Bambu for rows from before vendors existed.

    Tolerates objects without a usable ``vendor`` (older rows, test doubles).
    """
    vendor = getattr(printer, "vendor", None)
    if isinstance(vendor, str) and vendor.strip():
        return vendor.strip().lower()
    return DEFAULT_VENDOR


def takes_plain_gcode(printer: Any) -> bool:
    """Whether a printer prints a plain ``.gcode`` file (``DriverSpec.plain_gcode``)."""
    try:
        return get_driver_spec(vendor_of(printer)).plain_gcode
    except KeyError:
        return False


def vendor_for_model(model: str | None) -> str | None:
    """The brand that claims a model, for printers saved without a vendor."""
    _ensure_builtin_drivers()
    for spec in _drivers.values():
        if spec.matches_model is not None and spec.matches_model(model):
            return spec.vendor
    return None


def slicer_for_printer_profile(profile_json: str | None) -> str | None:
    """The slicer a brand's driver names for the printer profile being sliced for.

    The profile's ``printer_model`` says which printer it is ("Elegoo
    OrangeStorm Giga"). None when no driver claims that model, or the driver
    leaves the choice to the ``preferred_slicer`` setting.
    """
    try:
        profile = json.loads(profile_json or "")
    except ValueError:
        return None
    if not isinstance(profile, dict):
        return None
    model = profile.get("printer_model")
    if not isinstance(model, str) or not model.strip():
        return None
    vendor = vendor_for_model(model)
    if vendor is None:
        return None
    return get_driver_spec(vendor).slicer


def note_printer_address(printer_id: int, ip_address: str, vendor: str) -> None:
    """Printer ``printer_id``, of ``vendor``, is at ``ip_address`` (and no longer where it was)."""
    _printer_addresses[printer_id] = (ip_address, vendor)


def forget_printer_address(printer_id: int) -> None:
    """Printer ``printer_id`` was deleted."""
    _printer_addresses.pop(printer_id, None)


def _vendor_at(ip_address: str, model: str | None) -> str | None:
    """The brand of the saved printer at an address, or None when there is none."""
    vendors = {vendor for address, vendor in list(_printer_addresses.values()) if address == ip_address}
    if len(vendors) <= 1:
        return next(iter(vendors), None)
    # Printers of different brands saved at one address: the one the model is.
    claimed = vendor_for_model(model)
    if claimed in vendors:
        return claimed
    return min(vendors, key=lambda vendor: (vendor == DEFAULT_VENDOR, vendor))


def driver_spec_at(ip_address: str, model: str | None = None) -> DriverSpec:
    """The driver of the printer at an address, for callers without the printer row.

    A connected printer's own vendor wins; otherwise a brand that claims the
    model; otherwise Bambu.
    """
    vendor = _vendor_at(ip_address, model)
    if not vendor or vendor == DEFAULT_VENDOR:
        # A FlashForge row from before vendors existed is stored as Bambu.
        vendor = vendor_for_model(model) or vendor or DEFAULT_VENDOR
    try:
        return get_driver_spec(vendor)
    except KeyError:
        return get_driver_spec(DEFAULT_VENDOR)


def printer_files_at(
    ip_address: str,
    access_code: str,
    model: str | None = None,
    serial_number: str | None = None,
) -> PrinterFiles | None:
    """The file storage of the printer at an address, or None for Bambu's FTPS."""
    spec = driver_spec_at(ip_address, model)
    if spec.files is None:
        return None
    return spec.files(
        ConnectionSettings(
            ip_address=ip_address,
            serial_number=serial_number or "",
            access_code=access_code or "",
            model=model,
        )
    )


def camera_source_at(ip_address: str, access_code: str, model: str | None = None) -> CameraSource | None:
    """The HTTP camera of the printer at an address, or None for Bambu's camera protocols.

    Blocking: a driver may ask the printer where its camera is.
    """
    spec = driver_spec_at(ip_address, model)
    if spec.camera is None:
        return None
    return spec.camera(
        ConnectionSettings(ip_address=ip_address, serial_number="", access_code=access_code or "", model=model)
    )


def _ensure_builtin_drivers() -> None:
    """Register the drivers that ship with LayerPal, once.

    Imported lazily so this module stays importable from the driver modules
    themselves without a cycle.
    """
    if DEFAULT_VENDOR in _drivers:
        return
    from backend.app.services.printer_drivers import bambu, flashforge, klipper

    bambu.register()
    flashforge.register()
    klipper.register()
