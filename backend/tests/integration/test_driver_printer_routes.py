"""The printers API on a printer of another brand, with the stand-in driver behind it.

The routes reach such a printer through the driver contract only: the shared
calls, the optional controls (temperatures, heaters by id, G-code for homing
and jogging) and the capabilities it reports.
"""

import threading
from unittest.mock import MagicMock, patch

import pytest
from httpx import AsyncClient

from backend.app.services.printer_drivers import ConnectionSettings
from backend.tests.driver_standin import STANDIN, STANDIN_MODEL, StandinDriver, registered_standin


@pytest.fixture
async def bench(printer_factory):
    with registered_standin():
        yield await printer_factory(
            name="Bench",
            vendor=STANDIN,
            model=STANDIN_MODEL,
            serial_number="STANDIN-1",
            access_code="",
            ip_address="192.0.2.72",
        )


def connected(**state) -> StandinDriver:
    driver = StandinDriver(ConnectionSettings("192.0.2.72", "STANDIN-1", "", STANDIN_MODEL))
    driver.state.connected = True
    driver.state.state = "IDLE"
    driver.state.raw_data = {"homed_axes": "xyz"}
    driver.state.temperatures = {"nozzle": 25.0, "nozzle_target": 0.0, "bed": 22.0, "bed_target": 0.0}
    for name, value in state.items():
        setattr(driver.state, name, value)
    return driver


def manager_for(driver: StandinDriver) -> MagicMock:
    manager = MagicMock()
    manager.get_driver.return_value = driver
    manager.get_client.return_value = None
    manager.get_status.return_value = driver.state
    manager.get_capabilities.return_value = None
    manager.get_temperature_control.return_value = driver
    manager.get_driver_control.side_effect = lambda printer_id, control: driver if isinstance(driver, control) else None
    manager.stop_print.side_effect = lambda printer_id: driver.stop_print()
    manager.request_status_update.side_effect = lambda printer_id: driver.request_status_update()
    manager.is_awaiting_plate_clear.return_value = False
    return manager


async def request(async_client: AsyncClient, driver: StandinDriver, method: str, path: str, **kwargs):
    manager = manager_for(driver)
    with (
        patch("backend.app.api.routes.printers.printer_manager", manager),
        patch("backend.app.services.print_control.printer_manager", manager),
    ):
        return await async_client.request(method, path, **kwargs)


@pytest.fixture(autouse=True)
def _no_user_stop_left_behind():
    from backend.app.main import _user_stopped_printers

    yield
    _user_stopped_printers.clear()


@pytest.mark.asyncio
@pytest.mark.integration
class TestSharedCalls:
    @pytest.mark.parametrize(
        ("action", "call"), [("pause", "pause_print"), ("resume", "resume_print"), ("stop", "stop_print")]
    )
    async def test_pause_resume_and_stop_reach_the_driver(self, async_client: AsyncClient, bench, action, call):
        driver = connected(state="RUNNING")
        response = await request(async_client, driver, "POST", f"/api/v1/printers/{bench.id}/print/{action}")
        assert response.status_code == 200, response.text
        assert driver.calls == [(call,)]

    async def test_a_temperature_goes_through_temperature_control(self, async_client: AsyncClient, bench):
        driver = connected()
        response = await request(
            async_client, driver, "POST", f"/api/v1/printers/{bench.id}/temperature/nozzle?target=200"
        )
        assert response.status_code == 200, response.text
        assert driver.calls == [("set_temperature", "nozzle", 200)]


@pytest.mark.asyncio
@pytest.mark.integration
class TestHeatersByID:
    HEATERS = [
        {"id": "zone2", "kind": "bed", "temperature": 21.0, "target": 0.0, "max_temp": 110.0, "settable": True},
        {"id": "probe", "kind": "sensor", "temperature": 30.0, "target": None, "max_temp": None, "settable": False},
    ]

    async def test_one_heater_by_its_id(self, async_client: AsyncClient, bench):
        driver = connected(heaters=[dict(h) for h in self.HEATERS])
        path = f"/api/v1/printers/{bench.id}/temperature?heater=zone2&target=60"
        response = await request(async_client, driver, "POST", path)
        assert response.status_code == 200, response.text
        assert driver.calls == [("set_heater", "zone2", 60)]

    async def test_not_above_its_limit_nor_a_sensor(self, async_client: AsyncClient, bench):
        driver = connected(heaters=[dict(h) for h in self.HEATERS])
        for query in ("heater=zone2&target=111", "heater=probe&target=40", "heater=nowhere&target=40"):
            response = await request(async_client, driver, "POST", f"/api/v1/printers/{bench.id}/temperature?{query}")
            assert response.status_code == 400, query
        assert driver.calls == []


