"""The printer driver layer: registry, the Bambu driver, and how PrinterManager uses them."""

from dataclasses import dataclass, field
from typing import Any
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from backend.app.schemas.printer import PrinterCreate
from backend.app.services.bambu_mqtt import BambuMQTTClient, PrinterState
from backend.app.services.flashforge_local import FlashForgeLocalClient
from backend.app.services.printer_drivers import (
    DEFAULT_VENDOR,
    ConnectionSettings,
    DriverSpec,
    PrinterCallbacks,
    PrinterCapabilities,
    PrinterDriver,
    available_vendors,
    get_driver_spec,
    is_known_vendor,
    register_driver,
    registry,
    vendor_of,
)
from backend.app.services.printer_manager import PrinterManager

FAKE_VENDOR = "testbrand"


@dataclass
class FakeDriver:
    """A minimal non-Bambu driver that meets PrinterDriver."""

    settings: ConnectionSettings
    callbacks: PrinterCallbacks
    state: PrinterState = field(default_factory=PrinterState)
    calls: list[str] = field(default_factory=list)
    _logging: bool = False

    def connect(self) -> None:
        self.calls.append("connect")
        self.state.connected = True

    def disconnect(self, timeout: float = 0) -> None:
        self.calls.append("disconnect")
        self.state.connected = False

    def check_staleness(self) -> bool:
        return self.state.connected

    def request_status_update(self) -> bool:
        return True

    def start_print(self, filename: str, plate_id: int = 1, **options: Any) -> bool:
        self.calls.append(f"start_print:{filename}")
        return True

    def stop_print(self) -> bool:
        self.calls.append("stop_print")
        return True

    def pause_print(self) -> bool:
        return True

    def resume_print(self) -> bool:
        return True

    def set_chamber_light(self, on: bool) -> bool:
        self.calls.append(f"light:{on}")
        return True

    def set_print_speed(self, mode: int) -> bool:
        return True

    def clear_hms_errors(self) -> bool:
        return True

    def mark_power_off(self) -> bool:
        return False

    def begin_upload(self) -> None:
        pass

    def end_upload(self) -> None:
        pass

    def enable_logging(self, enabled: bool = True) -> None:
        self._logging = enabled

    def get_logs(self) -> list:
        return []

    def clear_logs(self) -> None:
        pass

    @property
    def logging_enabled(self) -> bool:
        return self._logging


async def _fake_probe(settings: ConnectionSettings) -> dict[str, Any]:
    return {"success": True, "state": "IDLE", "model": "Fake 1", "reason": None, "ip": settings.ip_address}


@pytest.fixture
def fake_vendor():
    """Register a throwaway driver for one test, then remove it."""
    created: list[FakeDriver] = []

    def create(settings, callbacks):
        driver = FakeDriver(settings, callbacks)
        created.append(driver)
        return driver

    register_driver(
        DriverSpec(
            vendor=FAKE_VENDOR,
            display_name="Test Brand",
            create=create,
            probe=_fake_probe,
            capabilities=lambda model: PrinterCapabilities(start_print=True, stop_print=True),
        )
    )
    try:
        yield created
    finally:
        registry._drivers.pop(FAKE_VENDOR, None)


def _printer(vendor: Any = FAKE_VENDOR, printer_id: int = 7) -> MagicMock:
    printer = MagicMock()
    printer.id = printer_id
    printer.name = "Bench"
    printer.ip_address = "192.168.1.50"
    printer.serial_number = "SN123"
    printer.access_code = "code"
    printer.model = "Fake 1"
    printer.vendor = vendor
    return printer


