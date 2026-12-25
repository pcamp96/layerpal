"""A printer's cameras: the list, and picking one for the stream and the snapshot.

A printer whose driver lists several cameras (the stand-in brand here) shows each.
The external camera set in LayerPal sits beside them, as the main camera when
it is on. Bambu printers keep their one camera.
"""

from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from backend.app.api.routes import camera as camera_routes
from backend.app.services.printer_drivers import CameraSource
from backend.tests.driver_standin import STANDIN, STANDIN_MODEL, registered_standin

JPEG = b"\xff\xd8\xff\xe0frame"

NOZZLE = CameraSource(
    stream_url="http://192.0.2.72:80/webcam/?action=stream",
    snapshot_url="http://192.0.2.72:80/webcam/?action=snapshot",
    id="nozzle",
    name="Nozzle",
    rotation=90,
)
BED = CameraSource(
    snapshot_url="http://192.0.2.72:80/webcam2/?action=snapshot",
    id="bed",
    name="Bed",
    rotation=180,
    flip_horizontal=True,
)


async def _standin(printer_factory, **kwargs):
    return await printer_factory(
        name="Bench",
        vendor=STANDIN,
        model=STANDIN_MODEL,
        ip_address="192.0.2.72",
        serial_number="STANDIN-TEST",
        access_code="",
        **kwargs,
    )


@pytest.fixture(autouse=True)
def cameras():
    """The stand-in brand, whose printers list the cameras in this list (none at first)."""
    listed: list[CameraSource] = []
    with registered_standin(cameras=listed):
        yield listed


@pytest.fixture
def two_cameras(cameras):
    cameras[:] = [NOZZLE, BED]


class TestTheList:
    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_a_bambu_printer_has_its_own_camera(self, async_client: AsyncClient, printer_factory):
        printer = await printer_factory(camera_rotation=90)
        response = await async_client.get(f"/api/v1/printers/{printer.id}/cameras")
        assert response.status_code == 200
        assert response.json() == {
            "cameras": [
                {
                    "id": "printer",
                    "kind": "builtin",
                    "name": "",
                    "rotation": 90,
                    "flip_horizontal": False,
                    "flip_vertical": False,
                }
            ]
        }

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_a_bambu_printer_with_an_external_camera_shows_only_that(
        self, async_client: AsyncClient, printer_factory
    ):
        printer = await printer_factory(
            external_camera_enabled=True, external_camera_url="http://192.0.2.50/mjpeg", external_camera_type="mjpeg"
        )
        response = await async_client.get(f"/api/v1/printers/{printer.id}/cameras")
        assert [(c["id"], c["kind"]) for c in response.json()["cameras"]] == [("external", "external")]

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_every_camera_the_driver_lists_with_its_orientation(
        self, async_client: AsyncClient, printer_factory, two_cameras
    ):
        printer = await _standin(printer_factory)
        cameras = (await async_client.get(f"/api/v1/printers/{printer.id}/cameras")).json()["cameras"]
        assert [(c["id"], c["kind"], c["name"], c["rotation"]) for c in cameras] == [
            ("nozzle", "driver", "Nozzle", 90),
            ("bed", "driver", "Bed", 180),
        ]
        assert cameras[1]["flip_horizontal"] is True

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_the_rotation_set_in_layerpal_turns_the_main_camera(
        self, async_client: AsyncClient, printer_factory, two_cameras
    ):
        printer = await _standin(printer_factory, camera_rotation=270)
        cameras = (await async_client.get(f"/api/v1/printers/{printer.id}/cameras")).json()["cameras"]
        assert [c["rotation"] for c in cameras] == [270, 180]

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_an_external_camera_comes_first_beside_the_printers_own(
        self, async_client: AsyncClient, printer_factory, two_cameras
    ):
        printer = await _standin(
            printer_factory,
            external_camera_enabled=True,
            external_camera_url="http://192.0.2.50/mjpeg",
            external_camera_type="mjpeg",
        )
        cameras = (await async_client.get(f"/api/v1/printers/{printer.id}/cameras")).json()["cameras"]
        assert [(c["id"], c["kind"]) for c in cameras] == [
            ("external", "external"),
            ("nozzle", "driver"),
            ("bed", "driver"),
        ]
        # Not the main camera now: it turns as the printer's configuration says.
        assert cameras[1]["rotation"] == 90


