"""Which driver handles which printer brand.

Each driver module registers a ``DriverSpec`` under a short vendor key
(``"bambu"``, ``"flashforge"``, ``"elegoo"``...). The key is stored on the
printer row (``printers.vendor``), so choosing a driver never depends on
guessing from a model name.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from backend.app.services.printer_drivers.base import (
    ConnectionSettings,
    PrinterCallbacks,
    PrinterCapabilities,
    PrinterDriver,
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


_drivers: dict[str, DriverSpec] = {}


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


def _ensure_builtin_drivers() -> None:
    """Register the drivers that ship with LayerPal, once.

    Imported lazily so this module stays importable from the driver modules
    themselves without a cycle.
    """
    if DEFAULT_VENDOR in _drivers:
        return
    from backend.app.services.printer_drivers import bambu, flashforge

    bambu.register()
    flashforge.register()