class TestRegistry:
    def test_bambu_is_registered_without_setup(self):
        assert is_known_vendor("bambu")
        assert get_driver_spec("bambu").display_name == "Bambu Lab"

    def test_bambu_lists_first(self, fake_vendor):
        vendors = [s.vendor for s in available_vendors()]
        assert vendors[0] == DEFAULT_VENDOR
        assert FAKE_VENDOR in vendors

    def test_unknown_vendor_raises(self):
        with pytest.raises(KeyError, match="nosuchbrand"):
            get_driver_spec("nosuchbrand")

    def test_registering_a_vendor_twice_raises(self, fake_vendor):
        with pytest.raises(ValueError, match=FAKE_VENDOR):
            register_driver(get_driver_spec(FAKE_VENDOR))

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("flashforge", "flashforge"),
            ("  FlashForge ", "flashforge"),
            (None, "bambu"),
            ("", "bambu"),
            (MagicMock(), "bambu"),  # test doubles and other non-strings
        ],
    )
    def test_vendor_of(self, value, expected):
        printer = MagicMock()
        printer.vendor = value
        assert vendor_of(printer) == expected

    def test_vendor_of_object_without_vendor(self):
        assert vendor_of(object()) == "bambu"


class TestBambuDriver:
    def test_bambu_client_meets_the_protocol(self):
        client = BambuMQTTClient(ip_address="192.0.2.1", serial_number="SN", access_code="x")
        assert isinstance(client, PrinterDriver)

    def test_create_passes_settings_and_callbacks(self):
        on_state = MagicMock()
        client = get_driver_spec("bambu").create(
            ConnectionSettings(ip_address="192.0.2.1", serial_number="SN1", access_code="abc", model="X1C"),
            PrinterCallbacks(on_state_change=on_state),
        )
        assert isinstance(client, BambuMQTTClient)
        assert client.ip_address == "192.0.2.1"
        assert client.serial_number == "SN1"
        assert client.on_state_change is on_state

    def test_capabilities_follow_the_model(self):
        caps = get_driver_spec("bambu").capabilities
        assert caps("X1C").chamber_temperature is True
        assert caps("A1").chamber_temperature is False
        assert caps("A1").multi_material is True


class TestPrinterManagerWithAnotherVendor:
    @pytest.fixture
    def manager(self):
        return PrinterManager()

    async def test_connect_uses_the_printers_driver(self, manager, fake_vendor):
        assert await manager.connect_printer(_printer()) is True
        (driver,) = fake_vendor
        assert driver.calls == ["connect"]
        assert driver.settings == ConnectionSettings("192.168.1.50", "SN123", "code", "Fake 1")
        assert manager.get_driver(7) is driver
        assert manager.get_vendor(7) == FAKE_VENDOR

    async def test_get_client_hides_non_bambu_printers(self, manager, fake_vendor):
        await manager.connect_printer(_printer())
        assert manager.get_client(7) is None
        # Bambu-only features answer "not connected" instead of misfiring.
        assert manager.send_drying_command(7, ams_id=0, temp=50, duration=4) is False
        assert manager.get_drying_targets(7) is None

    async def test_shared_calls_reach_the_driver(self, manager, fake_vendor):
        await manager.connect_printer(_printer())
        (driver,) = fake_vendor
        assert manager.is_connected(7) is True
        assert manager.get_status(7) is driver.state
        assert manager.start_print(7, "part.gcode") is True
        assert manager.stop_print(7) is True
        assert driver.calls[-2:] == ["start_print:part.gcode", "stop_print"]

    async def test_capabilities_come_from_the_vendor(self, manager, fake_vendor):
        assert manager.get_capabilities(7) is None  # not connected
        await manager.connect_printer(_printer())
        caps = manager.get_capabilities(7)
        assert caps is not None
        assert caps.start_print is True
        assert caps.multi_material is False

    async def test_disconnect_forgets_the_vendor(self, manager, fake_vendor):
        await manager.connect_printer(_printer())
        manager.disconnect_printer(7)
        assert fake_vendor[0].calls[-1] == "disconnect"
        assert manager.get_driver(7) is None
        assert manager.get_vendor(7) == DEFAULT_VENDOR

    async def test_test_connection_uses_the_vendors_probe(self, manager, fake_vendor):
        result = await manager.test_connection("192.168.1.99", "SN9", "code", vendor=FAKE_VENDOR)
        assert result["success"] is True
        assert result["ip"] == "192.168.1.99"

    def test_a_bambu_client_put_in_directly_is_still_returned(self, manager):
        """Older code paths and tests fill _clients without a vendor."""
        client = MagicMock()
        manager._clients[3] = client
        assert manager.get_client(3) is client


