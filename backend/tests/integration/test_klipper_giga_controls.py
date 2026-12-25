"""The Giga's own controls through the printers API: bed zones, fans, motion, skipping objects, actions.

A real ``KlipperLocalClient`` with the Giga's recorded objects and printer.cfg
(``_fixtures/moonraker_giga``) stands behind the routes; only its Moonraker
calls are replaced.
"""

import dataclasses
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from httpx import AsyncClient

from backend.app.services.klipper_hardware import NOZZLE, Heater, discover
from backend.app.services.klipper_local import KlipperLocalClient
from backend.app.services.klipper_models import ORANGESTORM_GIGA

GIGA = ORANGESTORM_GIGA.name
FIXTURES = Path(__file__).resolve().parents[1] / "_fixtures" / "moonraker_giga"


def fixture(name: str):
    return json.loads((FIXTURES / f"{name}.json").read_text())


@pytest.fixture
def giga(printer_factory):
    async def make():
        return await printer_factory(
            name="Giga",
            vendor="klipper",
            model=GIGA,
            serial_number="KLIPPER-02005E00534A",
            access_code="",
            ip_address="192.0.2.72",
        )

    return make


def connected_giga(status: dict | None = None, state: str = "standby") -> KlipperLocalClient:
    client = KlipperLocalClient("192.0.2.72", "KLIPPER-02005E00534A", model=GIGA)
    client._hardware = discover(
        fixture("printer_objects_list")["result"]["objects"],
        fixture("printer_objects_query_configfile")["result"]["status"]["configfile"]["settings"],
        ORANGESTORM_GIGA,
    )
    client._objects_known = True
    client._load_metadata = lambda filename: None
    client.moonraker.run_gcode = MagicMock(return_value=True)
    client._post_action = MagicMock(return_value=True)
    client._status = {
        "webhooks": {"state": "ready"},
        "print_stats": {"state": state, "filename": "Bracket.gcode" if state != "standby" else ""},
        "toolhead": {"homed_axes": "xyz", "extruder": "extruder"},
        "extruder": {"temperature": 25.0, "target": 0.0},
        "heater_bed": {"temperature": 22.0, "target": 0.0},
        "heater_generic heater_bed1": {"temperature": 58.0, "target": 60.0},
        "heater_generic heater_bed2": {"temperature": 23.0, "target": 0.0},
        "heater_generic heater_bed3": {"temperature": 22.0, "target": 0.0},
        "output_pin fan1": {"value": 0.0},
        "filament_switch_sensor fila": {"filament_detected": True, "enabled": True},
        **(status or {}),
    }
    client._apply()
    return client


def manager_for(client: KlipperLocalClient) -> MagicMock:
    manager = MagicMock()
    manager.get_driver_control.side_effect = lambda printer_id, control: client if isinstance(client, control) else None
    manager.get_capabilities.return_value = client.capabilities
    manager.get_status.return_value = client.state
    manager.get_driver.return_value = client
    manager.is_awaiting_plate_clear.return_value = False
    return manager


def sent(client: KlipperLocalClient) -> list[str]:
    return [call.args[0] for call in client.moonraker.run_gcode.call_args_list]


async def request(async_client: AsyncClient, client, method: str, path: str, **kwargs):
    with patch("backend.app.api.routes.printers.printer_manager", manager_for(client)):
        return await async_client.request(method, path, **kwargs)


