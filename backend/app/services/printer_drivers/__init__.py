"""Printer drivers: one per brand, all behind the same ``PrinterDriver`` contract.

See ``base`` for the contract and ``registry`` for how a printer's driver is chosen.
"""

from backend.app.services.printer_drivers.base import (
    ConnectionSettings,
    PrinterCallbacks,
    PrinterCapabilities,
    PrinterDriver,
)
from backend.app.services.printer_drivers.registry import (
    DEFAULT_VENDOR,
    DriverSpec,
    available_vendors,
    get_driver_spec,
    is_known_vendor,
    register_driver,
    vendor_of,
)

__all__ = [
    "DEFAULT_VENDOR",
    "ConnectionSettings",
    "DriverSpec",
    "PrinterCallbacks",
    "PrinterCapabilities",
    "PrinterDriver",
    "available_vendors",
    "get_driver_spec",
    "is_known_vendor",
    "register_driver",
    "vendor_of",
]