class TestPrinterCreateVendor:
    BASE = {"name": "P", "serial_number": "sn1", "ip_address": "192.168.1.2", "access_code": "x"}

    def test_defaults_to_bambu(self):
        assert PrinterCreate(**self.BASE).vendor == "bambu"

    def test_normalizes_case(self):
        assert PrinterCreate(**self.BASE, vendor=" Bambu ").vendor == "bambu"

    def test_rejects_unknown_vendor(self):
        with pytest.raises(ValidationError, match="Unknown printer vendor"):
            PrinterCreate(**self.BASE, vendor="nosuchbrand")

    def test_a_flashforge_model_without_a_brand_is_flashforge(self):
        """Older clients send only the model; the brand follows from it."""
        assert PrinterCreate(**self.BASE, model="FlashForge Creator 5 Pro").vendor == "flashforge"

    def test_an_explicit_brand_is_kept(self):
        assert PrinterCreate(**self.BASE, model="X1C", vendor="flashforge").vendor == "flashforge"


class TestFlashForgeDriver:
    def test_registered_after_bambu(self):
        vendors = [spec.vendor for spec in available_vendors()]
        assert vendors[0] == "bambu"
        assert "flashforge" in vendors
        assert get_driver_spec("flashforge").display_name == "FlashForge"

    def test_client_meets_the_protocol(self):
        assert isinstance(FlashForgeLocalClient("192.168.1.60", "SN1", "code"), PrinterDriver)

    def test_create_wires_the_callbacks_it_supports(self):
        on_state_change = MagicMock()
        driver = get_driver_spec("flashforge").create(
            ConnectionSettings("192.168.1.60", "SN1", "code", "Creator 5 Pro"),
            PrinterCallbacks(on_state_change=on_state_change, on_ams_change=MagicMock()),
        )
        assert isinstance(driver, FlashForgeLocalClient)
        assert driver.on_state_change is on_state_change
        assert driver.serial_number == "SN1"

    def test_capabilities_leave_out_bambu_features(self):
        caps = get_driver_spec("flashforge").capabilities("Creator 5 Pro")
        assert caps.pause_resume and caps.chamber_light and caps.file_upload
        assert not caps.multi_material
        assert not caps.send_gcode

    async def test_probe_reports_a_reason_key(self, monkeypatch):
        async def fake_probe(ip, serial, code):
            return {"success": False, "state": None, "model": None}

        from backend.app.services import flashforge_local

        monkeypatch.setattr(flashforge_local, "probe_flashforge_connection", fake_probe)
        result = await get_driver_spec("flashforge").probe(ConnectionSettings("192.168.1.60", "SN1", "code"))
        assert result == {"success": False, "state": None, "model": None, "reason": None}

    def test_power_off_is_undone_by_the_next_poll(self):
        client = FlashForgeLocalClient("192.168.1.60", "SN1", "code")
        assert client.mark_power_off() is False  # never connected
        client.state.connected = True
        client.state.state = "RUNNING"
        assert client.mark_power_off() is True
        assert client.state.connected is False

    def test_manager_hands_out_the_flashforge_client(self):
        manager = PrinterManager()
        client = FlashForgeLocalClient("192.168.1.60", "SN1", "code")
        manager._clients[5] = client
        manager._vendors[5] = "flashforge"
        assert manager.get_flashforge_client(5) is client
        assert manager.get_driver(5) is client
        assert manager.get_client(5) is None
