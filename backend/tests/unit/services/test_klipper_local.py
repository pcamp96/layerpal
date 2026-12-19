"""The Klipper (Moonraker) client, files and probe, against recorded Giga responses.

The fixtures in ``tests/_fixtures/moonraker_giga`` are real answers from an
Elegoo OrangeStorm Giga (Moonraker v0.7.1) with addresses and file names made
up. HTTP goes to a fake Moonraker; nothing here touches a network.
"""

from __future__ import annotations

import io
import json
import time
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from backend.app.services import klipper_local
from backend.app.services.klipper_local import (
    KlipperFiles,
    KlipperLocalClient,
    Moonraker,
    MoonrakerAuthError,
    MoonrakerError,
    copy_gcode_narrowing_bed_zones,
    gcode_plates_in_3mf,
    light_pin,
    normalize_state,
    printer_id_from_system_info,
    probe_klipper,
    remaining_minutes,
    remote_gcode_name,
    speed_percent_to_level,
    split_address,
    subtask_name_for,
)
from backend.app.services.printer_drivers import CameraSource

FIXTURES = Path(__file__).resolve().parents[2] / "_fixtures" / "moonraker_giga"


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text())


class FakeMoonraker:
    """Moonraker's HTTP API as a table of routes, patched over httpx."""

    def __init__(self, ports_up: tuple[int, ...] = (80,)) -> None:
        self.ports_up = ports_up
        self.routes: dict[tuple[str, str], Any] = {
            ("GET", "/server/info"): fixture("server_info"),
            ("GET", "/printer/info"): fixture("printer_info"),
            ("GET", "/machine/system_info"): fixture("machine_system_info"),
            ("GET", "/printer/objects/list"): fixture("printer_objects_list"),
            ("GET", "/printer/objects/query"): self.query,
            ("GET", "/server/webcams/list"): fixture("server_webcams_list"),
            ("GET", "/server/files/directory"): fixture("server_files_directory_gcodes"),
            ("GET", "/server/files/metadata"): fixture("server_files_metadata"),
        }
        self.calls: list[dict[str, Any]] = []

    @staticmethod
    def query(call: dict[str, Any]) -> httpx.Response:
        """The idle status; printer.cfg when that is what's asked for."""
        if "configfile=settings" in call["raw_query"]:
            return httpx.Response(200, json=fixture("printer_objects_query_configfile"))
        return httpx.Response(200, json=fixture("printer_objects_query_idle"))

    def handle(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        parts = urlsplit(url)
        if parts.port not in self.ports_up:
            raise httpx.ConnectError("connection refused")
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        query.update({k: str(v) for k, v in (kwargs.get("params") or {}).items()})
        call = {"method": method, "path": parts.path, "query": query, "raw_query": parts.query, **kwargs}
        self.calls.append(call)
        route = self.routes.get((method, parts.path))
        if route is None and method == "GET" and parts.path.startswith("/server/files/gcodes/"):
            route = self.routes.get(("GET", "/server/files/gcodes/*"))
        if route is None:
            return httpx.Response(404, json={"error": {"code": 404, "message": "Not Found"}})
        if callable(route):
            return route(call)
        if isinstance(route, httpx.Response):
            return route
        return httpx.Response(200, json=route)

    def called(self, method: str, path: str) -> list[dict[str, Any]]:
        return [c for c in self.calls if c["method"] == method and c["path"] == path]


@pytest.fixture(autouse=True)
def moonraker(monkeypatch) -> FakeMoonraker:
    """Every test gets the fake, so none can reach a real address."""
    fake = FakeMoonraker()
    monkeypatch.setattr(klipper_local.httpx, "get", lambda url, **kw: fake.handle("GET", url, **kw))
    monkeypatch.setattr(klipper_local.httpx, "post", lambda url, **kw: fake.handle("POST", url, **kw))
    monkeypatch.setattr(klipper_local.httpx, "request", lambda method, url, **kw: fake.handle(method, url, **kw))
    return fake


def ok(result: Any = "ok") -> httpx.Response:
    return httpx.Response(200, json={"result": result})


def make_3mf(path: Path, plates: dict[int, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("3D/3dmodel.model", "<model/>")
        for plate, gcode in plates.items():
            archive.writestr(f"Metadata/plate_{plate}.gcode", gcode)
    return path


# --- Helpers -------------------------------------------------------------------


class TestHelpers:
    @pytest.mark.parametrize(
        ("address", "expected"),
        [
            ("192.0.2.72", ("192.0.2.72", None)),
            ("192.0.2.72:7125", ("192.0.2.72", 7125)),
            ("http://giga.local:80/", ("giga.local", 80)),
            ("[2001:db8::1]:7125", ("2001:db8::1", 7125)),
            ("2001:db8::1", ("2001:db8::1", None)),
        ],
    )
    def test_split_address(self, address, expected):
        assert split_address(address) == expected

    @pytest.mark.parametrize(
        ("raw", "state"),
        [
            ("standby", "IDLE"),
            ("printing", "RUNNING"),
            ("paused", "PAUSE"),
            ("complete", "FINISH"),
            ("cancelled", "FAILED"),
            ("error", "FAILED"),
            ("", "unknown"),
            (None, "unknown"),
        ],
    )
    def test_normalize_state(self, raw, state):
        assert normalize_state(raw) == state

    @pytest.mark.parametrize(("percent", "level"), [(50, 1), (100, 2), (124, 3), (166, 4), (75, 1), (111, 2)])
    def test_speed_percent_to_level(self, percent, level):
        assert speed_percent_to_level(percent) == level

    def test_remaining_time_uses_the_slicer_estimate(self):
        assert remaining_minutes("RUNNING", print_duration=600, progress=0.1, estimated_time=3600) == 50

    def test_remaining_time_falls_back_to_progress(self):
        # 10 minutes for a quarter: 30 more.
        assert remaining_minutes("RUNNING", print_duration=600, progress=0.25, estimated_time=None) == 30

    def test_no_remaining_time_when_not_printing(self):
        assert remaining_minutes("IDLE", print_duration=600, progress=0.25, estimated_time=3600) == 0

    def test_the_gigas_light_is_its_caselight_pin(self):
        objects = fixture("printer_objects_list")["result"]["objects"]
        assert light_pin(objects) == "caselight"
        assert light_pin(["output_pin fan1", "output_pin beeper"]) is None
        assert light_pin(["output_pin LED_Strip_Light"]) == "LED_Strip_Light"

    def test_printer_id_from_the_mac_when_the_cpu_has_no_serial(self):
        info = fixture("machine_system_info")["result"]
        assert printer_id_from_system_info(info) == "KLIPPER-02005E00534A"

    def test_printer_id_prefers_a_cpu_serial(self):
        info = {"system_info": {"cpu_info": {"serial_number": "10000000abcdef12"}, "network": {}}}
        assert printer_id_from_system_info(info) == "KLIPPER-10000000ABCDEF12"

    def test_printer_id_falls_back_to_the_hostname(self):
        assert printer_id_from_system_info({"system_info": {}}, "giga") == "KLIPPER-GIGA"
        assert printer_id_from_system_info({}, None) is None

    @pytest.mark.parametrize(
        ("filename", "plate", "stored"),
        [
            ("Bracket.gcode.3mf", None, "Bracket.gcode"),
            ("/Bracket.3mf", None, "Bracket.gcode"),
            ("Bracket.3mf", 2, "Bracket_plate2.gcode"),
            ("Bracket.gcode", None, "Bracket.gcode"),
        ],
    )
    def test_remote_gcode_name(self, filename, plate, stored):
        assert remote_gcode_name(filename, plate) == stored

    @pytest.mark.parametrize(
        ("filename", "job"),
        [
            ("Bracket.gcode", "Bracket"),
            ("parts/Bracket_plate2.gcode", "Bracket"),
            ("Bracket", "Bracket"),
            (None, None),
            ("", None),
        ],
    )
    def test_subtask_name_matches_the_queue_upload(self, filename, job):
        assert subtask_name_for(filename) == job

    def test_plates_in_a_3mf(self, tmp_path):
        path = make_3mf(tmp_path / "a.3mf", {2: b"G28\n", 1: b"G28\n"})
        assert gcode_plates_in_3mf(path) == [1, 2]
        assert gcode_plates_in_3mf(tmp_path / "missing.3mf") == []


# --- HTTP ----------------------------------------------------------------------


class TestMoonraker:
    def test_an_address_without_a_port_tries_80_then_7125(self, moonraker):
        moonraker.ports_up = (7125,)
        assert Moonraker("192.0.2.72").base_url() == "http://192.0.2.72:7125"

    def test_a_port_in_the_address_is_the_only_one_tried(self, moonraker):
        moonraker.ports_up = (80, 7125)
        api = Moonraker("192.0.2.72:7125")
        assert api.base_url() == "http://192.0.2.72:7125"
        assert len(moonraker.calls) == 1

    def test_nothing_answering_raises(self, moonraker):
        moonraker.ports_up = ()
        with pytest.raises(MoonrakerError):
            Moonraker("192.0.2.72").base_url()

    def test_a_refused_api_key_raises_auth_error(self, moonraker):
        moonraker.routes[("GET", "/server/info")] = httpx.Response(401, json={"error": {"message": "Unauthorized"}})
        with pytest.raises(MoonrakerAuthError):
            Moonraker("192.0.2.72", api_key="wrong").base_url()

    def test_an_api_key_is_sent_as_a_header(self, moonraker):
        Moonraker("192.0.2.72", api_key="0123456789abcdef").get("/printer/info")
        assert all(c["headers"] == {"X-Api-Key": "0123456789abcdef"} for c in moonraker.calls)

    def test_no_api_key_sends_no_header(self, moonraker):
        Moonraker("192.0.2.72").get("/printer/info")
        assert all(c["headers"] == {} for c in moonraker.calls)

    def test_query_objects_names_fields(self, moonraker):
        status = Moonraker("192.0.2.72").query_objects({"webhooks": ["state"], "output_pin caselight": None})
        assert status["webhooks"]["state"] == "ready"
        call = moonraker.called("GET", "/printer/objects/query")[0]
        assert call["raw_query"] == "webhooks=state&output_pin%20caselight"

    def test_an_error_answer_raises(self, moonraker):
        moonraker.routes[("POST", "/printer/print/start")] = httpx.Response(
            400, json={"error": {"code": 400, "message": "File not found"}}
        )
        with pytest.raises(MoonrakerError, match="File not found"):
            Moonraker("192.0.2.72").post("/printer/print/start", params={"filename": "x.gcode"})

    def test_the_camera_falls_back_to_the_usual_paths(self, moonraker):
        # The Giga lists no webcams, but serves one behind nginx.
        assert Moonraker("192.0.2.72").camera_sources() == [
            CameraSource(
                stream_url="http://192.0.2.72:80/webcam/?action=stream",
                snapshot_url="http://192.0.2.72:80/webcam/?action=snapshot",
                id="webcam",
            )
        ]

    def test_a_listed_webcam_is_used(self, moonraker):
        moonraker.routes[("GET", "/server/webcams/list")] = {
            "result": {
                "webcams": [
                    {"name": "off", "enabled": False, "stream_url": "/off/"},
                    {"name": "cam", "stream_url": "/webcam2/?action=stream", "snapshot_url": ""},
                ]
            }
        }
        assert Moonraker("192.0.2.72").camera_source() == CameraSource(
            stream_url="http://192.0.2.72:80/webcam2/?action=stream", snapshot_url=None, id="cam", name="cam"
        )

    def test_every_listed_webcam_in_order(self, moonraker):
        moonraker.routes[("GET", "/server/webcams/list")] = {
            "result": {
                "webcams": [
                    {
                        "name": "Nozzle Cam",
                        "service": "mjpegstreamer-adaptive",
                        "stream_url": "/webcam/?action=stream",
                        "snapshot_url": "/webcam/?action=snapshot",
                        "rotation": 180,
                        "flip_horizontal": True,
                    },
                    # WebRTC: not a stream LayerPal reads, but its snapshot is.
                    {
                        "name": "Bed",
                        "service": "webrtc-camerastreamer",
                        "stream_url": "/webcam2/webrtc",
                        "snapshot_url": "/webcam2/?action=snapshot",
                    },
                    # A web page with no snapshot: nothing to show.
                    {"name": "Page", "service": "iframe", "stream_url": "http://192.0.2.9/view"},
                    # Another camera whose name makes the same id.
                    {"name": "nozzle-cam", "stream_url": "http://192.0.2.10:8080/stream", "rotation": 45},
                ]
            }
        }
        cameras = Moonraker("192.0.2.72").camera_sources()
        assert [(c.id, c.name) for c in cameras] == [
            ("nozzle-cam", "Nozzle Cam"),
            ("bed", "Bed"),
            ("nozzle-cam-2", "nozzle-cam"),
        ]
        nozzle, bed, other = cameras
        assert (nozzle.rotation, nozzle.flip_horizontal, nozzle.flip_vertical) == (180, True, False)
        assert bed.stream_url is None and bed.snapshot_url == "http://192.0.2.72:80/webcam2/?action=snapshot"
        # Absolute URLs are kept; a rotation that isn't a quarter turn is dropped.
        assert (other.stream_url, other.rotation) == ("http://192.0.2.10:8080/stream", 0)

    def test_an_unreachable_printer_has_no_cameras(self, monkeypatch):
        monkeypatch.setattr(Moonraker, "base_url", lambda self: (_ for _ in ()).throw(MoonrakerError("down")))
        assert Moonraker("192.0.2.72").camera_sources() == []
        assert Moonraker("192.0.2.72").camera_source() is None


class TestProbe:
    def test_the_giga_answers_with_an_id(self, moonraker):
        assert probe_klipper("192.0.2.72") == {
            "success": True,
            "state": "IDLE",
            "model": None,
            "reason": None,
            "serial_number": "KLIPPER-02005E00534A",
        }

    def test_nothing_there(self, moonraker):
        moonraker.ports_up = ()
        result = probe_klipper("192.0.2.72")
        assert result["success"] is False
        assert result["reason"] == "unreachable"

    def test_an_api_key_is_needed(self, moonraker):
        moonraker.routes[("GET", "/server/info")] = httpx.Response(401)
        assert probe_klipper("192.0.2.72")["reason"] == "unauthorized"

    def test_klipper_not_ready_still_finds_the_printer(self, moonraker):
        moonraker.routes[("GET", "/printer/info")] = httpx.Response(
            503, json={"error": {"message": "Klippy Host not connected"}}
        )
        result = probe_klipper("192.0.2.72")
        assert result["success"] is True
        assert result["state"] is None
        assert result["serial_number"] == "KLIPPER-02005E00534A"

    def test_a_shut_down_klipper_is_failed(self, moonraker):
        moonraker.routes[("GET", "/printer/objects/query")] = {
            "result": {"status": {"webhooks": {"state": "shutdown"}, "print_stats": {"state": "standby"}}}
        }
        assert probe_klipper("192.0.2.72")["state"] == "FAILED"


# --- Live status -------------------------------------------------------------------


class Recorder:
    def __init__(self) -> None:
        self.states: list[str] = []
        self.starts: list[dict] = []
        self.completes: list[dict] = []
        self.layers: list[int] = []
        self.progress: list[int] = []
        self.bed: list[float] = []


def make_client(recorder: Recorder | None = None, model: str | None = "Elegoo OrangeStorm Giga") -> KlipperLocalClient:
    rec = recorder or Recorder()
    return KlipperLocalClient(
        ip_address="192.0.2.72",
        serial_number="KLIPPER-02005E00534A",
        model=model,
        on_state_change=lambda state: rec.states.append(state.state),
        on_print_start=rec.starts.append,
        on_print_complete=rec.completes.append,
        on_layer_change=rec.layers.append,
        on_print_progress=rec.progress.append,
        on_bed_temp_update=rec.bed.append,
    )


def status_update(status: dict) -> str:
    return json.dumps({"jsonrpc": "2.0", "method": "notify_status_update", "params": [status, time.time()]})


class FakeSocket:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    def send(self, data: str) -> None:
        self.sent.append(json.loads(data))


def printing(filename: str = "Bracket.gcode", progress: float = 0.25, layer: int | None = 12) -> dict:
    return {
        "print_stats": {
            "state": "printing",
            "filename": filename,
            "print_duration": 600.0,
            "info": {"current_layer": layer, "total_layer": 80},
        },
        "display_status": {"progress": progress},
    }


class TestLiveStatus:
    def test_an_idle_giga(self, moonraker):
        client = make_client()
        client._discover_objects()
        client._poll_once()

        state = client.state
        assert state.connected is True
        assert state.state == "IDLE"
        assert state.temperatures["nozzle"] == pytest.approx(14.84, abs=5)
        assert state.temperatures["bed_target"] == 0
        assert state.chamber_light is False
        assert state.speed_level == 2
        assert state.firmware_version == "v0.11.0-303-g67499853-dirty"
        assert state.raw_data["vendor"] == "klipper"
        assert state.raw_data["ams"] == []
        assert state.raw_data["filament_detected"] is True

    def test_the_subscription_asks_for_the_gigas_light_and_sensor(self, moonraker):
        client = make_client()
        client._discover_objects()
        assert client._objects["output_pin caselight"] == ["value"]
        assert client._objects["filament_switch_sensor fila"] == ["filament_detected", "enabled"]
        # The toolhead's clock changes all the time; only homing and the active head are wanted.
        assert client._objects["toolhead"] == ["homed_axes", "extruder"]

    def test_the_recorded_socket_session_gives_an_idle_state(self):
        client = make_client()
        ws = FakeSocket()
        for message in fixture("websocket_idle"):
            client._handle_message(ws, json.dumps(message))
        assert client.state.connected is True
        assert client.state.state == "IDLE"
        assert client.state.temperatures["bed"] > 0

    def test_capabilities_wait_for_the_objects_list(self, moonraker):
        client = make_client(model="Some Voron")
        assert client.capabilities is None
        client._discover_objects()
        assert client.capabilities is not None
        assert client.capabilities.chamber_light is True  # it has a caselight pin

    def test_a_print_start_progress_and_completion(self):
        rec = Recorder()
        client = make_client(rec)
        ws = FakeSocket()
        client._handle_message(ws, status_update({"print_stats": {"state": "standby"}, "webhooks": {"state": "ready"}}))
        client._handle_message(ws, status_update(printing()))

        assert client.state.state == "RUNNING"
        assert client.state.subtask_name == "Bracket"
        assert client.state.layer_num == 12
        assert client.state.total_layers == 80
        assert client.state.remaining_time == 30
        assert len(rec.starts) == 1
        assert rec.starts[0]["filename"] == "Bracket.gcode"
        assert rec.starts[0]["subtask_name"] == "Bracket"
        assert rec.layers == [12]
        assert rec.progress == [25]

        client._handle_message(ws, status_update({"print_stats": {"state": "complete"}}))
        assert client.state.state == "FINISH"
        assert client.state.progress == 100
        assert [c["status"] for c in rec.completes] == ["completed"]
        assert rec.completes[0]["subtask_name"] == "Bracket"

    @pytest.mark.parametrize(("end", "status"), [("cancelled", "cancelled"), ("error", "failed")])
    def test_a_print_that_ends_early(self, end, status):
        rec = Recorder()
        client = make_client(rec)
        ws = FakeSocket()
        client._handle_message(ws, status_update({"print_stats": {"state": "standby"}}))
        client._handle_message(ws, status_update(printing()))
        client._handle_message(
            ws, status_update({"print_stats": {"state": end, "message": "Heater extruder not heating"}})
        )
        assert client.state.state == "FAILED"
        assert [c["status"] for c in rec.completes] == [status]
        if end == "error":
            assert client.state.hms_errors[0].description == "Heater extruder not heating"

    def test_connecting_mid_print_is_not_a_print_start(self):
        rec = Recorder()
        client = make_client(rec)
        client._handle_message(FakeSocket(), status_update(printing()))
        assert client.state.state == "RUNNING"
        assert rec.starts == []

    def test_a_pause_and_resume_are_not_a_new_print(self):
        rec = Recorder()
        client = make_client(rec)
        ws = FakeSocket()
        client._handle_message(ws, status_update({"print_stats": {"state": "standby"}}))
        client._handle_message(ws, status_update(printing()))
        client._handle_message(ws, status_update({"print_stats": {"state": "paused"}}))
        assert client.state.state == "PAUSE"
        client._handle_message(ws, status_update({"print_stats": {"state": "printing"}}))
        assert len(rec.starts) == 1
        assert rec.completes == []

    def test_a_klipper_shutdown_is_an_error(self):
        client = make_client()
        ws = FakeSocket()
        client._handle_message(ws, status_update({"print_stats": {"state": "standby"}}))
        client._handle_message(
            ws,
            status_update({"webhooks": {"state": "shutdown", "state_message": "MCU 'mcu' shutdown: Timer too close"}}),
        )
        assert client.state.state == "FAILED"
        assert client.state.hms_errors[0].code == "klipper_shutdown"
        assert "Timer too close" in client.state.hms_errors[0].description

    def test_klipper_going_away_and_coming_back(self, moonraker):
        client = make_client()
        ws = FakeSocket()
        client._handle_message(ws, status_update({"print_stats": {"state": "standby"}}))
        client._handle_message(ws, json.dumps({"jsonrpc": "2.0", "method": "notify_klippy_disconnected"}))
        assert client.state.connected is False

        client._handle_message(ws, json.dumps({"jsonrpc": "2.0", "method": "notify_klippy_ready"}))
        assert ws.sent[-1]["method"] == "printer.objects.subscribe"
        assert "output_pin caselight" in ws.sent[-1]["params"]["objects"]

    def test_the_subscribe_reply_replaces_the_status(self):
        client = make_client()
        reply = fixture("websocket_idle")[1]
        client._handle_message(FakeSocket(), json.dumps(reply))
        assert client.state.state == "IDLE"

    def test_bad_messages_are_ignored(self):
        client = make_client()
        client._handle_message(FakeSocket(), "not json")
        client._handle_message(FakeSocket(), json.dumps([1, 2]))
        assert client.state.state == "unknown"

    def test_layers_from_height_when_the_gcode_reports_none(self):
        client = make_client()
        client._metadata_file = "Bracket.gcode"
        client._metadata = {"layer_height": 0.3, "first_layer_height": 0.3, "object_height": 30.0}
        ws = FakeSocket()
        status = printing(layer=None)
        status["print_stats"]["info"] = {"current_layer": None, "total_layer": None}
        status["gcode_move"] = {"gcode_position": [10.0, 10.0, 3.0, 0.0]}
        client._handle_message(ws, status_update(status))
        assert client.state.layer_num == 10
        assert client.state.total_layers == 100

    def test_silence_makes_the_printer_stale(self):
        client = make_client()
        client._handle_message(FakeSocket(), status_update({"print_stats": {"state": "standby"}}))
        client._seen()
        assert client.check_staleness() is True
        client._last_seen = time.time() - klipper_local.STALE_AFTER_SECONDS - 1
        assert client.check_staleness() is False


# --- Actions ---------------------------------------------------------------------


class TestActions:
    def test_pause_resume_and_cancel(self, moonraker):
        for path in ("/printer/print/pause", "/printer/print/resume", "/printer/print/cancel"):
            moonraker.routes[("POST", path)] = ok()
        client = make_client()
        assert client.pause_print() and client.resume_print() and client.stop_print()
        assert [c["path"] for c in moonraker.calls if c["method"] == "POST"] == [
            "/printer/print/pause",
            "/printer/print/resume",
            "/printer/print/cancel",
        ]

    def test_a_refused_action_returns_false(self, moonraker):
        client = make_client()
        assert client.pause_print() is False

    @pytest.mark.parametrize(("heater", "script"), [("nozzle", "M104 S215"), ("bed", "M140 S60")])
    def test_temperatures_use_the_printers_own_gcode(self, moonraker, heater, script):
        moonraker.routes[("POST", "/printer/gcode/script")] = ok()
        assert make_client().set_temperature(heater, 215 if heater == "nozzle" else 60) is True
        assert moonraker.called("POST", "/printer/gcode/script")[0]["query"]["script"] == script

    def test_there_is_no_chamber_heater(self, moonraker):
        assert make_client().set_temperature("chamber", 40) is False
        assert moonraker.called("POST", "/printer/gcode/script") == []

    def test_the_light_is_the_caselight_pin(self, moonraker):
        moonraker.routes[("POST", "/printer/gcode/script")] = ok()
        client = make_client()
        assert client.set_chamber_light(True) is True
        assert (
            moonraker.called("POST", "/printer/gcode/script")[0]["query"]["script"] == "SET_PIN PIN=caselight VALUE=1"
        )
        assert client.state.chamber_light is True

    def test_no_light_pin_no_light(self, moonraker):
        moonraker.routes[("GET", "/printer/objects/list")] = {"result": {"objects": ["webhooks", "print_stats"]}}
        assert make_client(model="Some Voron").set_chamber_light(True) is False

    def test_speed_modes_are_feed_rates(self, moonraker):
        moonraker.routes[("POST", "/printer/gcode/script")] = ok()
        client = make_client()
        assert client.set_print_speed(3) is True
        assert moonraker.called("POST", "/printer/gcode/script")[0]["query"]["script"] == "M220 S124"
        assert client.set_print_speed(9) is False

    def test_starting_a_queued_3mf_starts_its_gcode(self, moonraker):
        moonraker.routes[("POST", "/printer/print/start")] = ok()
        moonraker.routes[("GET", "/server/files/gcodes/*")] = httpx.Response(404)
        assert make_client().start_print("Bracket.3mf", 1, ams_mapping=[0], bed_levelling=True) is True
        assert moonraker.called("POST", "/printer/print/start")[0]["query"]["filename"] == "Bracket.gcode"

    def test_starting_one_plate_of_several(self, moonraker):
        moonraker.routes[("POST", "/printer/print/start")] = ok()
        moonraker.routes[("GET", "/server/files/gcodes/*")] = lambda call: (
            httpx.Response(206, content=b"G") if call["path"].endswith("Bracket_plate2.gcode") else httpx.Response(404)
        )
        assert make_client().start_print("Bracket.3mf", plate_id=2) is True
        assert moonraker.called("POST", "/printer/print/start")[0]["query"]["filename"] == "Bracket_plate2.gcode"

    def test_starting_a_stored_gcode_file(self, moonraker):
        moonraker.routes[("POST", "/printer/print/start")] = ok()
        assert make_client().start_print("/parts/Bracket.gcode") is True
        assert moonraker.called("POST", "/printer/print/start")[0]["query"]["filename"] == "parts/Bracket.gcode"

    def test_a_shut_down_klipper_is_restarted_to_clear_its_error(self, moonraker):
        moonraker.routes[("POST", "/printer/firmware_restart")] = ok()
        client = make_client()
        client._status = {"webhooks": {"state": "shutdown", "state_message": "MCU 'mcu1' shutdown"}}
        assert client.clear_hms_errors() is True
        assert len(moonraker.called("POST", "/printer/firmware_restart")) == 1

    def test_a_ready_klipper_has_no_error_to_clear(self, moonraker):
        client = make_client()
        client._status = {"webhooks": {"state": "ready"}}
        assert client.clear_hms_errors() is True
        assert moonraker.called("POST", "/printer/firmware_restart") == []


# --- The Giga's hardware -------------------------------------------------------------


def discovered_client(moonraker, status: dict | None = None, state: str = "standby") -> KlipperLocalClient:
    """A Giga whose objects and printer.cfg have been read, with this status applied."""
    moonraker.routes[("POST", "/printer/gcode/script")] = ok()
    client = make_client()
    client._discover_objects()
    client._status = {
        "webhooks": {"state": "ready"},
        "print_stats": {"state": state, "filename": "Bracket.gcode" if state != "standby" else ""},
        **(status or {}),
    }
    client._apply()
    return client


def scripts(moonraker) -> list[str]:
    return [c["query"]["script"] for c in moonraker.called("POST", "/printer/gcode/script")]


class TestGigaHardware:
    def test_the_settings_are_read_once_on_connecting(self, moonraker):
        client = make_client()
        client._discover_objects()
        queries = [c["raw_query"] for c in moonraker.called("GET", "/printer/objects/query")]
        assert queries == ["configfile=settings"]
        assert client.hardware.heater("extruder").max_temp == 330.0
        assert client.hardware.fan("output_pin fan1").scale == 255.0

    def test_each_bed_zone_is_in_the_state(self, moonraker):
        client = discovered_client(
            moonraker,
            {
                "heater_bed": {"temperature": 21.0, "target": 0.0},
                "heater_generic heater_bed1": {"temperature": 59.4, "target": 60.0},
            },
        )
        zones = {
            h["id"]: (h["position"], h["temperature"], h["target"]) for h in client.state.heaters if h["kind"] == "bed"
        }
        assert zones["heater_generic heater_bed1"] == ("front_right", 59.4, 60.0)
        assert zones["heater_bed"] == ("front_left", 21.0, 0.0)
        assert len(zones) == 4
        assert client.state.temperatures["bed"] == 59.4
        assert client.state.temperatures["bed_target"] == 60.0

    def test_the_part_fan_is_fan1(self, moonraker):
        client = discovered_client(moonraker, {"output_pin fan1": {"value": 0.4}})
        assert client.state.cooling_fan_speed == 40
        part = [f for f in client.state.fans if f["kind"] == "part"]
        assert part == [
            {"id": "output_pin fan1", "kind": "part", "index": 0, "name": "fan1", "speed": 40, "settable": True}
        ]

    def test_the_filament_sensor(self, moonraker):
        client = discovered_client(
            moonraker, {"filament_switch_sensor fila": {"filament_detected": True, "enabled": True}}
        )
        assert client.state.filament_sensors == [
            {"id": "filament_switch_sensor fila", "name": "fila", "enabled": True, "detected": True}
        ]

    def test_capabilities_once_connected(self, moonraker):
        client = make_client()
        assert client.capabilities is None
        client._discover_objects()
        caps = client.capabilities
        assert caps.fan_control and caps.skip_objects and caps.motion and caps.machine_actions and caps.chamber_light
        assert not caps.chamber_temperature

    def test_one_zone_is_set_by_its_name(self, moonraker):
        client = discovered_client(moonraker)
        assert client.set_heater("heater_generic heater_bed2", 60) is True
        assert scripts(moonraker) == ["SET_HEATER_TEMPERATURE HEATER=heater_bed2 TARGET=60"]

    def test_an_unknown_heater_is_not_set(self, moonraker):
        client = discovered_client(moonraker)
        assert client.set_heater("extruder3", 200) is False
        assert scripts(moonraker) == []

    def test_the_whole_bed_is_every_zone(self, moonraker):
        client = discovered_client(moonraker)
        assert client.set_temperature("bed", 55) is True
        assert scripts(moonraker) == [
            "SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=55\n"
            "SET_HEATER_TEMPERATURE HEATER=heater_bed1 TARGET=55\n"
            "SET_HEATER_TEMPERATURE HEATER=heater_bed2 TARGET=55\n"
            "SET_HEATER_TEMPERATURE HEATER=heater_bed3 TARGET=55"
        ]

    def test_the_nozzle_still_goes_through_m104(self, moonraker):
        client = discovered_client(moonraker)
        assert client.set_temperature("nozzle", 215) is True
        assert scripts(moonraker) == ["M104 S215"]

    def test_fans(self, moonraker):
        client = discovered_client(moonraker)
        assert client.set_fan("part", 100) is True
        assert client.set_fan("output_pin fan1", 50) is True
        assert client.set_fan("heater_fan heater1fan", 50) is False
        assert scripts(moonraker) == ["SET_PIN PIN=fan1 VALUE=255", "SET_PIN PIN=fan1 VALUE=128"]

    def test_the_filament_sensor_switches(self, moonraker):
        client = discovered_client(moonraker)
        assert client.set_filament_sensor("filament_switch_sensor fila", False) is True
        assert client.set_filament_sensor("filament_switch_sensor other", False) is False
        assert scripts(moonraker) == ["SET_FILAMENT_SENSOR SENSOR=fila ENABLE=0"]

    def test_every_light(self, moonraker):
        moonraker.routes[("GET", "/printer/objects/list")] = {
            "result": {"objects": [*fixture("printer_objects_list")["result"]["objects"], "output_pin caselight1"]}
        }
        client = discovered_client(moonraker)
        assert client.set_chamber_light(False) is True
        assert scripts(moonraker) == ["SET_PIN PIN=caselight VALUE=0\nSET_PIN PIN=caselight1 VALUE=0"]


class TestSkippingObjects:
    EXCLUDE = {
        "exclude_object": {
            "objects": [
                {"name": "CUBE_ID_0_COPY_0", "center": [100.0, 100.0], "polygon": [[90, 90], [110, 110]]},
                {"name": "CUBE_ID_0_COPY_1", "center": [600.0, 200.0], "polygon": [[590, 190], [610, 210]]},
            ],
            "excluded_objects": [],
            "current_object": "CUBE_ID_0_COPY_0",
        }
    }

    def test_the_objects_of_a_running_print(self, moonraker):
        client = discovered_client(moonraker, self.EXCLUDE, state="printing")
        assert {oid: o["name"] for oid, o in client.state.printable_objects.items()} == {
            1: "CUBE_ID_0_COPY_0",
            2: "CUBE_ID_0_COPY_1",
        }
        assert client.state.printable_objects_bbox_all == [90.0, 90.0, 610.0, 210.0]

    def test_skipping_one(self, moonraker):
        client = discovered_client(moonraker, self.EXCLUDE, state="printing")
        assert client.skip_objects([2]) is True
        assert scripts(moonraker) == ["EXCLUDE_OBJECT NAME=CUBE_ID_0_COPY_1"]
        assert client.state.skipped_objects == [2]

    def test_an_unknown_object_is_not_skipped(self, moonraker):
        client = discovered_client(moonraker, self.EXCLUDE, state="printing")
        assert client.skip_objects([2, 7]) is False
        assert scripts(moonraker) == []

    def test_what_the_printer_excluded_shows_as_skipped(self, moonraker):
        status = {"exclude_object": {**self.EXCLUDE["exclude_object"], "excluded_objects": ["CUBE_ID_0_COPY_0"]}}
        client = discovered_client(moonraker, status, state="printing")
        assert client.state.skipped_objects == [1]

    def test_no_objects_once_the_print_is_over(self, moonraker):
        client = discovered_client(moonraker, self.EXCLUDE, state="printing")
        with client._lock:
            client._status["print_stats"] = {"state": "complete", "filename": "Bracket.gcode"}
        client._apply()
        assert client.state.printable_objects == {}
        assert client.state.skipped_objects == []


class TestMachineActions:
    def test_long_gcode_counts_as_started_when_still_running(self, moonraker):
        def slow(call):
            raise httpx.ReadTimeout("still homing")

        moonraker.routes[("POST", "/printer/gcode/script")] = slow
        client = make_client()
        assert client.send_gcode("G28") is True
        assert moonraker.called("POST", "/printer/gcode/script")[0]["timeout"] == klipper_local.GCODE_ACCEPT_SECONDS
        # Waiting for it (a temperature, say), the same silence is a failure.
        assert client.moonraker.run_gcode("M104 S200") is False

    def test_a_refusal_is_a_failure(self, moonraker):
        moonraker.routes[("POST", "/printer/gcode/script")] = httpx.Response(
            400, json={"error": {"code": 400, "message": "Must home axis first"}}
        )
        assert make_client().send_gcode("G1 Z5") is False

    def test_calibrations_run_without_waiting(self, moonraker):
        client = discovered_client(moonraker)
        assert client.run_machine_action("z_tilt") is True
        call = moonraker.called("POST", "/printer/gcode/script")[0]
        assert call["query"]["script"] == "Z_TILT_ADJUST"
        assert call["timeout"] == klipper_local.GCODE_ACCEPT_SECONDS

    def test_firmware_restart(self, moonraker):
        moonraker.routes[("POST", "/printer/firmware_restart")] = ok()
        client = discovered_client(moonraker)
        assert client.run_machine_action("firmware_restart") is True
        assert len(moonraker.called("POST", "/printer/firmware_restart")) == 1

    def test_nothing_runs_while_printing(self, moonraker):
        client = discovered_client(moonraker, state="printing")
        assert client.run_machine_action("bed_mesh") is False
        assert client.run_machine_action("no_such_action") is False
        assert scripts(moonraker) == []


# --- Files -------------------------------------------------------------------------


def upload_route(store: list[dict]):
    def handle(call: dict) -> httpx.Response:
        name, reader, _ = call["files"]["file"]
        store.append({"name": name, "data": call["data"], "content": reader.read()})
        return httpx.Response(201, json={"result": {"item": {"path": name, "root": "gcodes"}, "action": "create_file"}})

    return handle


def narrowed(gcode: bytes) -> tuple[bytes, int]:
    target = io.BytesIO()
    count = copy_gcode_narrowing_bed_zones(io.BytesIO(gcode), target)
    return target.getvalue(), count


# What OrcaSlicer writes for the Giga with the printable area limited to the
# front-right zone: the start G-code heats zone 1 only, then the second layer
# sets the bed temperature again without a zone.
ZONE_1_START = b"M140 S0\nM140 T1 S60\nG28\nM190 T1 S60\nM109 S220\n;LAYER_CHANGE\n"


class TestBedZones:
    def test_the_second_layers_bed_temperature_goes_to_the_zone_the_start_heated(self):
        out, count = narrowed(ZONE_1_START + b"M140 S60 ; set bed temperature\nG1 X1\n")
        assert out == ZONE_1_START + b"M140 T1 S60\nG1 X1\n"
        assert count == 1

    def test_every_zone_the_start_heated_gets_it(self):
        start = b"M140 T0 S60\nM140 T1 S60\nM140 T3 S60\nM140 T2 S60\n"
        out, _ = narrowed(start + b"M140 S65\n")
        assert out == start + b"M140 T0 S65\nM140 T1 S65\nM140 T3 S65\nM140 T2 S65\n"

    def test_a_wait_is_narrowed_too(self):
        out, _ = narrowed(b"M140 T1 S60\nM190 S60.5\n")
        assert out == b"M140 T1 S60\nM190 T1 S60.5\n"

    def test_turning_the_bed_off_still_turns_every_zone_off(self):
        gcode = ZONE_1_START + b"M140 S0 ; turn off bed\n"
        assert narrowed(gcode) == (gcode, 0)

    def test_a_zone_turned_off_is_left_off(self):
        out, _ = narrowed(b"M140 T1 S60\nM140 T2 S60\nM140 T2 S0\nM140 S55\n")
        assert out == b"M140 T1 S60\nM140 T2 S60\nM140 T2 S0\nM140 T1 S55\n"

    def test_a_file_that_names_no_zone_is_copied_unchanged(self):
        gcode = b"M140 S60\nM190 S60\nG28\nM140 S65 ; set bed temperature\nG1 X1\n"
        assert narrowed(gcode) == (gcode, 0)

    def test_a_plain_temperature_before_any_zone_is_left_alone(self):
        gcode = b"M140 S60\nM140 T1 S60\n"
        assert narrowed(gcode) == (gcode, 0)

    def test_windows_line_endings_are_kept(self):
        out, _ = narrowed(b"M140 T1 S60\r\nM140 S60\r\nG1 X1\r\n")
        assert out == b"M140 T1 S60\r\nM140 T1 S60\r\nG1 X1\r\n"

    def test_a_last_line_without_a_newline(self):
        out, _ = narrowed(b"M140 T1 S60\nM140 S60")
        assert out == b"M140 T1 S60\nM140 T1 S60\n"

    def test_other_bed_commands_are_left_alone(self):
        gcode = b"M140 T1 S60\nM140 S60 T2\nM1400 S60\n; M140 S60\n"
        assert narrowed(gcode) == (gcode, 0)

    def test_an_uploaded_3mf_is_narrowed(self, moonraker, tmp_path):
        uploads: list[dict] = []
        moonraker.routes[("POST", "/server/files/upload")] = upload_route(uploads)
        source = make_3mf(tmp_path / "cube.gcode.3mf", {1: ZONE_1_START + b"M140 S60 ; set bed temperature\n"})

        assert KlipperFiles("192.0.2.72").upload(source, "/cube.3mf") is True
        assert uploads[0]["content"] == ZONE_1_START + b"M140 T1 S60\n"

    def test_uploaded_plain_gcode_is_sent_as_it_is(self, moonraker, tmp_path):
        uploads: list[dict] = []
        moonraker.routes[("POST", "/server/files/upload")] = upload_route(uploads)
        gcode = ZONE_1_START + b"M140 S60 ; set bed temperature\n"
        source = tmp_path / "cube.gcode"
        source.write_bytes(gcode)

        assert KlipperFiles("192.0.2.72").upload(source, "/cube.gcode") is True
        assert uploads[0]["content"] == gcode


class TestFiles:
    def test_a_3mf_is_stored_as_its_gcode(self, moonraker, tmp_path):
        uploads: list[dict] = []
        moonraker.routes[("POST", "/server/files/upload")] = upload_route(uploads)
        source = make_3mf(tmp_path / "upload.3mf", {1: b"G28\nG1 X10\n"})
        progress: list[tuple[int, int]] = []

        assert KlipperFiles("192.0.2.72").upload(source, "/Bracket.3mf", lambda s, t: progress.append((s, t))) is True
        assert uploads == [
            {"name": "Bracket.gcode", "data": {"root": "gcodes", "print": "false"}, "content": b"G28\nG1 X10\n"}
        ]
        assert progress[-1] == (11, 11)

    def test_each_plate_of_a_multi_plate_3mf(self, moonraker, tmp_path):
        uploads: list[dict] = []
        moonraker.routes[("POST", "/server/files/upload")] = upload_route(uploads)
        source = make_3mf(tmp_path / "upload.3mf", {1: b"; one\n", 2: b"; two\n"})

        assert KlipperFiles("192.0.2.72").upload(source, "parts/Bracket.gcode.3mf") is True
        assert [(u["name"], u["data"].get("path"), u["content"]) for u in uploads] == [
            ("Bracket_plate1.gcode", "parts", b"; one\n"),
            ("Bracket_plate2.gcode", "parts", b"; two\n"),
        ]

    def test_plain_gcode_under_the_queues_3mf_name(self, moonraker, tmp_path):
        uploads: list[dict] = []
        moonraker.routes[("POST", "/server/files/upload")] = upload_route(uploads)
        source = tmp_path / "job.gcode"
        source.write_bytes(b"G28\n")

        assert KlipperFiles("192.0.2.72").upload(source, "/Bracket.3mf") is True
        assert uploads[0]["name"] == "Bracket.gcode"

    def test_an_unsliced_3mf_is_refused(self, moonraker, tmp_path):
        source = tmp_path / "model.3mf"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("3D/3dmodel.model", "<model/>")
        assert KlipperFiles("192.0.2.72").upload(source, "/model.3mf") is False
        assert moonraker.called("POST", "/server/files/upload") == []

    def test_a_refused_upload_fails(self, moonraker, tmp_path):
        moonraker.routes[("POST", "/server/files/upload")] = httpx.Response(
            413, json={"error": {"message": "File too large"}}
        )
        source = tmp_path / "job.gcode"
        source.write_bytes(b"G28\n")
        assert KlipperFiles("192.0.2.72").upload(source, "/job.gcode") is False

    def test_list_files(self, moonraker):
        entries = KlipperFiles("192.0.2.72").list_files("/")
        assert [e["name"] for e in entries] == [
            "EOGiga1_0.6_3DBenchy_PLA0.3_28m40s.gcode",
            "Bracket_x12_EOGiga1_0.6_PLA_0.3_1d15h37m.gcode",
        ]
        assert entries[0]["is_directory"] is False
        assert entries[0]["size"] == 1266500
        assert moonraker.called("GET", "/server/files/directory")[0]["query"]["path"] == "gcodes"

    def test_list_a_folder(self, moonraker):
        KlipperFiles("192.0.2.72").list_files("/parts/")
        assert moonraker.called("GET", "/server/files/directory")[0]["query"]["path"] == "gcodes/parts"

    def test_storage(self, moonraker):
        assert KlipperFiles("192.0.2.72").storage_info() == {"used_bytes": 5387440128, "free_bytes": 23867465728}

    def test_delete(self, moonraker):
        moonraker.routes[("DELETE", "/server/files/gcodes/parts/Bracket.gcode")] = ok({"item": {}})
        assert KlipperFiles("192.0.2.72").delete_file("/parts/Bracket.gcode") is True
        assert KlipperFiles("192.0.2.72").delete_file("/missing.gcode") is False
        assert KlipperFiles("192.0.2.72").delete_file("/") is False

    def test_download(self, moonraker):
        moonraker.routes[("GET", "/server/files/gcodes/*")] = httpx.Response(200, content=b"G28\n")
        assert KlipperFiles("192.0.2.72").download_file("/Bracket.gcode") == b"G28\n"

    def test_the_largest_thumbnail(self, moonraker):
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
        moonraker.routes[("GET", "/server/files/metadata")] = {
            "result": {
                "thumbnails": [
                    {"width": 32, "height": 32, "relative_path": ".thumbs/Bracket-32x32.png"},
                    {"width": 300, "height": 300, "relative_path": ".thumbs/Bracket-300x300.png"},
                ]
            }
        }
        moonraker.routes[("GET", "/server/files/gcodes/*")] = lambda call: (
            httpx.Response(200, content=png) if call["path"].endswith("300x300.png") else httpx.Response(404)
        )
        assert KlipperFiles("192.0.2.72").thumbnail("parts/Bracket.gcode") == (png, "image/png")
        assert moonraker.calls[-1]["path"] == "/server/files/gcodes/parts/.thumbs/Bracket-300x300.png"

    def test_no_thumbnail_in_an_orca_file(self, moonraker):
        # OrcaSlicer 2.5 files on the Giga: Moonraker found no thumbnails.
        assert KlipperFiles("192.0.2.72").thumbnail("EOGiga1_0.6_3DBenchy_PLA0.3_28m40s.gcode") is None


def test_progress_reader_reports_bytes_read():
    seen: list[tuple[int, int]] = []
    reader = klipper_local._ProgressReader(io.BytesIO(b"abcdef"), 6, lambda s, t: seen.append((s, t)))
    reader.read(4)
    reader.read(4)
    assert seen == [(4, 6), (6, 6)]