@pytest.mark.asyncio
@pytest.mark.integration
class TestStatus:
    async def test_each_zone_fan_and_sensor(self, async_client: AsyncClient, giga):
        printer = await giga()
        response = await request(async_client, connected_giga(), "GET", f"/api/v1/printers/{printer.id}/status")
        assert response.status_code == 200, response.text
        data = response.json()
        zones = [h for h in data["heaters"] if h["kind"] == "bed"]
        assert [(z["position"], z["temperature"], z["target"]) for z in zones] == [
            ("front_left", 22.0, 0.0),
            ("front_right", 58.0, 60.0),
            ("back_right", 23.0, 0.0),
            ("back_left", 22.0, 0.0),
        ]
        assert zones[1]["area"] == [0.5, 0.0, 1.0, 0.5]
        assert [f["id"] for f in data["fans"] if f["settable"]] == ["output_pin fan1"]
        assert data["filament_sensors"][0]["detected"] is True
        caps = data["capabilities"]
        assert caps["can_fan_control"] and caps["can_skip_objects"] and caps["can_machine_actions"]


@pytest.mark.asyncio
@pytest.mark.integration
class TestHeaters:
    async def test_one_bed_zone(self, async_client: AsyncClient, giga):
        printer = await giga()
        client = connected_giga()
        response = await request(
            async_client,
            client,
            "POST",
            f"/api/v1/printers/{printer.id}/temperature",
            params={"heater": "heater_generic heater_bed2", "target": 60},
        )
        assert response.status_code == 200, response.text
        assert sent(client) == ["SET_HEATER_TEMPERATURE HEATER=heater_bed2 TARGET=60"]

    async def test_above_the_heaters_limit(self, async_client: AsyncClient, giga):
        printer = await giga()
        client = connected_giga()
        response = await request(
            async_client,
            client,
            "POST",
            f"/api/v1/printers/{printer.id}/temperature",
            params={"heater": "heater_bed", "target": 131},
        )
        assert response.status_code == 400
        assert "130" in response.json()["detail"]
        assert sent(client) == []

    async def test_a_head_that_is_not_fitted(self, async_client: AsyncClient, giga):
        printer = await giga()
        response = await request(
            async_client,
            connected_giga(),
            "POST",
            f"/api/v1/printers/{printer.id}/temperature",
            params={"heater": "extruder1", "target": 200},
        )
        assert response.status_code == 400


@pytest.mark.asyncio
@pytest.mark.integration
class TestFans:
    @pytest.mark.parametrize("fan", ["part", "output_pin fan1"])
    async def test_the_part_fan(self, async_client: AsyncClient, giga, fan):
        printer = await giga()
        client = connected_giga()
        response = await request(
            async_client, client, "POST", f"/api/v1/printers/{printer.id}/fan-speed", params={"fan": fan, "speed": 50}
        )
        assert response.status_code == 200, response.text
        assert sent(client) == ["SET_PIN PIN=fan1 VALUE=128"]

    @pytest.mark.parametrize("fan", ["heater_fan heater1fan", "aux", "chamber"])
    async def test_fans_that_cannot_be_set(self, async_client: AsyncClient, giga, fan):
        printer = await giga()
        client = connected_giga()
        response = await request(
            async_client, client, "POST", f"/api/v1/printers/{printer.id}/fan-speed", params={"fan": fan, "speed": 50}
        )
        assert response.status_code == 400
        assert sent(client) == []


