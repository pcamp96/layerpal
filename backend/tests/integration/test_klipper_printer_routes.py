"""A Klipper (Moonraker) printer through the printers API: what its card offers and what the routes do."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import AsyncClient

GIGA = "Elegoo OrangeStorm Giga"


@pytest.fixture
def giga(printer_factory):
    async def make(**kwargs):
        defaults = {
            "name": "Giga",
            "vendor": "klipper",
            "model": GIGA,
            "serial_number": "KLIPPER-02005E00534A",
            "access_code": "",
            "ip_address": "192.0.2.72",
        }
        return await printer_factory(**{**defaults, **kwargs})

    return make


@pytest.mark.asyncio
@pytest.mark.integration
async def test_the_card_offers_what_the_giga_can_do(async_client: AsyncClient, giga):
    from backend.app.services.bambu_mqtt import PrinterState
    from backend.app.services.printer_drivers import get_driver_spec

    printer = await giga()
    state = PrinterState(connected=True, state="RUNNING")
    state.subtask_name = "Bracket"
    mock_pm = MagicMock()
    mock_pm.get_status.return_value = state
    mock_pm.is_awaiting_plate_clear.return_value = False
    mock_pm.get_capabilities.return_value = get_driver_spec("klipper").capabilities(GIGA)

    with patch("backend.app.api.routes.printers.printer_manager", mock_pm):
        response = await async_client.get(f"/api/v1/printers/{printer.id}/status")

    assert response.status_code == 200
    caps = response.json()["capabilities"]
    for supported in (
        "can_pause",
        "can_resume",
        "can_stop",
        "can_clear_errors",
        "can_set_temperature",
        "can_chamber_light",
        "can_print_speed",
        "can_bed_jog",
        "can_home_axes",
        "can_machine_actions",
        "can_upload_files",
        "can_list_files",
        "can_download_files",
        "can_delete_files",
        "can_browse_files",
        "can_stream_camera",
    ):
        assert caps[supported] is True, supported
    # Fans and object skipping wait for what the printer reports (see below).
    for unsupported in (
        "can_airduct_mode",
        "can_skip_objects",
        "can_fan_control",
        "can_dry_filament",
        "can_calibrate",
        "can_preview_files",
    ):
        assert caps[unsupported] is False, unsupported
        assert caps["unsupported_reasons"][unsupported] == "Klipper (Moonraker) printers can't do this from LayerPal."


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize(
    "method,path,kwargs",
    [
        ("POST", "/airduct-mode?mode=cooling", {}),
        # Not yet known to be there: the printer hasn't reported them.
        ("GET", "/print/objects", {}),
        ("POST", "/print/skip-objects", {"json": [1]}),
        ("POST", "/drying/start?ams_id=0", {}),
        ("POST", "/drying/stop?ams_id=0", {}),
        ("POST", "/print-options?module_name=spaghetti_detector&enabled=true", {}),
        ("POST", "/calibration?bed_leveling=true", {}),
        ("POST", "/fan-speed?fan=part&speed=50", {}),
    ],
)
async def test_bambu_only_controls_are_refused(async_client: AsyncClient, giga, method, path, kwargs):
    printer = await giga()
    with patch("backend.app.api.routes.printers.printer_manager") as mock_pm:
        response = await async_client.request(method, f"/api/v1/printers/{printer.id}{path}", **kwargs)
        mock_pm.get_client.assert_not_called()
    assert response.status_code == 501
    assert "Klipper (Moonraker)" in response.json()["detail"]


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize(("action", "method"), [("pause", "pause_print"), ("resume", "resume_print")])
async def test_pause_and_resume_reach_the_driver(async_client: AsyncClient, giga, action, method):
    printer = await giga()
    driver = MagicMock()
    getattr(driver, method).return_value = True
    with patch("backend.app.api.routes.printers.printer_manager") as mock_pm:
        mock_pm.get_driver.return_value = driver
        response = await async_client.post(f"/api/v1/printers/{printer.id}/print/{action}")
    assert response.status_code == 200, response.text
    getattr(driver, method).assert_called_once()


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize(
    ("path", "method"),
    [
        ("/print/pause", "pause_print"),
        ("/print/resume", "resume_print"),
        ("/print/stop", "stop_print"),
        ("/print-speed?mode=3", "set_print_speed"),
        ("/chamber-light?on=true", "set_chamber_light"),
        ("/hms/clear", "clear_hms_errors"),
        ("/refresh-status", "request_status_update"),
    ],
)
async def test_the_giga_is_called_off_the_event_loop(async_client: AsyncClient, giga, path, method):
    """Moonraker can take seconds to answer (PAUSE parks the head first): no other printer waits on it."""
    import threading

    from backend.app.main import _user_stopped_printers
    from backend.app.services.klipper_local import KlipperLocalClient

    printer = await giga()
    client = KlipperLocalClient("192.0.2.72", "KLIPPER-02005E00534A", model=printer.model)
    threads: list[threading.Thread] = []

    def answer(*args, **kwargs):
        threads.append(threading.current_thread())
        return True

    setattr(client, method, answer)
    try:
        with (
            patch("backend.app.api.routes.printers.printer_manager") as mock_pm,
            patch("backend.app.services.print_control.printer_manager") as control_pm,
        ):
            for manager in (mock_pm, control_pm):
                manager.get_driver.return_value = client
                manager.get_client.return_value = None
                manager.get_status.return_value = client.state
                manager.stop_print.side_effect = lambda printer_id: client.stop_print()
                manager.request_status_update.side_effect = lambda printer_id: client.request_status_update()
            response = await async_client.post(f"/api/v1/printers/{printer.id}{path}")
        assert response.status_code == 200, response.text
        assert threads and threads[0] is not threading.main_thread()
    finally:
        _user_stopped_printers.discard(printer.id)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_cancel_reaches_the_driver(async_client: AsyncClient, giga):
    from backend.app.main import _user_stopped_printers

    printer = await giga()
    try:
        with (
            patch("backend.app.api.routes.printers.printer_manager") as mock_pm,
            patch("backend.app.services.print_control.printer_manager.stop_print", return_value=True) as send,
        ):
            mock_pm.get_driver.return_value = MagicMock()
            response = await async_client.post(f"/api/v1/printers/{printer.id}/print/stop")
        assert response.status_code == 200, response.text
        send.assert_called_once_with(printer.id)
    finally:
        _user_stopped_printers.discard(printer.id)


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize("heater,target", [("nozzle", 215), ("bed", 60)])
async def test_heater_targets_from_the_card(async_client: AsyncClient, giga, heater, target):
    printer = await giga()
    driver = MagicMock()
    driver.set_temperature.return_value = True
    with patch("backend.app.api.routes.printers.printer_manager") as mock_pm:
        mock_pm.get_temperature_control.return_value = driver
        response = await async_client.post(f"/api/v1/printers/{printer.id}/temperature/{heater}?target={target}")
        mock_pm.get_client.assert_not_called()
    assert response.status_code == 200, response.text
    driver.set_temperature.assert_called_once_with(heater, target)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_heater_targets_through_the_generic_route(async_client: AsyncClient, giga):
    printer = await giga()
    driver = MagicMock()
    driver.set_temperature.return_value = True
    driver.state.temperatures = {"bed": 20, "bed_target": 0, "bed_heating": False}
    with patch("backend.app.api.routes.printers.printer_manager") as mock_pm:
        mock_pm.get_flashforge_client.return_value = None
        mock_pm.get_temperature_control.return_value = driver
        response = await async_client.post(f"/api/v1/printers/{printer.id}/temperature?heater=bed&target=60")
    assert response.status_code == 200, response.text
    driver.set_temperature.assert_called_once_with("bed", 60)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_there_is_no_chamber_heater(async_client: AsyncClient, giga):
    printer = await giga()
    with patch("backend.app.api.routes.printers.printer_manager") as mock_pm:
        response = await async_client.post(f"/api/v1/printers/{printer.id}/temperature?heater=chamber&target=40")
        mock_pm.get_temperature_control.assert_not_called()
    assert response.status_code == 400


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_disconnected_giga(async_client: AsyncClient, giga):
    printer = await giga()
    with patch("backend.app.api.routes.printers.printer_manager") as mock_pm:
        mock_pm.get_temperature_control.return_value = None
        response = await async_client.post(f"/api/v1/printers/{printer.id}/temperature/bed?target=60")
    assert response.status_code == 400
    assert "not connected" in response.json()["detail"].lower()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_the_file_list_comes_from_moonraker(async_client: AsyncClient, giga):
    from backend.app.services.klipper_local import KlipperFiles

    printer = await giga()
    entries = [{"name": "Bracket.gcode", "is_directory": False, "size": 1266500, "mtime": 1734000000}]
    with patch.object(KlipperFiles, "list_files", return_value=entries) as list_files:
        response = await async_client.get(f"/api/v1/printers/{printer.id}/files", params={"path": "/"})

    assert response.status_code == 200, response.text
    data = response.json()
    assert [f["path"] for f in data["files"]] == ["/Bracket.gcode"]
    assert data["capabilities"]["can_download"] is True
    assert data["capabilities"]["can_delete"] is True
    list_files.assert_called_once_with("/")


@pytest.mark.asyncio
@pytest.mark.integration
async def test_deleting_a_file_on_the_giga(async_client: AsyncClient, giga):
    from backend.app.services.klipper_local import KlipperFiles

    printer = await giga()
    with patch.object(KlipperFiles, "delete_file", return_value=True) as delete_file:
        response = await async_client.delete(f"/api/v1/printers/{printer.id}/files", params={"path": "/Bracket.gcode"})
    assert response.status_code == 200, response.text
    delete_file.assert_called_once_with("/Bracket.gcode")


@pytest.mark.asyncio
@pytest.mark.integration
async def test_plate_previews_are_refused(async_client: AsyncClient, giga):
    printer = await giga()
    with patch("backend.app.api.routes.printers.download_file_bytes_async", new=AsyncMock()) as download:
        response = await async_client.get(
            f"/api/v1/printers/{printer.id}/files/plates", params={"path": "/Bracket.gcode"}
        )
    assert response.status_code == 501
    download.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_the_address_may_change_with_its_port(async_client: AsyncClient, giga):
    printer = await giga()
    with patch("backend.app.api.routes.printers.printer_manager") as mock_pm:
        mock_pm.connect_printer = AsyncMock(return_value=True)
        response = await async_client.patch(f"/api/v1/printers/{printer.id}", json={"ip_address": "192.0.2.72:7125"})
    assert response.status_code == 200, response.text
    assert response.json()["ip_address"] == "192.0.2.72:7125"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_bambu_address_may_not_get_a_port(async_client: AsyncClient, printer_factory):
    printer = await printer_factory()
    response = await async_client.patch(f"/api/v1/printers/{printer.id}", json={"ip_address": "192.168.1.5:8883"})
    assert response.status_code == 422


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_giga_in_maintenance_mode_keeps_its_file_store(async_client: AsyncClient, giga):
    from backend.app.services.printer_drivers import driver_spec_at, forget_printer_address

    printer = await giga(model="Some Voron", ip_address="192.0.2.80")
    try:
        with patch("backend.app.api.routes.printers.printer_manager") as mock_pm:
            response = await async_client.patch(f"/api/v1/printers/{printer.id}", json={"is_active": False})
            mock_pm.connect_printer.assert_not_called()
        assert response.status_code == 200, response.text
        assert driver_spec_at("192.0.2.80", "Some Voron").vendor == "klipper"

        with patch("backend.app.api.routes.printers.printer_manager"):
            response = await async_client.delete(f"/api/v1/printers/{printer.id}")
        assert response.status_code == 200, response.text
        assert driver_spec_at("192.0.2.80", "Some Voron").vendor == "bambu"
    finally:
        forget_printer_address(printer.id)