@pytest.mark.asyncio
@pytest.mark.integration
class TestMotion:
    async def test_not_before_homing(self, async_client: AsyncClient, bench):
        driver = connected(raw_data={"homed_axes": ""})
        response = await request(async_client, driver, "POST", f"/api/v1/printers/{bench.id}/bed-jog?distance=5")
        assert response.status_code == 409
        assert driver.calls == []

    async def test_not_while_printing(self, async_client: AsyncClient, bench):
        driver = connected(state="RUNNING")
        response = await request(async_client, driver, "POST", f"/api/v1/printers/{bench.id}/home-axes")
        assert response.status_code == 409
        assert driver.calls == []

    async def test_no_filament_through_a_cold_nozzle(self, async_client: AsyncClient, bench):
        driver = connected()
        response = await request(async_client, driver, "POST", f"/api/v1/printers/{bench.id}/extruder-jog?distance=5")
        assert response.status_code == 409
        assert driver.calls == []

    async def test_filament_through_a_hot_nozzle(self, async_client: AsyncClient, bench):
        driver = connected(temperatures={"nozzle": 220.0, "nozzle_target": 220.0})
        response = await request(async_client, driver, "POST", f"/api/v1/printers/{bench.id}/extruder-jog?distance=5")
        assert response.status_code == 200, response.text
        assert driver.calls == [("send_gcode", "M83\nG1 E5.00 F300\nM82")]

    # A printer that says which of its heads is active.
    HEADS = [
        {"id": "head1", "kind": "nozzle", "temperature": 220.0, "target": 220.0, "max_temp": 300.0, "settable": True},
        {"id": "head2", "kind": "nozzle", "temperature": 25.0, "target": 0.0, "max_temp": 300.0, "settable": True},
    ]

    @pytest.mark.parametrize(("active", "status"), [("head2", 409), ("head1", 200), ("head3", 409)])
    async def test_the_active_head_must_be_hot(self, async_client: AsyncClient, bench, active, status):
        """``G1 E`` moves the active head: head 1 being hot says nothing about head 2, nor a head not listed."""
        driver = connected(
            heaters=[dict(h) for h in self.HEADS],
            raw_data={"homed_axes": "xyz", "active_extruder": active},
            temperatures={"nozzle": 220.0, "nozzle_target": 220.0},
        )
        response = await request(async_client, driver, "POST", f"/api/v1/printers/{bench.id}/extruder-jog?distance=5")
        assert response.status_code == status, response.text


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize(
    ("path", "call"),
    [
        ("/print/pause", "pause_print"),
        ("/print/resume", "resume_print"),
        ("/print/stop", "stop_print"),
        ("/print-speed?mode=3", "set_print_speed"),
        ("/chamber-light?on=true", "set_chamber_light"),
        ("/hms/clear", "clear_hms_errors"),
        ("/refresh-status", "request_status_update"),
        ("/temperature/nozzle?target=200", "set_temperature"),
    ],
)
async def test_a_driver_that_waits_on_its_printer_is_called_off_the_event_loop(
    async_client: AsyncClient, bench, path, call
):
    """A slow answer (a pause that parks the head first) must not hold up every other printer."""
    driver = connected(state="RUNNING")
    threads: list[threading.Thread] = []

    def answer(*args, **kwargs):
        threads.append(threading.current_thread())
        return True

    setattr(driver, call, answer)
    response = await request(async_client, driver, "POST", f"/api/v1/printers/{bench.id}{path}")
    assert response.status_code == 200, response.text
    assert threads and threads[0] is not threading.main_thread()