@pytest.mark.asyncio
@pytest.mark.integration
class TestMotion:
    async def test_home(self, async_client: AsyncClient, giga):
        printer = await giga()
        client = connected_giga()
        response = await request(async_client, client, "POST", f"/api/v1/printers/{printer.id}/home-axes")
        assert response.status_code == 200, response.text
        assert sent(client) == ["G28"]

    async def test_z_jog(self, async_client: AsyncClient, giga):
        printer = await giga()
        client = connected_giga()
        response = await request(async_client, client, "POST", f"/api/v1/printers/{printer.id}/bed-jog?distance=5")
        assert response.status_code == 200, response.text
        assert sent(client) == ["G91\nG1 Z5.00 F600\nG90"]

    async def test_xy_jog(self, async_client: AsyncClient, giga):
        printer = await giga()
        client = connected_giga()
        response = await request(async_client, client, "POST", f"/api/v1/printers/{printer.id}/xy-jog?x=10")
        assert response.status_code == 200, response.text
        assert sent(client) == ["G91\nG1 X10.00 F6000\nG90"]

    async def test_not_before_homing(self, async_client: AsyncClient, giga):
        printer = await giga()
        client = connected_giga({"toolhead": {"homed_axes": "", "extruder": "extruder"}})
        response = await request(async_client, client, "POST", f"/api/v1/printers/{printer.id}/bed-jog?distance=5")
        assert response.status_code == 409
        assert "Home" in response.json()["detail"]
        assert sent(client) == []

    async def test_not_while_printing(self, async_client: AsyncClient, giga):
        printer = await giga()
        client = connected_giga(state="printing")
        response = await request(async_client, client, "POST", f"/api/v1/printers/{printer.id}/home-axes")
        assert response.status_code == 409
        assert sent(client) == []

    async def test_no_filament_through_a_cold_nozzle(self, async_client: AsyncClient, giga):
        printer = await giga()
        client = connected_giga()
        response = await request(async_client, client, "POST", f"/api/v1/printers/{printer.id}/extruder-jog?distance=5")
        assert response.status_code == 409
        assert sent(client) == []

    @staticmethod
    def two_heads(status: dict) -> KlipperLocalClient:
        """The Giga with a second head fitted (it takes up to four)."""
        client = connected_giga(status)
        second = Heater("extruder1", NOZZLE, 1, max_temp=330.0)
        client._hardware = dataclasses.replace(client._hardware, heaters=(*client._hardware.heaters, second))
        client._apply()
        return client

    async def test_the_active_head_must_be_hot_not_head_1(self, async_client: AsyncClient, giga):
        """``G1 E`` moves the active head; head 1 being hot says nothing about it."""
        printer = await giga()
        client = self.two_heads(
            {
                "toolhead": {"homed_axes": "xyz", "extruder": "extruder1"},
                "extruder": {"temperature": 220.0, "target": 220.0},
                "extruder1": {"temperature": 25.0, "target": 0.0},
            }
        )
        response = await request(async_client, client, "POST", f"/api/v1/printers/{printer.id}/extruder-jog?distance=5")
        assert response.status_code == 409
        assert sent(client) == []

    async def test_filament_through_a_hot_active_head(self, async_client: AsyncClient, giga):
        printer = await giga()
        client = self.two_heads(
            {
                "toolhead": {"homed_axes": "xyz", "extruder": "extruder1"},
                "extruder": {"temperature": 25.0, "target": 0.0},
                "extruder1": {"temperature": 220.0, "target": 220.0},
            }
        )
        response = await request(async_client, client, "POST", f"/api/v1/printers/{printer.id}/extruder-jog?distance=5")
        assert response.status_code == 200, response.text
        assert sent(client) == ["M83\nG1 E5.00 F300\nM82"]

    async def test_filament_through_a_hot_nozzle(self, async_client: AsyncClient, giga):
        printer = await giga()
        client = connected_giga({"extruder": {"temperature": 220.0, "target": 220.0}})
        response = await request(async_client, client, "POST", f"/api/v1/printers/{printer.id}/extruder-jog?distance=5")
        assert response.status_code == 200, response.text
        assert sent(client) == ["M83\nG1 E5.00 F300\nM82"]


EXCLUDE = {
    "exclude_object": {
        "objects": [
            {"name": "CUBE_ID_0_COPY_0", "center": [607.5, 200.0], "polygon": [[597.5, 190], [617.5, 210]]},
            {"name": "CUBE_ID_0_COPY_1", "center": [200.0, 200.0], "polygon": [[190, 190], [210, 210]]},
        ],
        "excluded_objects": [],
        "current_object": "CUBE_ID_0_COPY_0",
    }
}


