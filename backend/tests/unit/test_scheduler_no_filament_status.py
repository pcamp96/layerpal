"""The queue on a printer that reports no loaded filament.

Such a printer prints whatever is loaded: filament checks have nothing to
compare a job against there, and it gets no tray mapping. The gate is the
driver's ``filament_status`` capability, so Bambu and FlashForge printers,
with or without a filament changer, are checked as before.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.services.bambu_mqtt import PrinterState
from backend.app.services.print_scheduler import PrintScheduler
from backend.app.services.printer_drivers import get_driver_spec
from backend.tests.driver_standin import STANDIN, STANDIN_MODEL, registered_standin

WHITE_PLA = {"type": "PLA", "color": "#FFFFFF", "color_name": "White", "force_color_match": True}


def _manager(vendor: str, model: str, raw: dict | None = None) -> MagicMock:
    state = PrinterState(connected=True, state="IDLE")
    state.raw_data = raw if raw is not None else {"ams": []}
    pm = MagicMock()
    pm.get_status.return_value = state
    pm.is_connected.return_value = True
    pm.get_capabilities.return_value = get_driver_spec(vendor).capabilities(model)
    return pm


@pytest.fixture(autouse=True)
def standin_brand():
    """A brand whose driver doesn't report the filament it has loaded."""
    with registered_standin():
        yield


@pytest.fixture
def scheduler():
    return PrintScheduler()


class TestWhoGetsNoFilamentChecks:
    @pytest.mark.parametrize(
        ("vendor", "model", "raw", "expected"),
        [
            (STANDIN, STANDIN_MODEL, {"ams": [], "vendor": STANDIN}, True),
            # A driver that reports trays after all is checked against them.
            (STANDIN, STANDIN_MODEL, {"ams": [{"id": 0, "tray": [{"id": 0, "tray_type": "PLA"}]}]}, False),
            ("bambu", "X1C", {"ams": []}, False),
            ("bambu", "A1 Mini", {}, False),
            # A FlashForge printer without its IFS is checked as before.
            ("flashforge", "Creator 5 Pro", {"ams": []}, False),
        ],
    )
    def test_by_capability(self, vendor, model, raw, expected):
        with patch("backend.app.services.print_scheduler.printer_manager", _manager(vendor, model, raw)):
            assert PrintScheduler._without_filament_changer(1) is expected

    def test_an_unknown_printer_is_checked(self):
        pm = MagicMock()
        pm.get_capabilities.return_value = None
        with patch("backend.app.services.print_scheduler.printer_manager", pm):
            assert PrintScheduler._without_filament_changer(1) is False


class TestFilamentChecksOnAPrinterThatReportsNoFilament:
    def test_no_filament_type_is_missing(self, scheduler):
        with patch("backend.app.services.print_scheduler.printer_manager", _manager(STANDIN, STANDIN_MODEL)):
            assert scheduler._get_missing_filament_types(1, ["PLA", "PETG"]) == []
            assert scheduler._missing_force_color_pairs(1, [WHITE_PLA]) == []

    def test_a_bambu_printer_without_trays_still_misses_them(self, scheduler):
        with patch("backend.app.services.print_scheduler.printer_manager", _manager("bambu", "X1C")):
            assert scheduler._get_missing_filament_types(1, ["PLA"]) == ["PLA"]

    async def test_nothing_is_unmatched_or_short(self, scheduler):
        item = SimpleNamespace(id=1, skip_filament_check=False, printer_id=1)
        with patch("backend.app.services.print_scheduler.printer_manager", _manager(STANDIN, STANDIN_MODEL)):
            assert await scheduler._unmatched_requirements(None, item, 1, [-1]) == []
            assert await scheduler._filament_short_on(None, item, 1, require_known=True) is False
            assert await scheduler._short_filaments_on(None, item, 1) == []
            assert await scheduler._filament_deficit_verdict(None, item) == []

    async def test_no_tray_mapping_is_sent(self, scheduler):
        item = SimpleNamespace(id=1, ams_mapping="[0, 1]", skip_filament_check=False)
        with patch("backend.app.services.print_scheduler.printer_manager", _manager(STANDIN, STANDIN_MODEL)):
            assert await scheduler._settle_ams_mapping(None, 1, item) is None
        assert item.ams_mapping is None


class TestAnyModelJobs:
    async def _pick(self, scheduler, pm):
        printer = SimpleNamespace(id=9, name="Bench", model=STANDIN_MODEL, location=None)
        with (
            patch("backend.app.services.print_scheduler.printer_manager", pm),
            patch.object(PrintScheduler, "_printers_for_model", AsyncMock(return_value=[printer])),
            patch.object(PrintScheduler, "_is_printer_idle", return_value=True),
        ):
            return await scheduler._find_idle_printer_for_model(
                None,
                STANDIN_MODEL,
                exclude_ids=set(),
                required_filament_types=["PLA"],
                filament_overrides=[WHITE_PLA],
            )

    async def test_such_a_printer_takes_a_job_with_filament_requirements(self, scheduler):
        assert await self._pick(scheduler, _manager(STANDIN, STANDIN_MODEL)) == (9, None)

    async def test_a_bambu_printer_without_the_filament_waits(self, scheduler):
        printer_id, reason = await self._pick(scheduler, _manager("bambu", "X1C"))
        assert printer_id is None
        assert "Waiting on PLA (White)" in reason
