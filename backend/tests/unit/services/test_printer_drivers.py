"""The printer driver layer: registry, the Bambu driver, and how PrinterManager uses them."""

from dataclasses import dataclass, field
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import ValidationError

from backend.app.schemas.printer import PrinterCreate
from backend.app.services.bambu_mqtt import BambuMQTTClient, PrinterState
from backend.app.services.flashforge_local import FlashForgeFiles, FlashForgeLocalClient
from backend.app.services.klipper_hardware import discover
from backend.app.services.klipper_local import KlipperLocalClient
from backend.app.services.printer_drivers import (
    DEFAULT_VENDOR,
    CameraSource,
    ConnectionSettings,
    DriverSpec,
    PrinterCallbacks,
    PrinterCapabilities,
    PrinterDriver,
    PrinterFiles,
    available_vendors,
    camera_source_at,
    driver_spec_at,
    forget_printer_address,
    get_driver_spec,
    is_known_vendor,
    note_printer_address,
    printer_files_at,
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


class TestKlipperDriver:
    def test_registered_with_what_the_add_printer_form_needs(self):
        spec = get_driver_spec("klipper")
        assert spec.display_name == "Klipper (Moonraker)"
        assert spec.models == ("Elegoo OrangeStorm Giga",)
        assert spec.other_models is True
        assert spec.serial_number_required is False
        assert spec.access_code_required is False
        assert spec.address_has_port is True
        assert [s.vendor for s in available_vendors()][:3] == ["bambu", "flashforge", "klipper"]

    def test_client_meets_the_protocol(self):
        assert isinstance(KlipperLocalClient("192.0.2.72", "KLIPPER-1"), PrinterDriver)

    def test_create_wires_the_callbacks_it_supports(self):
        callbacks = PrinterCallbacks(
            on_state_change=MagicMock(),
            on_print_start=MagicMock(),
            on_print_complete=MagicMock(),
            on_layer_change=MagicMock(),
            on_bed_temp_update=MagicMock(),
        )
        driver = get_driver_spec("klipper").create(
            ConnectionSettings("192.0.2.72:7125", "KLIPPER-1", "", "Elegoo OrangeStorm Giga"), callbacks
        )
        assert isinstance(driver, KlipperLocalClient)
        assert driver.on_print_start is callbacks.on_print_start
        assert driver.on_print_complete is callbacks.on_print_complete
        assert driver.moonraker.port == 7125

    def test_the_giga_can_do_what_its_firmware_can(self):
        caps = get_driver_spec("klipper").capabilities("Elegoo OrangeStorm Giga")
        assert caps.start_print and caps.stop_print and caps.pause_resume
        assert caps.set_temperatures and caps.chamber_light and caps.print_speed and caps.camera
        assert caps.file_upload and caps.file_list and caps.file_download and caps.file_delete
        # Homing and jogging, a firmware restart for errors, calibrations and macros.
        assert caps.motion and caps.send_gcode and caps.clear_errors and caps.machine_actions
        # No chamber heater, no filament changer, nothing Bambu-only.
        assert not caps.chamber_temperature
        assert not caps.multi_material
        # Fans and object skipping depend on what the printer reports once connected.
        assert not caps.fan_control
        assert not caps.skip_objects

    def test_the_light_of_another_model_depends_on_the_printer(self):
        from backend.app.services.printer_drivers.klipper import capabilities

        assert capabilities("Some Voron").chamber_light is False
        assert capabilities("Some Voron", has_light=True).chamber_light is True

    def test_a_connected_client_reports_its_own_capabilities(self):
        manager = PrinterManager()
        client = KlipperLocalClient("192.0.2.72", "KLIPPER-1", model="Some Voron")
        client._objects_known = True
        client._hardware = discover(["output_pin LED", "fan", "exclude_object", "heater_generic chamber"])
        manager._clients[6] = client
        manager._vendors[6] = "klipper"
        manager._models[6] = "Some Voron"
        caps = manager.get_capabilities(6)
        assert caps.chamber_light is True
        assert caps.fan_control is True
        assert caps.skip_objects is True
        assert caps.chamber_temperature is True

    def test_files_and_camera(self, monkeypatch):
        from backend.app.services import klipper_local

        spec = get_driver_spec("klipper")
        settings = ConnectionSettings("192.0.2.72", "", "key", "Elegoo OrangeStorm Giga")
        store = spec.files(settings)
        assert isinstance(store, PrinterFiles)
        assert store.moonraker.api_key == "key"

        source = CameraSource(stream_url="http://192.0.2.72:80/webcam/?action=stream")
        monkeypatch.setattr(klipper_local, "klipper_camera_source", lambda address, key: source)
        assert spec.camera(settings) is source

        second = CameraSource(snapshot_url="http://192.0.2.72:80/webcam2/?action=snapshot", id="bed")
        seen = {}

        def sources(address, key):
            seen.update(address=address, key=key)
            return [source, second]

        monkeypatch.setattr(klipper_local, "klipper_camera_sources", sources)
        assert spec.cameras(settings) == [source, second]
        assert seen == {"address": "192.0.2.72", "key": "key"}

    async def test_probe_passes_the_address_and_key(self, monkeypatch):
        from backend.app.services import klipper_local

        seen = {}

        async def fake_probe(address, key):
            seen.update(address=address, key=key)
            return {"success": True, "state": "IDLE", "model": None, "reason": None, "serial_number": "KLIPPER-1"}

        monkeypatch.setattr(klipper_local, "probe_klipper_connection", fake_probe)
        result = await get_driver_spec("klipper").probe(ConnectionSettings("192.0.2.72:7125", "", "key"))
        assert result["serial_number"] == "KLIPPER-1"
        assert seen == {"address": "192.0.2.72:7125", "key": "key"}


class TestFlashForgeOnTheContract:
    def test_files_go_through_the_flashforge_api(self):
        store = get_driver_spec("flashforge").files(ConnectionSettings("192.168.1.60", "SN1", "code"))
        assert isinstance(store, PrinterFiles)
        assert isinstance(store, FlashForgeFiles)

    def test_camera_is_the_mjpeg_port(self):
        source = get_driver_spec("flashforge").camera(ConnectionSettings("192.168.1.60", "SN1", "code"))
        assert source == CameraSource(stream_url="http://192.168.1.60:8080/?action=stream")

    def test_bambu_has_neither(self):
        spec = get_driver_spec("bambu")
        assert spec.files is None
        assert spec.camera is None
        assert spec.cameras is None

    def test_existing_capabilities_are_unchanged(self):
        """The new flags carry what each brand could already do."""
        bambu = get_driver_spec("bambu").capabilities("X1C")
        assert bambu.print_speed and bambu.clear_errors and bambu.file_list and bambu.file_preview
        flashforge = get_driver_spec("flashforge").capabilities("Creator 5 Pro")
        assert flashforge.print_speed and flashforge.clear_errors and flashforge.file_list
        assert not flashforge.file_download and not flashforge.file_delete and not flashforge.file_preview


class TestDriverAtAnAddress:
    @pytest.fixture(autouse=True)
    def _clean(self):
        yield
        for printer_id in (11, 12, 13):
            forget_printer_address(printer_id)

    def test_a_connected_printer_decides(self):
        note_printer_address(11, "192.0.2.72", "klipper")
        assert driver_spec_at("192.0.2.72", "Some Voron").vendor == "klipper"
        forget_printer_address(11)
        assert driver_spec_at("192.0.2.72", "Some Voron").vendor == "bambu"

    def test_a_changed_address_replaces_the_old_one(self):
        note_printer_address(11, "192.0.2.72", "klipper")
        note_printer_address(11, "192.0.2.73", "klipper")
        assert driver_spec_at("192.0.2.73", "Some Voron").vendor == "klipper"
        assert driver_spec_at("192.0.2.72", "Some Voron").vendor == "bambu"

    def test_deleting_one_of_two_printers_at_an_address_keeps_the_other(self):
        note_printer_address(11, "192.0.2.72", "klipper")
        note_printer_address(12, "192.0.2.72", "klipper")
        forget_printer_address(11)
        assert driver_spec_at("192.0.2.72", "Some Voron").vendor == "klipper"

    def test_two_brands_at_one_address_go_by_the_model(self):
        note_printer_address(11, "192.0.2.72", "klipper")
        note_printer_address(12, "192.0.2.72", "flashforge")
        assert driver_spec_at("192.0.2.72", "FlashForge Creator 5 Pro").vendor == "flashforge"
        assert driver_spec_at("192.0.2.72", "Elegoo OrangeStorm Giga").vendor == "klipper"

    def test_a_model_a_brand_claims(self):
        assert driver_spec_at("192.0.2.73", "Elegoo OrangeStorm Giga").vendor == "klipper"
        assert driver_spec_at("192.168.1.60", "FlashForge Creator 5 Pro").vendor == "flashforge"
        assert driver_spec_at("192.0.2.73", "X1C").vendor == "bambu"

    def test_a_flashforge_row_stored_as_bambu(self):
        note_printer_address(13, "192.168.1.60", "bambu")
        assert driver_spec_at("192.168.1.60", "Creator5Pro").vendor == "flashforge"

    def test_files_and_camera_at_an_address(self):
        note_printer_address(11, "192.0.2.72", "klipper")
        assert isinstance(printer_files_at("192.0.2.72", ""), PrinterFiles)
        assert printer_files_at("192.0.2.73", "code", "X1C") is None
        assert camera_source_at("192.0.2.73", "code", "X1C") is None

    async def test_the_manager_notes_an_address_and_keeps_it_offline(self, monkeypatch):
        """A printer in Maintenance Mode is disconnected, but its files still go to its driver."""
        manager = PrinterManager()
        printer = _printer(vendor="klipper", printer_id=11)
        printer.ip_address = "192.0.2.72"
        printer.model = "Some Voron"
        monkeypatch.setattr(KlipperLocalClient, "connect", lambda self: None)
        monkeypatch.setattr("backend.app.services.printer_manager.asyncio.sleep", AsyncMock())
        await manager.connect_printer(printer)
        assert driver_spec_at("192.0.2.72").vendor == "klipper"
        manager.disconnect_printer(11)
        assert driver_spec_at("192.0.2.72").vendor == "klipper"

    async def test_startup_notes_every_printer(self, monkeypatch):
        from backend.app.services import printer_manager as pm_module

        rows = MagicMock()
        rows.all.return_value = [(11, "192.0.2.72", "klipper"), (12, "192.0.2.73", None)]
        active = MagicMock()
        active.scalars.return_value.all.return_value = []
        db = MagicMock()
        db.execute = AsyncMock(side_effect=[rows, active])
        await pm_module.init_printer_connections(db)
        assert driver_spec_at("192.0.2.72").vendor == "klipper"
        assert driver_spec_at("192.0.2.73").vendor == "bambu"


class TestPrinterCreateDriverRequirements:
    def test_a_klipper_printer_needs_only_its_address(self):
        printer = PrinterCreate(name="Giga", ip_address="192.0.2.72", vendor="klipper")
        assert printer.serial_number == ""
        assert printer.access_code == ""

    def test_a_klipper_address_may_have_a_port(self):
        assert (
            PrinterCreate(name="Giga", ip_address="192.0.2.72:7125", vendor="klipper").ip_address == "192.0.2.72:7125"
        )

    def test_a_klipper_api_key(self):
        key = "0123456789abcdef0123456789abcdef"
        assert PrinterCreate(name="Giga", ip_address="192.0.2.72", vendor="klipper", access_code=key).access_code == key
        with pytest.raises(ValidationError, match="at most 64"):
            PrinterCreate(name="Giga", ip_address="192.0.2.72", vendor="klipper", access_code="k" * 65)

    def test_the_giga_without_a_brand_is_klipper(self):
        printer = PrinterCreate(name="Giga", ip_address="192.0.2.72", model="Elegoo OrangeStorm Giga")
        assert printer.vendor == "klipper"

    def test_a_bambu_printer_still_needs_a_serial_and_code(self):
        with pytest.raises(ValidationError, match="serial_number is required"):
            PrinterCreate(name="P", ip_address="192.168.1.2", access_code="12345678")
        with pytest.raises(ValidationError, match="access_code is required"):
            PrinterCreate(name="P", ip_address="192.168.1.2", serial_number="01P00A000000000")

    def test_a_bambu_code_is_still_at_most_20(self):
        with pytest.raises(ValidationError, match="at most 20"):
            PrinterCreate(name="P", ip_address="192.168.1.2", serial_number="01P00A000000000", access_code="c" * 21)

    def test_a_bambu_address_takes_no_port(self):
        with pytest.raises(ValidationError, match="port"):
            PrinterCreate(name="P", ip_address="192.168.1.2:8883", serial_number="01P00A000000000", access_code="x")


class TestCallDriver:
    """Async code calls a driver that waits on its printer in a worker thread."""

    async def test_a_blocking_driver_runs_in_a_worker_thread(self):
        import threading

        from backend.app.services.printer_drivers import call_driver

        class Slow:
            blocking_io = True

            def pause_print(self) -> threading.Thread:
                return threading.current_thread()

        driver = Slow()
        assert await call_driver(driver, driver.pause_print) is not threading.current_thread()

    async def test_any_other_driver_is_called_directly(self):
        import threading

        from backend.app.services.printer_drivers import call_driver

        driver = MagicMock()
        driver.pause_print.side_effect = lambda: threading.current_thread()
        assert await call_driver(driver, driver.pause_print) is threading.current_thread()
        assert await call_driver(None, lambda value: value, 5) == 5

    def test_the_http_drivers_say_they_block(self):
        from backend.app.services.flashforge_local import FlashForgeLocalClient
        from backend.app.services.printer_drivers import blocks

        assert blocks(KlipperLocalClient("192.0.2.72", "x")) is True
        assert FlashForgeLocalClient.blocking_io is True
        assert blocks(MagicMock()) is False