@pytest.mark.asyncio
@pytest.mark.integration
class TestSkippingObjects:
    async def test_the_objects_come_from_the_printer(self, async_client: AsyncClient, giga):
        printer = await giga()
        client = connected_giga(EXCLUDE, state="printing")
        response = await request(async_client, client, "GET", f"/api/v1/printers/{printer.id}/print/objects")
        assert response.status_code == 200, response.text
        data = response.json()
        assert [(o["id"], o["name"], o["skipped"]) for o in data["objects"]] == [
            (1, "CUBE_ID_0_COPY_0", False),
            (2, "CUBE_ID_0_COPY_1", False),
        ]
        assert data["objects"][0]["polygon"] == [[597.5, 190.0], [617.5, 210.0]]
        assert data["is_printing"] is True

    async def test_skip_one(self, async_client: AsyncClient, giga):
        printer = await giga()
        client = connected_giga(EXCLUDE, state="printing")
        response = await request(
            async_client, client, "POST", f"/api/v1/printers/{printer.id}/print/skip-objects", json=[2]
        )
        assert response.status_code == 200, response.text
        assert sent(client) == ["EXCLUDE_OBJECT NAME=CUBE_ID_0_COPY_1"]
        assert "CUBE_ID_0_COPY_1" in response.json()["message"]

    async def test_no_object_mask_for_the_card(self, async_client: AsyncClient, giga):
        printer = await giga()
        client = connected_giga(EXCLUDE, state="printing")
        client.state.subtask_name = "Bracket"
        response = await request(async_client, client, "GET", f"/api/v1/printers/{printer.id}/cover?view=pick")
        assert response.status_code == 404


@pytest.mark.asyncio
@pytest.mark.integration
class TestMachineActions:
    async def test_the_list(self, async_client: AsyncClient, giga):
        printer = await giga()
        response = await request(
            async_client, connected_giga(), "GET", f"/api/v1/printers/{printer.id}/machine-actions"
        )
        assert response.status_code == 200, response.text
        actions = response.json()["actions"]
        assert [a["id"] for a in actions] == ["home", "z_tilt", "bed_mesh", "motors_off", "firmware_restart"]
        # The G-code behind them stays on the server.
        assert all("gcode" not in a for a in actions)

    async def test_run_one(self, async_client: AsyncClient, giga):
        printer = await giga()
        client = connected_giga()
        response = await request(async_client, client, "POST", f"/api/v1/printers/{printer.id}/machine-actions/z_tilt")
        assert response.status_code == 200, response.text
        client.moonraker.run_gcode.assert_called_once_with("Z_TILT_ADJUST", wait=False)

    async def test_an_unknown_one(self, async_client: AsyncClient, giga):
        printer = await giga()
        response = await request(
            async_client, connected_giga(), "POST", f"/api/v1/printers/{printer.id}/machine-actions/macro:NOPE"
        )
        assert response.status_code == 404

    async def test_not_while_printing(self, async_client: AsyncClient, giga):
        printer = await giga()
        client = connected_giga(state="printing")
        response = await request(
            async_client, client, "POST", f"/api/v1/printers/{printer.id}/machine-actions/bed_mesh"
        )
        assert response.status_code == 409
        assert sent(client) == []

    async def test_clearing_errors_of_a_ready_printer(self, async_client: AsyncClient, giga):
        printer = await giga()
        client = connected_giga()
        response = await request(async_client, client, "POST", f"/api/v1/printers/{printer.id}/hms/clear")
        assert response.status_code == 200, response.text
        client._post_action.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_switching_the_filament_sensor_off(async_client: AsyncClient, giga):
    printer = await giga()
    client = connected_giga()
    response = await request(
        async_client,
        client,
        "POST",
        f"/api/v1/printers/{printer.id}/filament-sensor",
        params={"sensor": "filament_switch_sensor fila", "enabled": "false"},
    )
    assert response.status_code == 200, response.text
    assert sent(client) == ["SET_FILAMENT_SENSOR SENSOR=fila ENABLE=0"]
    assert client.state.filament_sensors[0]["enabled"] is False