class TestSnapshot:
    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_the_main_camera_by_default_and_another_when_asked(
        self, async_client: AsyncClient, printer_factory, two_cameras
    ):
        printer = await _standin(printer_factory)
        with patch.object(camera_routes, "read_camera_source_frame", new=AsyncMock(return_value=JPEG)) as read:
            main = await async_client.get(f"/api/v1/printers/{printer.id}/camera/snapshot")
            bed = await async_client.get(f"/api/v1/printers/{printer.id}/camera/snapshot", params={"camera": "bed"})
        assert main.status_code == 200 and bed.status_code == 200
        assert [call.args[0] for call in read.await_args_list] == [NOZZLE, BED]

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_another_camera_never_gets_the_main_cameras_live_frame(
        self, async_client: AsyncClient, printer_factory, two_cameras
    ):
        printer = await _standin(printer_factory)
        with (
            patch.object(camera_routes, "live_frame_for_capture", return_value=(True, b"main-frame")) as live,
            patch.object(camera_routes, "read_camera_source_frame", new=AsyncMock(return_value=JPEG)),
        ):
            response = await async_client.get(
                f"/api/v1/printers/{printer.id}/camera/snapshot", params={"camera": "bed"}
            )
        assert response.content == JPEG
        live.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_an_external_camera_on_a_driver_printer_is_used(
        self, async_client: AsyncClient, printer_factory, two_cameras
    ):
        # It used to be ignored: the printer's own camera always won.
        printer = await _standin(
            printer_factory,
            external_camera_enabled=True,
            external_camera_url="http://192.0.2.50/mjpeg",
            external_camera_type="mjpeg",
        )
        with (
            patch("backend.app.services.external_camera.capture_frame", new=AsyncMock(return_value=b"external")),
            patch.object(camera_routes, "read_camera_source_frame", new=AsyncMock(return_value=JPEG)) as read,
        ):
            main = await async_client.get(f"/api/v1/printers/{printer.id}/camera/snapshot")
            nozzle = await async_client.get(
                f"/api/v1/printers/{printer.id}/camera/snapshot", params={"camera": "nozzle"}
            )
        assert main.content == b"external"
        assert nozzle.content == JPEG
        assert [call.args[0] for call in read.await_args_list] == [NOZZLE]

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_a_camera_the_printer_doesnt_have(self, async_client: AsyncClient, printer_factory, two_cameras):
        printer = await _standin(printer_factory)
        unknown = await async_client.get(f"/api/v1/printers/{printer.id}/camera/snapshot", params={"camera": "side"})
        external = await async_client.get(
            f"/api/v1/printers/{printer.id}/camera/snapshot", params={"camera": "external"}
        )
        malformed = await async_client.get(
            f"/api/v1/printers/{printer.id}/camera/snapshot", params={"camera": "../etc"}
        )
        assert (unknown.status_code, external.status_code, malformed.status_code) == (404, 404, 422)

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_a_printer_that_is_off_has_no_camera_to_reach(self, async_client: AsyncClient, printer_factory):
        printer = await _standin(printer_factory)
        response = await async_client.get(f"/api/v1/printers/{printer.id}/camera/snapshot")
        assert response.status_code == 503


class TestStream:
    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_the_stream_shows_the_camera_asked_for(self, async_client: AsyncClient, printer_factory, two_cameras):
        printer = await _standin(printer_factory)
        streamed = []

        async def fake_stream(printer_id, source, fps, *, record_frame=True):
            streamed.append((source, record_frame))
            yield b"--frame\r\n"

        with patch.object(camera_routes, "_generate_driver_polling_stream", fake_stream):
            main = await async_client.get(f"/api/v1/printers/{printer.id}/camera/stream")
            bed = await async_client.get(f"/api/v1/printers/{printer.id}/camera/stream", params={"camera": "bed"})
        assert main.status_code == 200 and bed.status_code == 200
        # Only the main camera's frames become the printer's last frame.
        assert streamed == [(NOZZLE, True), (BED, False)]

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_another_cameras_frames_keep_the_stream_alive_but_arent_kept(self, printer_factory):
        printer = await _standin(printer_factory)
        stream = camera_routes._generate_driver_polling_stream(printer.id, BED, fps=1, record_frame=False)
        try:
            with patch.object(camera_routes, "read_camera_source_frame", new=AsyncMock(return_value=JPEG)):
                await anext(stream)
        finally:
            await stream.aclose()
        try:
            assert printer.id not in camera_routes._last_frames
            assert printer.id in camera_routes._last_frame_times
        finally:
            camera_routes._last_frame_times.pop(printer.id, None)
