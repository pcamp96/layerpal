"""Klipper printers through Moonraker, the API server that runs beside Klipper.

Written against the Elegoo OrangeStorm Giga: Klipper v0.11 and Moonraker
v0.7.1 (API 1.0.5) as Elegoo ships them, answering only through the nginx in
front of Fluidd on port 80. Only long-standing endpoints are used, so a newer
Moonraker install works too. See ``docs/klipper-moonraker.md``.

Status comes over Moonraker's WebSocket (JSON-RPC: ``server.connection.identify``
then ``printer.objects.subscribe``). While the socket is down the client polls
``/printer/objects/query`` and keeps trying to reconnect, backing off. Actions,
files and the camera use plain HTTP.

Moonraker prints plain G-code, not Bambu's ``.gcode.3mf``: an upload of a 3MF
takes the G-code out of it (``Metadata/plate_<n>.gcode``) and stores that.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import math
import re
import tempfile
import threading
import time
import zipfile
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any
from urllib.parse import quote, urlsplit

import httpx

from backend.app.services import klipper_hardware
from backend.app.services.bambu_mqtt import HMSError, PrinterState
from backend.app.services.klipper_hardware import KlipperHardware
from backend.app.services.klipper_models import profile_for
from backend.app.services.printer_drivers.base import CameraSource, PrinterCapabilities

logger = logging.getLogger(__name__)

# Moonraker behind a web front end (Fluidd, Mainsail) answers on 80; on its
# own it listens on 7125. An address without a port tries them in this order.
DEFAULT_PORTS = (80, 7125)
HTTP_TIMEOUT_SECONDS = 5.0
# While the WebSocket is down, status comes from polling at this interval.
POLL_INTERVAL_SECONDS = 5.0
# Reconnect backoff for the WebSocket, doubling from the first to the last.
RECONNECT_MIN_SECONDS = 2.0
RECONNECT_MAX_SECONDS = 60.0
# Moonraker sends something at least every second while connected (process
# stats, temperatures). This long without a word means the printer is gone.
STALE_AFTER_SECONDS = 30.0
# Ordinary updates (temperatures move several times a second) are passed on at
# most this often; a change of state, file or connection is passed on at once.
STATE_PUSH_INTERVAL_SECONDS = 1.0
# Uploads get this long plus the time at a slow floor rate for their size.
# Moonraker answers a G-code request when the G-code has finished. Homing or a
# bed mesh can take minutes, so commands started by hand are waited for this
# long: a refusal ("Must home axis first") comes back well within it, and a
# command still running after it carries on.
GCODE_ACCEPT_SECONDS = 4.0
# A print start is waited for longer, so that a refusal still fails it. One that
# takes longer still waits behind another command (``start_waiting``).
PRINT_START_TIMEOUT_SECONDS = 30.0
# The layer read from the head's height is that of the lowest of this many
# heights, so that a Z-hop isn't taken for a layer. Moonraker sends a height
# four times a second while printing, so a new layer shows after about 3 s.
LAYER_HEIGHT_SAMPLES = 12
UPLOAD_BASE_TIMEOUT_SECONDS = 60.0
UPLOAD_FLOOR_BYTES_PER_SECOND = 100_000

# Bambu's speed modes as M220 feed-rate percentages: the same percentages
# Bambu printers use for silent, standard, sport and ludicrous.
SPEED_MODE_TO_PERCENT = {1: 50, 2: 100, 3: 124, 4: 166}

# Fallback camera paths: crowsnest and mjpg-streamer behind the web front end.
# The Giga's camera works here while ``/server/webcams/list`` is empty.
DEFAULT_SNAPSHOT_PATH = "/webcam/?action=snapshot"
DEFAULT_STREAM_PATH = "/webcam/?action=stream"
DEFAULT_CAMERA_ID = "webcam"
# Moonraker webcam services whose stream_url isn't an MJPEG stream.
NON_MJPEG_WEBCAM_SERVICES = frozenset(
    {
        "hlsstream",
        "jmuxer-stream",
        "webrtc-camerastreamer",
        "webrtc-go2rtc",
        "webrtc-janus",
        "webrtc-mediamtx",
        "iframe",
    }
)

# Objects every Klipper printer has that the status is built from, with the
# fields wanted (None: all). Fields are named so that values that change on
# every tick (the toolhead's print time, say) don't flood the socket. The
# heaters, fans, lights and sensors a printer has are added to these (see
# ``klipper_hardware``).
BASE_OBJECTS: dict[str, list[str] | None] = {
    "webhooks": ["state", "state_message"],
    "print_stats": None,
    "display_status": ["progress", "message"],
    "virtual_sdcard": ["progress", "is_active", "file_path"],
    "heater_bed": ["temperature", "target"],
    "extruder": ["temperature", "target"],
    "toolhead": ["homed_axes", "extruder"],
    "gcode_move": ["speed_factor", "gcode_position"],
    "idle_timeout": ["state"],
    "pause_resume": ["is_paused"],
}
LIGHT_PIN_NAMES = klipper_hardware.LIGHT_PIN_NAMES
OPTIONAL_OBJECT_PREFIXES = klipper_hardware.FILAMENT_SENSOR_PREFIXES

THREE_MF_PLATE_GCODE = re.compile(r"^Metadata/plate_(\d+)\.gcode$")


class MoonrakerError(Exception):
    """Moonraker could not be reached or refused a request; ``status`` is its HTTP answer, if any."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class MoonrakerAuthError(MoonrakerError):
    """Moonraker wants an API key, or refused the one given."""


class MoonrakerStillRunning(MoonrakerError):
    """Moonraker took the request and has not answered yet: the G-code is still running."""


# --- Helpers ---------------------------------------------------------------


def split_address(address: str) -> tuple[str, int | None]:
    """``host``, ``host:port``, ``[v6]:port`` or a URL, as ``(host, port)``."""
    text = (address or "").strip()
    if "://" in text:
        text = text.split("://", 1)[1]
    text = text.split("/", 1)[0]
    if text.startswith("["):
        host, _, rest = text[1:].partition("]")
        port = rest[1:] if rest.startswith(":") else ""
        return host, int(port) if port.isdigit() else None
    if text.count(":") == 1:
        host, port = text.split(":", 1)
        return host, int(port) if port.isdigit() else None
    return text, None


def _url_host(host: str) -> str:
    return f"[{host}]" if ":" in host else host


def _number(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _int(value: Any, default: int = 0) -> int:
    return int(_number(value, float(default)))


def normalize_state(print_state: Any) -> str:
    """``print_stats.state`` as LayerPal's state."""
    raw = str(print_state or "").strip().lower()
    return {
        "standby": "IDLE",
        "printing": "RUNNING",
        "paused": "PAUSE",
        "complete": "FINISH",
        "cancelled": "FAILED",
        "error": "FAILED",
    }.get(raw, "unknown")


def speed_percent_to_level(percent: float) -> int:
    """An M220 percentage as the nearest of Bambu's four speed modes."""
    if percent <= 75:
        return 1
    if percent < 112:
        return 2
    if percent < 145:
        return 3
    return 4


def remaining_minutes(
    mapped_state: str,
    print_duration: float,
    progress: float,
    estimated_time: float | None,
) -> int:
    """Minutes left: the slicer's estimate when the file has one, else from progress.

    ``progress`` is 0 to 1. The slicer's estimate minus the time printed so far
    is what Fluidd shows as "slicer"; without one, the time printed divided by
    the progress is the whole job, as Fluidd's "file" estimate.
    """
    if mapped_state not in {"RUNNING", "PAUSE"}:
        return 0
    if estimated_time and estimated_time > 0:
        left = estimated_time - print_duration
        if left > 0:
            return max(1, math.ceil(left / 60))
    if 0.005 <= progress < 1 and print_duration > 0:
        left = print_duration / progress - print_duration
        return max(1, math.ceil(left / 60))
    return 0


def light_pin(objects: Iterable[str]) -> str | None:
    """The ``output_pin`` that drives the printer's light, from its objects list."""
    lights = klipper_hardware.discover(list(objects)).lights
    return lights[0].pin if lights else None


def printer_id_from_system_info(system_info: dict, hostname: str | None = None) -> str | None:
    """A stable id for a printer that reports no serial number.

    The CPU serial when the board has one, else the MAC address of its first
    network interface, else its hostname, as ``KLIPPER-...``. The Giga's CPU
    serial is blank and ``wlan0`` is its only interface with a MAC.
    """
    nested = system_info.get("system_info", system_info) if isinstance(system_info, dict) else None
    info: dict[str, Any] = nested if isinstance(nested, dict) else {}
    cpu_info = info.get("cpu_info")
    cpu: dict[str, Any] = cpu_info if isinstance(cpu_info, dict) else {}
    serial = re.sub(r"[^0-9A-Za-z]", "", str(cpu.get("serial_number") or ""))
    if serial.strip("0"):
        return f"KLIPPER-{serial.upper()}"[:50]
    network_info = info.get("network")
    network: dict[str, Any] = network_info if isinstance(network_info, dict) else {}
    for name in sorted(network):
        iface = network[name] if isinstance(network[name], dict) else {}
        mac = re.sub(r"[^0-9A-Fa-f]", "", str(iface.get("mac_address") or ""))
        if len(mac) == 12 and mac.strip("0"):
            return f"KLIPPER-{mac.upper()}"
    host = re.sub(r"[^0-9A-Za-z-]", "", str(hostname or ""))
    if host:
        return f"KLIPPER-{host.upper()}"[:50]
    return None


def remote_gcode_name(filename: str, plate_id: int | None = None) -> str:
    """The name a file is stored under on the printer.

    G-code keeps its name. A 3MF becomes ``<name>.gcode``, or
    ``<name>_plate<n>.gcode`` for one plate of several.
    """
    name = Path(str(filename or "")).name.strip() or "layerpal-print.gcode"
    lower = name.lower()
    if lower.endswith(".gcode.3mf"):
        stem = name[: -len(".gcode.3mf")]
    elif lower.endswith(".3mf"):
        stem = name[: -len(".3mf")]
    else:
        return name
    return f"{stem}.gcode" if plate_id is None else f"{stem}_plate{plate_id}.gcode"


# What a slicer writes into its G-code, for a Moonraker too old to read that
# slicer (the Giga's v0.7.1 doesn't know OrcaSlicer): the header's layer count
# and height, the config block's layer heights, the time estimate near the end.
GCODE_HEAD_BYTES = 16 * 1024
GCODE_TAIL_BYTES = 128 * 1024
_GCODE_METADATA = {
    "layer_count": re.compile(r"^; total layer number: (\d+)\s*$", re.M),
    "object_height": re.compile(r"^; max_z_height: ([\d.]+)", re.M),
    "layer_height": re.compile(r"^; layer_height = ([\d.]+)", re.M),
    "first_layer_height": re.compile(r"^; (?:initial_layer_print_height|first_layer_height) = ([\d.]+)", re.M),
    "estimated_time": re.compile(r"^; (?:estimated printing time \(normal mode\)|total estimated time) = (.+)$", re.M),
}
_DURATION_PART = re.compile(r"(\d+)\s*([dhms])")


def gcode_comment_metadata(head: str, tail: str) -> dict[str, float]:
    """Layer count, heights and time estimate from a G-code file's comments."""
    text = head + "\n" + tail
    found: dict[str, float] = {}
    for key, pattern in _GCODE_METADATA.items():
        match = pattern.search(text)
        if not match:
            continue
        if key == "estimated_time":
            seconds = sum(
                int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[unit]
                for n, unit in _DURATION_PART.findall(match.group(1))
            )
            if seconds:
                found[key] = float(seconds)
        else:
            value = _number(match.group(1))
            if value > 0:
                found[key] = value
    return found


def subtask_name_for(filename: str | None) -> str | None:
    """The job name LayerPal matches a running print to its queue item and archive by.

    The stored name without folder and extension, and without the ``_plate<n>``
    an upload of a multi-plate 3MF added: ``Foo_plate2.gcode`` is the job ``Foo``.
    """
    if not filename:
        return None
    stem = Path(filename).name
    if stem.lower().endswith(".gcode"):
        stem = stem[: -len(".gcode")]
    return re.sub(r"_plate\d+$", "", stem) or stem


def gcode_plates_in_3mf(path: Path) -> list[int]:
    """The plates a 3MF carries G-code for, in order."""
    try:
        with zipfile.ZipFile(path) as archive:
            plates = [int(m.group(1)) for n in archive.namelist() if (m := THREE_MF_PLATE_GCODE.match(n))]
    except (OSError, zipfile.BadZipFile):
        return []
    return sorted(plates)


# Elegoo's large printers (the OrangeStorm Giga) have a bed in zones. Their
# start G-code heats the zones under the part with "M140 T<zone> S<temp>"; a
# plain "M140 S<temp>" heats every zone. OrcaSlicer writes a plain one when the
# second layer starts, which would switch on zones nothing is printed on for
# the rest of the print.
_BED_ZONE_COMMAND = re.compile(rb"^(M140|M190)[ \t]+T(\d+)[ \t]+S(\d+(?:\.\d+)?)", re.IGNORECASE)
_BED_ALL_ZONES_COMMAND = re.compile(rb"^(M140|M190)[ \t]+S(\d+(?:\.\d+)?)[ \t]*(?:;[^\r\n]*)?(\r?\n)?$", re.IGNORECASE)


def copy_gcode_narrowing_bed_zones(source: IO[bytes], target: IO[bytes]) -> int:
    """Copy G-code, sending a plain bed temperature only to the zones the file heats.

    A file that never names a bed zone is copied unchanged. Once it heats
    zones by name, a later "M140 S<temp>" or "M190 S<temp>" above zero is
    written as one command per zone still heated. Returns how many commands
    were narrowed.
    """
    zones: list[bytes] = []
    narrowed = 0
    for line in source:
        if line[:4].upper() in (b"M140", b"M190"):
            zoned = _BED_ZONE_COMMAND.match(line)
            if zoned:
                zone = zoned.group(2)
                if float(zoned.group(3)) > 0:
                    if zone not in zones:
                        zones.append(zone)
                elif zone in zones:
                    zones.remove(zone)
            elif zones and (plain := _BED_ALL_ZONES_COMMAND.match(line)) and float(plain.group(2)) > 0:
                command, temperature = plain.group(1).upper(), plain.group(2)
                ending = plain.group(3) or b"\n"
                line = b"".join(b"%s T%s S%s%s" % (command, zone, temperature, ending) for zone in zones)
                narrowed += 1
        target.write(line)
    return narrowed


def extract_plate_gcode(path: Path, plate_id: int, destination: Path) -> bool:
    """Copy ``Metadata/plate_<plate_id>.gcode`` out of a 3MF into ``destination``.

    A plain bed temperature after the start G-code heated bed zones by name is
    narrowed to those zones (see ``copy_gcode_narrowing_bed_zones``).
    """
    try:
        with (
            zipfile.ZipFile(path) as archive,
            archive.open(f"Metadata/plate_{plate_id}.gcode") as source,
            destination.open("wb") as target,
        ):
            narrowed = copy_gcode_narrowing_bed_zones(source, target)
    except (OSError, KeyError, zipfile.BadZipFile) as exc:
        logger.warning("Could not take plate %s G-code out of %s: %s", plate_id, path.name, exc)
        return False
    if narrowed:
        logger.info(
            "Plate %s of %s: %d bed temperature command(s) sent only to the zones the file heats",
            plate_id,
            path.name,
            narrowed,
        )
    return True


def _deep_merge(target: dict, update: dict) -> None:
    for key, value in update.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_merge(target[key], value)
        else:
            target[key] = value


def _media_type(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return "application/octet-stream"


class UnsafePathError(ValueError):
    """A file path that could reach outside Moonraker's ``gcodes`` root."""


def _gcodes_path(remote_path: str) -> str:
    """A file browser path as a path under Moonraker's ``gcodes`` root.

    Raises ``UnsafePathError`` for a ``..`` segment or a backslash: httpx
    collapses ``..`` in a URL, so ``../config/printer.cfg`` would reach
    ``/server/files/config/printer.cfg``.
    """
    path = str(remote_path or "").strip().lstrip("/")
    if "\\" in path or ".." in path.split("/"):
        raise UnsafePathError(f"Path outside the gcodes folder: {remote_path!r}")
    return path


def _folder_of(path: str) -> str:
    """``path``'s folder with a trailing slash, or "" for the root."""
    folder, _, _ = path.rpartition("/")
    return f"{folder}/" if folder else ""


class _ProgressReader:
    """A file wrapper that reports how much of it httpx has read."""

    def __init__(self, handle: Any, total: int, callback: Callable[[int, int], None] | None) -> None:
        self._handle = handle
        self._total = total
        self._callback = callback
        self._sent = 0

    def read(self, size: int = -1) -> bytes:
        chunk = self._handle.read(size)
        self._sent += len(chunk)
        if self._callback:
            self._callback(min(self._sent, self._total), self._total)
        return chunk

    def fileno(self) -> int:
        return self._handle.fileno()

    def seek(self, offset: int, whence: int = 0) -> int:
        return self._handle.seek(offset, whence)

    def tell(self) -> int:
        return self._handle.tell()


# --- HTTP ------------------------------------------------------------------


class Moonraker:
    """Moonraker's HTTP API at one address. Blocking."""

    def __init__(self, address: str, api_key: str = "", timeout: float = HTTP_TIMEOUT_SECONDS) -> None:
        self.address = address
        self.host, self.port = split_address(address)
        self.api_key = (api_key or "").strip()
        self.timeout = timeout
        self._base_url: str | None = None

    @property
    def headers(self) -> dict[str, str]:
        return {"X-Api-Key": self.api_key} if self.api_key else {}

    def candidate_ports(self) -> tuple[int, ...]:
        return (self.port,) if self.port else DEFAULT_PORTS

    def base_url(self) -> str:
        """The URL Moonraker answers on, trying each port once until one does."""
        if self._base_url:
            return self._base_url
        auth_refused = False
        for port in self.candidate_ports():
            url = f"http://{_url_host(self.host)}:{port}"
            try:
                response = httpx.get(f"{url}/server/info", headers=self.headers, timeout=self.timeout)
            except httpx.HTTPError:
                continue
            if response.status_code in (401, 403):
                auth_refused = True
                continue
            if response.status_code == 200 and isinstance(_json(response), dict):
                self._base_url = url
                return url
        if auth_refused:
            raise MoonrakerAuthError(f"Moonraker at {self.address} refused the request (API key needed or wrong)")
        raise MoonrakerError(f"No Moonraker answered at {self.address} on port(s) {self.candidate_ports()}")

    def forget_base_url(self) -> None:
        self._base_url = None

    def websocket_url(self) -> str:
        return "ws" + self.base_url()[len("http") :] + "/websocket"

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> Any:
        """The ``result`` of a Moonraker call. Raises ``MoonrakerError``."""
        url = f"{self.base_url()}{path}"
        try:
            response = httpx.request(
                method, url, params=params, headers=self.headers, timeout=timeout or self.timeout, **kwargs
            )
        except httpx.ReadTimeout as exc:
            raise MoonrakerStillRunning(f"{method} {path} still running after {timeout or self.timeout} s") from exc
        except httpx.HTTPError as exc:
            self.forget_base_url()
            raise MoonrakerError(f"{method} {path} failed: {exc}") from exc
        if response.status_code in (401, 403):
            raise MoonrakerAuthError(f"{method} {path} refused ({response.status_code})", response.status_code)
        body = _json(response)
        if response.status_code >= 400:
            message = body.get("error", {}).get("message") if isinstance(body, dict) else None
            raise MoonrakerError(
                f"{method} {path} answered {response.status_code}: {message or response.text[:200]}",
                response.status_code,
            )
        if isinstance(body, dict) and "result" in body:
            return body["result"]
        return body

    def get(self, path: str, params: dict[str, Any] | None = None, timeout: float | None = None) -> Any:
        return self.request("GET", path, params=params, timeout=timeout)

    def post(self, path: str, params: dict[str, Any] | None = None, timeout: float | None = None) -> Any:
        return self.request("POST", path, params=params, timeout=timeout)

    def query_objects(self, objects: dict[str, list[str] | None]) -> dict[str, Any]:
        """``/printer/objects/query`` for these objects (and fields)."""
        parts = []
        for name, wanted in objects.items():
            part = quote(name)
            if wanted:
                part += "=" + ",".join(quote(f) for f in wanted)
            parts.append(part)
        result = self.get("/printer/objects/query?" + "&".join(parts))
        status = result.get("status") if isinstance(result, dict) else None
        return status if isinstance(status, dict) else {}

    def run_gcode(self, script: str, *, wait: bool = True) -> bool:
        """Run G-code. ``wait=False``: True once it is running, for G-code that may take minutes.

        Waiting, a command that hasn't finished in 30 seconds counts as failed.
        Not waiting, one still running after ``GCODE_ACCEPT_SECONDS`` counts as
        started; a refusal comes back sooner and still counts as failed.
        """
        try:
            self.post("/printer/gcode/script", params={"script": script}, timeout=30 if wait else GCODE_ACCEPT_SECONDS)
        except MoonrakerStillRunning:
            if not wait:
                return True
            logger.warning("Klipper G-code %r at %s did not finish in 30 s", script, self.address)
            return False
        except MoonrakerError as exc:
            logger.warning("Klipper G-code %r failed at %s: %s", script, self.address, exc)
            return False
        return True

    def file_range(self, name: str, byte_range: str) -> bytes:
        """``bytes=0-99`` or ``bytes=-100`` of a file under ``gcodes``; empty when it can't be read."""
        try:
            response = httpx.get(
                f"{self.base_url()}/server/files/gcodes/{quote(name)}",
                headers={**self.headers, "Range": byte_range},
                timeout=self.timeout,
            )
        except (httpx.HTTPError, MoonrakerError):
            return b""
        return response.content if response.status_code in (200, 206) else b""

    def modified_times(self, folder: str) -> dict[str, float]:
        """When each file in a folder under ``gcodes`` was last written, by name."""
        try:
            result = self.get("/server/files/directory", params={"path": f"gcodes/{folder}".rstrip("/")})
        except MoonrakerError:
            return {}
        files = result.get("files") if isinstance(result, dict) else None
        return {
            item["filename"]: _number(item.get("modified"), 0.0)
            for item in files or []
            if isinstance(item, dict) and isinstance(item.get("filename"), str)
        }

    def lacks_file(self, name: str) -> bool:
        """True when ``name``'s folder under ``gcodes`` is listed without it, or isn't there itself."""
        folder, _, filename = name.rpartition("/")
        try:
            result = self.get("/server/files/directory", params={"path": f"gcodes/{folder}".rstrip("/")})
        except MoonrakerError as exc:
            return exc.status in (400, 404)
        files = result.get("files") if isinstance(result, dict) else None
        if not isinstance(files, list):
            return False
        return not any(isinstance(item, dict) and item.get("filename") == filename for item in files)

    def camera_source(self) -> CameraSource | None:
        """The printer's main camera: the first webcam Moonraker lists, else the usual paths."""
        cameras = self.camera_sources()
        return cameras[0] if cameras else None

    def camera_sources(self) -> list[CameraSource]:
        """Every camera LayerPal can show, in Moonraker's order; the usual paths when it lists none.

        Moonraker lists the cameras set up in moonraker.conf (``[webcam <name>]``)
        or in Fluidd or Mainsail. LayerPal reads JPEG snapshots and MJPEG
        streams: a camera served another way (WebRTC, HLS, a web page) is
        shown through its snapshot URL, and left out when it has none.
        Empty when the printer can't be reached.
        """
        try:
            base = self.base_url()
        except MoonrakerError:
            return []
        try:
            result = self.get("/server/webcams/list")
            cams = result.get("webcams") if isinstance(result, dict) else None
        except MoonrakerError:
            cams = None
        sources: list[CameraSource] = []
        taken: set[str] = set()
        for cam in cams or []:
            if not isinstance(cam, dict) or cam.get("enabled") is False:
                continue
            service = str(cam.get("service") or "").lower()
            stream = None if service in NON_MJPEG_WEBCAM_SERVICES else _absolute_url(base, cam.get("stream_url"))
            snapshot = _absolute_url(base, cam.get("snapshot_url"))
            if not (stream or snapshot):
                continue
            name = str(cam.get("name") or "").strip()
            sources.append(
                CameraSource(
                    stream_url=stream,
                    snapshot_url=snapshot,
                    id=_unique_camera_id(name, taken),
                    name=name,
                    rotation=_rotation(cam.get("rotation")),
                    flip_horizontal=bool(cam.get("flip_horizontal")),
                    flip_vertical=bool(cam.get("flip_vertical")),
                )
            )
        if sources:
            return sources
        # The Giga lists none, but serves its camera here.
        return [
            CameraSource(
                stream_url=base + DEFAULT_STREAM_PATH,
                snapshot_url=base + DEFAULT_SNAPSHOT_PATH,
                id=DEFAULT_CAMERA_ID,
            )
        ]


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _unique_camera_id(name: str, taken: set[str]) -> str:
    """A URL-safe id from a camera's name, distinct from the ones already taken."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48] or "camera"
    camera_id, n = slug, 2
    while camera_id in taken:
        camera_id, n = f"{slug}-{n}", n + 1
    taken.add(camera_id)
    return camera_id


def _rotation(value: Any) -> int:
    """Moonraker's rotation as 0, 90, 180 or 270 degrees."""
    try:
        degrees = int(value or 0) % 360
    except (TypeError, ValueError):
        return 0
    return degrees if degrees in (0, 90, 180, 270) else 0


def _absolute_url(base: str, url: Any) -> str | None:
    """A webcam URL Moonraker lists, made absolute on ``base``.

    A full URL counts only on the printer's own host (any port): LayerPal
    fetches these, and must not be pointed at other machines by the
    printer's configuration.
    """
    text = str(url or "").strip()
    if not text:
        return None
    if text.startswith(("http://", "https://")):
        try:
            host = (urlsplit(text).hostname or "").lower()
        except ValueError:
            return None
        if host != (urlsplit(base).hostname or "").lower():
            logger.info("Klipper webcam URL %s is not on the printer (%s); left out", text, base)
            return None
        return text
    return base + (text if text.startswith("/") else "/" + text)


# --- The live client ---------------------------------------------------------


@dataclass
class _PrintStart:
    """A print start sent over the socket, which Moonraker answers once Klipper has run it."""

    request_id: int
    answered: threading.Event = field(default_factory=threading.Event)
    error: str | None = None


@dataclass
class KlipperPrinterState(PrinterState):
    """``PrinterState`` with the field the skip-objects card reads that it doesn't declare.

    The objects' bounding box (x0, y0, x1, y1 in mm): the printers routes read
    it with ``getattr`` and set it on Bambu's state from the archive.
    """

    printable_objects_bbox_all: list[float] | None = None


@dataclass
class KlipperLocalClient:
    """A Klipper printer through Moonraker, as a ``PrinterDriver``.

    ``ip_address`` is a host with an optional port. ``access_code`` is a
    Moonraker API key, or empty where the printer trusts the network (the
    Giga does).
    """

    # Its calls wait on the printer's HTTP answer: async code uses printer_drivers.call_driver.
    blocking_io = True

    ip_address: str
    serial_number: str
    access_code: str = ""
    model: str | None = None
    on_state_change: Callable[[PrinterState], None] | None = None
    on_print_start: Callable[[dict], None] | None = None
    on_print_complete: Callable[[dict], None] | None = None
    on_layer_change: Callable[[int], None] | None = None
    on_print_progress: Callable[[int], None] | None = None
    on_bed_temp_update: Callable[[float], None] | None = None
    state: PrinterState = field(init=False)
    # The same object as ``state``, typed with the field it adds.
    _state: KlipperPrinterState = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._state = KlipperPrinterState(connected=False, state="unknown")
        self.state = self._state
        self.logging_enabled = False
        self.moonraker = Moonraker(self.ip_address, self.access_code)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        # ``_lock`` guards ``_status`` and is only held for a moment. ``_update_lock``
        # is held for a whole update, from the answer or message to the events it
        # raises, HTTP requests included: the socket thread and a status refresh
        # would otherwise both see a print end. Never wait for it on the event loop.
        self._lock = threading.RLock()
        self._update_lock = threading.RLock()
        self._status: dict[str, dict[str, Any]] = {}
        self._objects: dict[str, list[str] | None] = dict(BASE_OBJECTS)
        self._hardware = KlipperHardware()
        self._objects_known = False
        self._klipper_version: str = ""
        self._metadata: dict[str, Any] = {}
        self._metadata_file: str | None = None
        self._has_seen_state = False
        self._last_seen = 0.0
        self._last_push = 0.0
        self._dirty = False
        self._last_progress_int = -1
        self._last_layer = 0
        self._layer_heights: deque[float] = deque(maxlen=LAYER_HEIGHT_SAMPLES)
        self._layer_filament = 0.0
        self._last_bed_temp: float | None = None
        self._camera_checked = False
        self._ws: Any = None
        self._request_ids = itertools.count(100)  # 1 and 2 are the session's own
        self._start: _PrintStart | None = None
        # Moonraker's refusal of the last print start. The queue's start check
        # reads it, as it does Bambu's.
        self.last_start_refusal: tuple[str, str | None] | None = None

    @property
    def start_waiting(self) -> bool:
        """A print start was sent and Klipper has yet to run it.

        It runs one command at a time, so a start waits for a bed mesh or a heat
        soak to finish, and then prints. The queue doesn't send the job again
        meanwhile.
        """
        start = self._start
        return start is not None and not start.answered.is_set()

    @property
    def capabilities(self) -> PrinterCapabilities | None:
        """What this printer can do, once its objects list has been read."""
        if not self._objects_known:
            return None
        from backend.app.services.printer_drivers.klipper import capabilities

        return capabilities(self.model, hardware=self._hardware)

    @property
    def hardware(self) -> KlipperHardware:
        """What the printer has, as read when it connected."""
        return self._hardware

    @property
    def _light_pin(self) -> str | None:
        return self._hardware.lights[0].pin if self._hardware.lights else None

    # PrinterDriver ---------------------------------------------------------

    def connect(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name=f"klipper-{self.serial_number}", daemon=True)
        self._thread.start()

    def disconnect(self, timeout: float = 0) -> None:
        self._stop_event.set()
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception:  # noqa: BLE001 - closing a socket that may already be gone
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout or 2.0)
        self.state.connected = False

    def check_staleness(self) -> bool:
        if self.state.connected and self._last_seen and time.time() - self._last_seen > STALE_AFTER_SECONDS:
            self.state.connected = False
        return self.state.connected

    def request_status_update(self) -> bool:
        try:
            self._poll_once()
        except MoonrakerError as exc:
            logger.debug("Klipper status request failed for %s: %s", self.ip_address, exc)
            return False
        return True

    def start_print(self, *args: Any, **kwargs: Any) -> bool:
        """Start a stored file. A 3MF name means the G-code an upload took out of it."""
        filename = str(args[0] if args else kwargs.get("filename") or "")
        plate_id = _int(args[1] if len(args) > 1 else kwargs.get("plate_id"), 1) or 1
        try:
            name = self._stored_name(filename, plate_id)
        except UnsafePathError as exc:
            logger.warning("Klipper print start refused at %s: %s", self.ip_address, exc)
            return False
        self.last_start_refusal = None
        start = self._send_start(name)
        if start is None:
            return self._post_action(
                "/printer/print/start", params={"filename": name}, timeout=PRINT_START_TIMEOUT_SECONDS
            )
        if not start.answered.wait(PRINT_START_TIMEOUT_SECONDS):
            logger.info("Klipper start of %s at %s waits behind another command", name, self.ip_address)
            return True
        return start.error is None

    def _send_start(self, name: str) -> _PrintStart | None:
        """Send a start over the socket; None without one.

        Over HTTP the answer is lost once a proxy gives up on it: the Giga's
        nginx does after a minute, and a bed mesh takes longer.
        """
        ws = self._ws
        if ws is None:
            return None
        start = _PrintStart(next(self._request_ids))
        self._start = start
        try:
            self._send(ws, "printer.print.start", {"filename": name}, start.request_id)
        except Exception as exc:  # noqa: BLE001 - the socket went away before it was sent
            logger.debug("Klipper start at %s not sent over the socket: %s", self.ip_address, exc)
            self._start = None
            return None
        return start

    def _start_answered(self, start: _PrintStart, error: Any) -> None:
        if error:
            start.error = str(error.get("message") if isinstance(error, dict) else error)
            self.last_start_refusal = ("error", start.error)
            logger.warning("Klipper print start refused at %s: %s", self.ip_address, start.error)
        start.answered.set()

    def stop_print(self) -> bool:
        return self._post_action("/printer/print/cancel")

    def pause_print(self) -> bool:
        return self._post_action("/printer/print/pause")

    def resume_print(self) -> bool:
        return self._post_action("/printer/print/resume")

    def set_chamber_light(self, on: bool) -> bool:
        """Every light the printer has: one per print head on the Giga."""
        if not self._hardware.lights:
            self._discover_objects()
        if not self._hardware.lights:
            logger.warning("Klipper printer at %s has no light pin", self.ip_address)
            return False
        script = "\n".join(klipper_hardware.light_command(light, on) for light in self._hardware.lights)
        ok = self.moonraker.run_gcode(script)
        if ok:
            self.state.chamber_light = on
        return ok

    def set_print_speed(self, mode: int) -> bool:
        percent = SPEED_MODE_TO_PERCENT.get(mode)
        if percent is None:
            logger.warning("Invalid print speed mode for Klipper printer %s: %s", self.ip_address, mode)
            return False
        ok = self.moonraker.run_gcode(f"M220 S{percent}")
        if ok:
            self.state.speed_level = mode
        return ok

    def set_temperature(self, heater: str, target: int) -> bool:
        """The nozzle, the whole bed or the chamber.

        The nozzle and a one-piece bed through M104 and M140, which a
        printer's own macros may extend. A bed in zones gets every zone by
        name; the chamber is its first heater (a chamber sensor can't be set).
        """
        target = int(target)
        if heater == "nozzle":
            script = f"M104 S{target}"
        elif heater == "bed":
            zones = self._hardware.of_kind(klipper_hardware.BED)
            if len(zones) > 1:
                script = "\n".join(klipper_hardware.heater_command(zone, target) for zone in zones)
            else:
                script = f"M140 S{target}"
        elif heater == "chamber" and (
            chamber := next((h for h in self._hardware.of_kind(klipper_hardware.CHAMBER) if h.settable), None)
        ):
            script = klipper_hardware.heater_command(chamber, target)
        else:
            logger.warning("Klipper printer %s has no %s heater LayerPal can set", self.ip_address, heater)
            return False
        return self.moonraker.run_gcode(script)

    def set_heater(self, heater_id: str, target: int) -> bool:
        """One heater by its id in ``state.heaters``: a print head, a bed zone."""
        heater = self._hardware.heater(heater_id)
        if heater is None or not heater.settable:
            logger.warning("Klipper printer %s has no heater %r to set", self.ip_address, heater_id)
            return False
        return self.moonraker.run_gcode(klipper_hardware.heater_command(heater, target))

    def set_fan(self, fan_id: str, percent: int) -> bool:
        """A fan by its id in ``state.fans``, or ``part`` for print head 1's part-cooling fan."""
        fan = self._hardware.fan(fan_id) if fan_id != "part" else self._part_fan()
        command = klipper_hardware.fan_command(fan, percent) if fan else None
        if command is None:
            logger.warning("Klipper printer %s has no fan %r to set", self.ip_address, fan_id)
            return False
        return self.moonraker.run_gcode(command)

    def set_filament_sensor(self, sensor_id: str, enabled: bool) -> bool:
        if sensor_id not in self._hardware.filament_sensors:
            return False
        return self.moonraker.run_gcode(klipper_hardware.filament_sensor_command(sensor_id, enabled))

    def send_gcode(self, gcode: str) -> bool:
        """Run G-code given by hand (homing, jogging): True once it runs. Blocking."""
        return self.moonraker.run_gcode(gcode, wait=False)

    def skip_objects(self, object_ids: list[int]) -> bool:
        """Leave objects of the running print out (Klipper's EXCLUDE_OBJECT)."""
        names = [
            self.state.printable_objects[oid]["name"]
            for oid in object_ids
            if isinstance(self.state.printable_objects.get(oid), dict)
        ]
        if not names or len(names) != len(object_ids):
            return False
        ok = self.moonraker.run_gcode("\n".join(klipper_hardware.exclude_object_command(n) for n in names))
        if ok:
            self.state.skipped_objects = sorted(set(self.state.skipped_objects) | set(object_ids))
        return ok

    def clear_hms_errors(self) -> bool:
        """Restart a shut-down Klipper (FIRMWARE_RESTART); a print error clears with the next print."""
        klippy_state = str(self._status.get("webhooks", {}).get("state") or "").lower()
        if klippy_state in ("shutdown", "error"):
            return self._post_action("/printer/firmware_restart")
        return True

    def machine_actions(self) -> list[dict]:
        with self._lock:
            status = json.loads(json.dumps(self._status))
        return klipper_hardware.machine_actions(self._hardware, status, self.state.state)

    def run_machine_action(self, action_id: str) -> bool:
        action = next((a for a in self.machine_actions() if a["id"] == action_id), None)
        if action is None or not action["available"]:
            logger.warning("Klipper action %r not available on %s", action_id, self.ip_address)
            return False
        if action_id == "firmware_restart":
            return self._post_action("/printer/firmware_restart")
        return self.moonraker.run_gcode(action["gcode"], wait=False)

    def _part_fan(self) -> klipper_hardware.Fan | None:
        return next(
            (f for f in self._hardware.fans if f.kind == klipper_hardware.PART and f.settable),
            None,
        )

    def mark_power_off(self) -> bool:
        if not self.state.connected:
            return False
        self.state.connected = False
        self.state.state = "unknown"
        return True

    def begin_upload(self) -> None:
        """Uploads go over HTTP beside the WebSocket, so nothing goes quiet."""

    def end_upload(self) -> None:
        """See ``begin_upload``."""

    def enable_logging(self, enabled: bool = True) -> None:
        self.logging_enabled = enabled

    def get_logs(self) -> list:
        return []

    def clear_logs(self) -> None:
        return None

    # Connection loop --------------------------------------------------------

    def _run(self) -> None:
        backoff = RECONNECT_MIN_SECONDS
        while not self._stop_event.is_set():
            try:
                self._discover_objects()
                self._poll_once()
                self._check_camera()
                self._websocket_session()
                backoff = RECONNECT_MIN_SECONDS  # the session ran; start the backoff over
            except MoonrakerError as exc:
                logger.debug("Klipper printer %s unreachable: %s", self.ip_address, exc)
            except Exception:  # noqa: BLE001 - one bad message must not end the connection thread
                logger.exception("Klipper connection to %s failed", self.ip_address)
            if self._stop_event.is_set():
                break
            # Socket down: poll until it is time to try again.
            deadline = time.time() + backoff
            while not self._stop_event.is_set() and time.time() < deadline:
                try:
                    self._poll_once()
                except MoonrakerError:
                    self.check_staleness()
                    self._push(force=True)
                except Exception:  # noqa: BLE001
                    logger.exception("Klipper status poll of %s failed", self.ip_address)
                self._stop_event.wait(min(POLL_INTERVAL_SECONDS, max(0.0, deadline - time.time())))
            backoff = min(backoff * 2, RECONNECT_MAX_SECONDS)

    def _discover_objects(self) -> None:
        """What this printer has (see ``klipper_hardware``) and its Klipper version."""
        result = self.moonraker.get("/printer/objects/list")
        objects = result.get("objects", []) if isinstance(result, dict) else []
        settings: dict[str, Any] = {}
        if "configfile" in objects:
            try:
                config = self.moonraker.query_objects({"configfile": ["settings"]}).get("configfile", {})
                settings = config.get("settings") if isinstance(config.get("settings"), dict) else {}
            except MoonrakerError as exc:
                logger.debug("Klipper settings of %s not read: %s", self.ip_address, exc)
        self._hardware = klipper_hardware.discover(objects, settings, profile_for(self.model))
        wanted = dict(BASE_OBJECTS)
        wanted.update(self._hardware.status_objects())
        self._objects = {name: fields for name, fields in wanted.items() if name in objects or name == "webhooks"}
        self._objects_known = True
        try:
            info = self.moonraker.get("/printer/info")
            self._klipper_version = str(info.get("software_version") or "") if isinstance(info, dict) else ""
        except MoonrakerError:
            pass

    def _poll_once(self) -> None:
        # Asked for under the lock too: a socket message handled while this waits
        # for its answer would be newer than the answer, and be overwritten by it.
        with self._update_lock:
            status = self.moonraker.query_objects(self._objects)
            with self._lock:
                self._status = {name: dict(value) for name, value in status.items() if isinstance(value, dict)}
            self._seen()
            self._apply(force_push=True)

    def _check_camera(self) -> None:
        if self._camera_checked:
            return
        self._camera_checked = True
        source = self.moonraker.camera_source()
        url = source.snapshot_url if source else None
        if not url:
            self.state.ipcam = bool(source and source.stream_url)
            return
        # Moonraker's API key goes to Moonraker only, not to a camera on another port.
        try:
            on_moonraker = url.startswith(self.moonraker.base_url() + "/")
        except MoonrakerError:
            on_moonraker = False
        headers = self.moonraker.headers if on_moonraker else {}
        try:
            response = httpx.get(url, headers=headers, timeout=HTTP_TIMEOUT_SECONDS)
            self.state.ipcam = response.status_code == 200 and response.content.startswith(b"\xff\xd8")
        except httpx.HTTPError:
            self.state.ipcam = False

    def _websocket_session(self) -> None:
        from websockets.sync.client import connect as ws_connect

        url = self.moonraker.websocket_url()
        with ws_connect(
            url,
            additional_headers=self.moonraker.headers or None,
            open_timeout=HTTP_TIMEOUT_SECONDS,
            close_timeout=1,
            max_size=None,
        ) as ws:
            self._ws = ws
            try:
                self._send(ws, "server.connection.identify", self._identity(), 1)
                self._send(ws, "printer.objects.subscribe", {"objects": self._objects}, 2)
                while not self._stop_event.is_set():
                    try:
                        raw = ws.recv(timeout=1.0)
                    except TimeoutError:
                        raw = None
                    if raw is not None:
                        self._seen()
                        self._handle_message(ws, raw)
                    if self._dirty and time.time() - self._last_push >= STATE_PUSH_INTERVAL_SECONDS:
                        self._push(force=True)
                    # Klipper restarting is not the socket going away: Moonraker
                    # stays and says when Klipper is ready. Only silence ends it.
                    if time.time() - self._last_seen > STALE_AFTER_SECONDS:
                        self.check_staleness()
                        self._push(force=True)
                        return
            finally:
                self._ws = None
                if self._start is not None:
                    # Its answer went with the socket. The queue is back to
                    # watching for the print itself.
                    self._start.answered.set()

    @staticmethod
    def _identity() -> dict[str, str]:
        return {
            "client_name": "LayerPal",
            "version": "1.0",
            "type": "agent",
            "url": "https://github.com/pcamp96/layerpal",
        }

    @staticmethod
    def _send(ws: Any, method: str, params: dict, request_id: int) -> None:
        ws.send(json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": request_id}))

    def _handle_message(self, ws: Any, raw: str | bytes) -> None:
        try:
            message = json.loads(raw)
        except (TypeError, ValueError):
            return
        if not isinstance(message, dict):
            return
        method = message.get("method")
        start = self._start
        if start is not None and message.get("id") == start.request_id:
            self._start_answered(start, message.get("error"))
        elif method == "notify_status_update":
            params = message.get("params") or []
            if params and isinstance(params[0], dict):
                with self._update_lock:
                    with self._lock:
                        _deep_merge(self._status, params[0])
                    self._apply()
        elif method == "notify_klippy_ready":
            # Klipper restarted: its subscriptions went with it.
            self._discover_objects()
            self._send(ws, "printer.objects.subscribe", {"objects": self._objects}, 2)
        elif method in ("notify_klippy_disconnected", "notify_klippy_shutdown"):
            with self._update_lock:
                with self._lock:
                    self._status.setdefault("webhooks", {})["state"] = (
                        "shutdown" if method == "notify_klippy_shutdown" else "disconnected"
                    )
                self._apply(force_push=True)
        elif message.get("id") == 2 and isinstance(message.get("result"), dict):
            status = message["result"].get("status")
            if isinstance(status, dict):
                with self._update_lock:
                    with self._lock:
                        self._status = {name: dict(value) for name, value in status.items() if isinstance(value, dict)}
                    self._apply(force_push=True)
        elif message.get("id") == 2 and "error" in message:
            logger.info("Klipper subscription at %s refused: %s", self.ip_address, message["error"])

    def _seen(self) -> None:
        self._last_seen = time.time()

    # Status -----------------------------------------------------------------

    def _apply(self, force_push: bool = False) -> None:
        """Turn the merged Moonraker status into ``PrinterState`` and raise events.

        Called with ``_update_lock`` held.
        """
        with self._lock:
            status = json.loads(json.dumps(self._status))
        webhooks = status.get("webhooks", {})
        print_stats = status.get("print_stats", {})
        sdcard = status.get("virtual_sdcard", {})
        display = status.get("display_status", {})
        klippy_state = str(webhooks.get("state") or "ready").lower()

        previous_state = self.state.state
        previous_connected = self.state.connected
        previous_file = self.state.gcode_file

        mapped = normalize_state(print_stats.get("state"))
        connected = klippy_state not in ("startup", "disconnected")
        if klippy_state in ("shutdown", "error"):
            mapped = "FAILED"
            self.state.hms_errors = [
                HMSError(
                    code=f"klipper_{klippy_state}",
                    attr=0,
                    module=0,
                    severity=1,
                    description=str(webhooks.get("state_message") or f"Klipper {klippy_state}").strip(),
                )
            ]
        elif mapped == "FAILED" and str(print_stats.get("state")).lower() == "error":
            self.state.hms_errors = [
                HMSError(
                    code="klipper_print_error",
                    attr=0,
                    module=0,
                    severity=1,
                    description=str(print_stats.get("message") or "Print error").strip(),
                )
            ]
        else:
            self.state.hms_errors = []

        if mapped == "IDLE" and previous_state in {"RUNNING", "PAUSE"} and connected and self._has_seen_state:
            # Straight back to standby: the end state never reached the socket
            # (the Giga's CANCEL_PRINT resets the file at once), so it comes
            # from Moonraker's job history, and this update stands for it.
            print_stats = {**print_stats, "state": self._last_job_state()}
            mapped = normalize_state(print_stats["state"])

        filename = str(print_stats.get("filename") or "") or None
        if filename is None and mapped in {"FINISH", "FAILED"}:
            filename = previous_file
        if filename and filename != self._metadata_file:
            self._load_metadata(filename)
        if mapped not in {"RUNNING", "PAUSE"} or filename != previous_file:
            self._layer_heights.clear()
            self._layer_filament = 0.0

        progress = _number(display.get("progress"), 0.0) or _number(sdcard.get("progress"), 0.0)
        if mapped == "FINISH":
            progress = 1.0
        print_duration = _number(print_stats.get("print_duration"), 0.0)
        estimated = _number(self._metadata.get("estimated_time"), 0.0) or None

        raw_info = print_stats.get("info")
        info = raw_info if isinstance(raw_info, dict) else {}
        layer = _int(info.get("current_layer"), 0)
        total_layers = _int(info.get("total_layer"), 0) or _int(self._metadata.get("layer_count"), 0)
        if not layer and mapped == "RUNNING":
            layer = self._layer_from_height(status)
        elif not layer and mapped == "PAUSE":
            # Paused, the head is parked: the layer is the one it left.
            layer = self._last_layer
        if not total_layers:
            total_layers = self._total_layers_from_metadata()
        if total_layers:
            # The end G-code lifts the head above the last layer.
            layer = min(layer, total_layers)

        temperatures = self._temperatures(status)
        bed_temp = _number(temperatures.get("bed"))

        self.state.connected = connected
        self.state.state = mapped if connected else "unknown"
        self.state.gcode_file = filename
        self.state.current_print = filename
        self.state.subtask_name = subtask_name_for(filename)
        self.state.progress = round(progress * 100, 1)
        self.state.remaining_time = remaining_minutes(mapped, print_duration, progress, estimated)
        self.state.layer_num = layer
        self.state.total_layers = total_layers
        self.state.temperatures = temperatures
        hardware = self._hardware
        self.state.heaters = klipper_hardware.heater_status(hardware, status)
        self.state.fans = klipper_hardware.fan_status(hardware, status)
        self.state.filament_sensors = klipper_hardware.filament_sensor_status(hardware, status)
        speed_factor = _number(status.get("gcode_move", {}).get("speed_factor"), 1.0)
        self.state.speed_level = speed_percent_to_level(speed_factor * 100)
        if hardware.lights:
            self.state.chamber_light = any(
                _number(status.get(light.object, {}).get("value")) > 0 for light in hardware.lights
            )
        part_fan = next((f for f in self.state.fans if f["kind"] == klipper_hardware.PART), None)
        self.state.cooling_fan_speed = part_fan["speed"] if part_fan else None
        if hardware.can_exclude_objects:
            self._apply_objects(status, mapped)
        self.state.firmware_version = self._klipper_version or None
        self.state.sdcard = True
        self.state.raw_data = {
            "device_model": self.model or "Klipper",
            "vendor": "klipper",
            "klipper_state": klippy_state,
            "klipper_state_message": webhooks.get("state_message"),
            "print_stats_state": print_stats.get("state"),
            "print_message": print_stats.get("message"),
            "print_duration_seconds": int(print_duration),
            "total_duration_seconds": int(_number(print_stats.get("total_duration"))),
            "filament_used_mm": _number(print_stats.get("filament_used")),
            "estimated_time_seconds": int(estimated or 0),
            "filament_detected": self._filament_detected(status),
            "homed_axes": status.get("toolhead", {}).get("homed_axes"),
            "active_extruder": status.get("toolhead", {}).get("extruder"),
            "save_config_pending": bool(status.get("configfile", {}).get("save_config_pending")),
            "ams": [],
        }

        # Events, only once a first state is known: connecting mid-print is not a print start.
        if self._has_seen_state and connected:
            running = {"RUNNING", "PAUSE"}
            if mapped == "RUNNING" and previous_state not in running and self.on_print_start:
                self._last_progress_int = -1
                self.on_print_start(self._event_payload())
            if mapped in {"FINISH", "FAILED"} and previous_state in running and self.on_print_complete:
                self.on_print_complete(self._event_payload(self._completion_status(print_stats)))
        if mapped in {"RUNNING", "PAUSE"}:
            if layer != self._last_layer and layer > 0 and self.on_layer_change:
                self.on_layer_change(layer)
            percent = int(self.state.progress)
            if percent > self._last_progress_int and self._has_seen_state and self.on_print_progress:
                self.on_print_progress(percent)
            self._last_progress_int = percent
        self._last_layer = layer
        if self.on_bed_temp_update and bed_temp != self._last_bed_temp:
            self._last_bed_temp = bed_temp
            self.on_bed_temp_update(bed_temp)
        if connected:
            self._has_seen_state = True

        changed = mapped != previous_state or connected != previous_connected or filename != previous_file
        self._dirty = True
        if force_push or changed or time.time() - self._last_push >= STATE_PUSH_INTERVAL_SECONDS:
            self._push(force=True)

    def _push(self, force: bool = False) -> None:
        if not force and not self._dirty:
            return
        self._dirty = False
        self._last_push = time.time()
        if self.on_state_change:
            self.on_state_change(self.state)

    def _temperatures(self, status: dict) -> dict[str, Any]:
        """The nozzle, bed and chamber summary; before discovery, from extruder and heater_bed."""
        if self._hardware.heaters:
            return klipper_hardware.summary_temperatures(self._hardware, status)
        extruder = status.get("extruder", {})
        bed = status.get("heater_bed", {})
        nozzle_temp, nozzle_target = _number(extruder.get("temperature")), _number(extruder.get("target"))
        bed_temp, bed_target = _number(bed.get("temperature")), _number(bed.get("target"))
        return {
            "nozzle": nozzle_temp,
            "nozzle_target": nozzle_target,
            "nozzle_heating": nozzle_target > nozzle_temp + 1,
            "bed": bed_temp,
            "bed_target": bed_target,
            "bed_heating": bed_target > bed_temp + 1,
        }

    def _apply_objects(self, status: dict, mapped: str) -> None:
        """The running print's objects for skipping, from Klipper's exclude_object."""
        if mapped not in {"RUNNING", "PAUSE"}:
            if self.state.printable_objects or self.state.skipped_objects:
                self.state.printable_objects = {}
                self.state.skipped_objects = []
                self._state.printable_objects_bbox_all = None
            return
        objects, skipped, bbox = klipper_hardware.printable_objects(status)
        self.state.printable_objects = objects
        self.state.skipped_objects = skipped
        self._state.printable_objects_bbox_all = bbox

    def _last_job_state(self) -> str:
        """How the last print ended, as a ``print_stats`` state, from Moonraker's job history.

        "cancelled" when the history can't say: a print put back to standby
        without finishing was stopped.
        """
        try:
            result = self.moonraker.get("/server/history/list", params={"limit": 1, "order": "desc"})
        except MoonrakerError as exc:
            logger.debug("Klipper job history unavailable at %s: %s", self.ip_address, exc)
            return "cancelled"
        jobs = result.get("jobs") if isinstance(result, dict) else None
        job = jobs[0] if isinstance(jobs, list) and jobs and isinstance(jobs[0], dict) else {}
        status = str(job.get("status") or "").lower()
        if status == "completed":
            return "complete"
        if status in ("error", "klippy_shutdown", "klippy_disconnect", "server_exit"):
            return "error"
        return "cancelled"

    @staticmethod
    def _completion_status(print_stats: dict) -> str:
        raw = str(print_stats.get("state") or "").lower()
        if raw == "complete":
            return "completed"
        if raw == "cancelled":
            return "cancelled"
        return "failed"

    @staticmethod
    def _filament_detected(status: dict) -> bool | None:
        for name, value in status.items():
            if name.startswith(OPTIONAL_OBJECT_PREFIXES) and isinstance(value, dict) and value.get("enabled", True):
                if "filament_detected" in value:
                    return bool(value["filament_detected"])
        return None

    def _layer_from_height(self, status: dict) -> int:
        """The layer from the nozzle height, for G-code that doesn't report layers.

        0 until filament has gone through: heating, homing and probing move
        the head to any height (the Giga's sits over 200 mm up while it heats).

        A Z-hop lifts the head too, often by a layer or more, and only ever
        lifts it. So the layer is that of the lowest of the last heights, and a
        height counts only once more filament has gone through: a long travel or
        a stop, at whatever height, changes nothing.
        """
        layer_height = _number(self._metadata.get("layer_height"))
        first = _number(self._metadata.get("first_layer_height"), layer_height)
        position = status.get("gcode_move", {}).get("gcode_position")
        if not layer_height or not isinstance(position, list) or len(position) < 3:
            return 0
        z = _number(position[2])
        filament = _number(status.get("print_stats", {}).get("filament_used"))
        if z > 0 and filament > self._layer_filament:
            self._layer_filament = filament
            self._layer_heights.append(z)
        if not self._layer_heights:
            return 0
        layer = max(1, math.ceil((min(self._layer_heights) - first) / layer_height + 1 - 1e-6))
        if layer > 1 and len(self._layer_heights) < LAYER_HEIGHT_SAMPLES:
            # So few heights could all be hops. Only layer 1 is certain.
            return self._last_layer
        return layer

    def _total_layers_from_metadata(self) -> int:
        layer_height = _number(self._metadata.get("layer_height"))
        first = _number(self._metadata.get("first_layer_height"), layer_height)
        height = _number(self._metadata.get("object_height"))
        if not layer_height or not height:
            return 0
        return max(1, math.ceil((height - first) / layer_height + 1 - 1e-6))

    def _load_metadata(self, filename: str) -> None:
        self._metadata_file = filename
        try:
            result = self.moonraker.get("/server/files/metadata", params={"filename": filename})
        except MoonrakerError as exc:
            logger.debug("No Moonraker metadata for %s: %s", filename, exc)
            result = None
        metadata = result if isinstance(result, dict) else {}
        if not (metadata.get("layer_height") and metadata.get("estimated_time")):
            head = self.moonraker.file_range(filename, f"bytes=0-{GCODE_HEAD_BYTES - 1}")
            tail = self.moonraker.file_range(filename, f"bytes=-{GCODE_TAIL_BYTES}")
            found = gcode_comment_metadata(head.decode("utf-8", "replace"), tail.decode("utf-8", "replace"))
            metadata = {**found, **{k: v for k, v in metadata.items() if v not in (None, "", 0)}}
        self._metadata = metadata

    def _event_payload(self, status: str | None = None) -> dict[str, Any]:
        return {
            "filename": self.state.gcode_file,
            "subtask_name": self.state.subtask_name,
            "status": status,
            "remaining_time": self.state.remaining_time * 60 if self.state.remaining_time else None,
            "progress": self.state.progress,
            "last_progress": self.state.progress,
            "last_layer_num": self.state.layer_num,
            "layer_num": self.state.layer_num,
            "total_layers": self.state.total_layers,
            "raw_data": self.state.raw_data,
            "hms_errors": [
                {
                    "code": e.code,
                    "attr": e.attr,
                    "module": e.module,
                    "severity": e.severity,
                    "description": e.description,
                }
                for e in self.state.hms_errors or []
            ],
        }

    # Actions -----------------------------------------------------------------

    def _post_action(
        self, path: str, *, params: dict[str, Any] | None = None, timeout: float = GCODE_ACCEPT_SECONDS
    ) -> bool:
        """Start, pause, resume, cancel or restart: True once Klipper runs it.

        Moonraker answers when the printer's macro is done, which can take
        a while: the Giga's RESUME took over 30 s on a real print, reheating
        and moving back. As with G-code run by hand, one still running after
        ``timeout`` was accepted; a refusal ("Print is not paused") comes back
        sooner and counts as failed.
        """
        try:
            self.moonraker.post(path, params=params, timeout=timeout)
        except MoonrakerStillRunning:
            logger.info("Klipper %s %s at %s is still running; carrying on", path, params or "", self.ip_address)
            return True
        except MoonrakerError as exc:
            logger.warning("Klipper %s %s failed at %s: %s", path, params or "", self.ip_address, exc)
            return False
        return True

    def _stored_name(self, filename: str, plate_id: int) -> str:
        """Which stored file a start command means.

        A 3MF was stored as its plate's G-code: ``<name>_plate<n>.gcode`` when
        it had several plates, else ``<name>.gcode``. Where both are there, an
        earlier upload of the same name left one of them, so the newer one is
        what the last upload stored.
        """
        path = _gcodes_path(filename)
        if not path.lower().endswith(".3mf"):
            return path
        folder = _folder_of(path)
        single = remote_gcode_name(path)
        per_plate = remote_gcode_name(path, plate_id)
        modified = self.moonraker.modified_times(folder.rstrip("/"))
        if per_plate not in modified or modified.get(single, -1.0) > modified[per_plate]:
            return folder + single
        return folder + per_plate


# --- Files, probe, camera -----------------------------------------------------


class KlipperFiles:
    """Moonraker's ``gcodes`` root as a ``PrinterFiles`` store."""

    def __init__(self, address: str, api_key: str = "") -> None:
        self.moonraker = Moonraker(address, api_key)

    def upload(
        self,
        local_path: Path,
        remote_path: str,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> bool:
        """Store a file. A 3MF is stored as the G-code of its plates."""
        path = Path(local_path)
        if not path.exists():
            logger.error("Klipper upload source does not exist: %s", path)
            return False
        try:
            target = _gcodes_path(remote_path)
        except UnsafePathError as exc:
            logger.warning("Klipper upload refused: %s", exc)
            return False
        folder = _folder_of(target)
        if not zipfile.is_zipfile(path):
            # Plain G-code. The queue names every upload "<name>.3mf", so the
            # stored name comes from the remote name with that taken off.
            name = remote_gcode_name(target or path.name)
            with tempfile.TemporaryDirectory(prefix="layerpal-klipper-") as tmp:
                gcode = Path(tmp) / "print.gcode"
                try:
                    with path.open("rb") as source, gcode.open("wb") as copy:
                        narrowed = copy_gcode_narrowing_bed_zones(source, copy)
                except OSError as exc:
                    logger.warning("Klipper upload: could not copy %s: %s", path.name, exc)
                    return False
                if narrowed:
                    logger.info("%s: %d bed temperature command(s) sent only to the zones it heats", name, narrowed)
                return self._upload_one(gcode, folder + name, progress_callback)

        plates = gcode_plates_in_3mf(path)
        if not plates:
            logger.error("Klipper upload: %s has no sliced G-code (Metadata/plate_<n>.gcode)", path.name)
            return False
        with tempfile.TemporaryDirectory(prefix="layerpal-klipper-") as tmp:
            for plate in plates:
                name = remote_gcode_name(remote_path, plate if len(plates) > 1 else None)
                gcode = Path(tmp) / f"plate_{plate}.gcode"
                if not extract_plate_gcode(path, plate, gcode):
                    return False
                if not self._upload_one(gcode, folder + name, progress_callback):
                    return False
                gcode.unlink(missing_ok=True)
        return True

    def _upload_one(self, path: Path, remote_name: str, progress_callback: Callable[[int, int], None] | None) -> bool:
        size = path.stat().st_size
        folder, _, name = remote_name.rpartition("/")
        data = {"root": "gcodes", "print": "false"}
        if folder:
            data["path"] = folder
        timeout = UPLOAD_BASE_TIMEOUT_SECONDS + size / UPLOAD_FLOOR_BYTES_PER_SECOND
        try:
            url = f"{self.moonraker.base_url()}/server/files/upload"
            if progress_callback:
                progress_callback(0, size)
            with path.open("rb") as handle:
                # httpx reads the file through this wrapper, which reports progress.
                files: dict[str, Any] = {
                    "file": (name, _ProgressReader(handle, size, progress_callback), "application/octet-stream")
                }
                response = httpx.post(
                    url,
                    data=data,
                    files=files,
                    headers=self.moonraker.headers,
                    timeout=httpx.Timeout(timeout, connect=HTTP_TIMEOUT_SECONDS),
                )
        except (OSError, httpx.HTTPError, MoonrakerError) as exc:
            logger.warning("Klipper upload of %s to %s failed: %s", name, self.moonraker.address, exc)
            return False
        if response.status_code >= 300:
            logger.warning(
                "Klipper upload of %s to %s answered %s: %s",
                name,
                self.moonraker.address,
                response.status_code,
                response.text[:200],
            )
            return False
        if progress_callback:
            progress_callback(size, size)
        return True

    def list_files(self, path: str = "/") -> list[dict] | None:
        try:
            folder = _gcodes_path(path)
            result = self.moonraker.get("/server/files/directory", params={"path": f"gcodes/{folder}".rstrip("/")})
        except UnsafePathError as exc:
            logger.warning("Klipper file list refused: %s", exc)
            return None
        except MoonrakerError as exc:
            logger.debug("Klipper file list of %s failed: %s", self.moonraker.address, exc)
            return None
        if not isinstance(result, dict):
            return None
        entries: list[dict] = []
        for directory in result.get("dirs") or []:
            name = directory.get("dirname") if isinstance(directory, dict) else None
            if name and not name.startswith("."):
                entries.append(
                    {"name": name, "is_directory": True, "size": 0, "mtime": _mtime(directory.get("modified"))}
                )
        for item in result.get("files") or []:
            name = item.get("filename") if isinstance(item, dict) else None
            if name and not name.startswith("."):
                entries.append(
                    {
                        "name": name,
                        "is_directory": False,
                        "size": _int(item.get("size")),
                        "mtime": _mtime(item.get("modified")),
                    }
                )
        return entries

    def delete_file(self, remote_path: str) -> bool:
        try:
            name = _gcodes_path(remote_path)
        except UnsafePathError as exc:
            logger.warning("Klipper delete refused: %s", exc)
            return False
        if not name:
            return False
        try:
            self.moonraker.request("DELETE", f"/server/files/gcodes/{quote(name)}")
        except MoonrakerError as exc:
            # Moonraker answers 400 (older) or 404 for a file that isn't there.
            if exc.status in (400, 404) and self.moonraker.lacks_file(name):
                raise FileNotFoundError(remote_path) from exc
            logger.info("Klipper delete of %s at %s failed: %s", name, self.moonraker.address, exc)
            return False
        return True

    def download_file(self, remote_path: str) -> bytes | None:
        try:
            name = _gcodes_path(remote_path)
        except UnsafePathError as exc:
            logger.warning("Klipper download refused: %s", exc)
            return None
        if not name:
            return None
        try:
            response = httpx.get(
                f"{self.moonraker.base_url()}/server/files/gcodes/{quote(name)}",
                headers=self.moonraker.headers,
                timeout=httpx.Timeout(300, connect=HTTP_TIMEOUT_SECONDS),
            )
        except (httpx.HTTPError, MoonrakerError) as exc:
            logger.info("Klipper download of %s at %s failed: %s", name, self.moonraker.address, exc)
            return None
        return response.content if response.status_code == 200 else None

    def storage_info(self) -> dict | None:
        try:
            result = self.moonraker.get("/server/files/directory", params={"path": "gcodes", "extended": "false"})
        except MoonrakerError:
            return None
        usage = result.get("disk_usage") if isinstance(result, dict) else None
        if not isinstance(usage, dict):
            return {"used_bytes": None, "free_bytes": None}
        return {
            "used_bytes": _int(usage.get("used")) if usage.get("used") is not None else None,
            "free_bytes": _int(usage.get("free")) if usage.get("free") is not None else None,
        }

    def thumbnail(self, remote_path: str) -> tuple[bytes, str] | None:
        """The largest thumbnail Moonraker found in the file, if the slicer put one in."""
        try:
            name = _gcodes_path(remote_path)
        except UnsafePathError as exc:
            logger.warning("Klipper thumbnail refused: %s", exc)
            return None
        try:
            metadata = self.moonraker.get("/server/files/metadata", params={"filename": name})
        except MoonrakerError:
            return None
        thumbs = metadata.get("thumbnails") if isinstance(metadata, dict) else None
        if not isinstance(thumbs, list) or not thumbs:
            return None
        best = max(
            (t for t in thumbs if isinstance(t, dict) and t.get("relative_path")),
            key=lambda t: _int(t.get("width")) * _int(t.get("height")),
            default=None,
        )
        if best is None:
            return None
        folder = str(Path(name).parent)
        relative = best["relative_path"] if folder in ("", ".") else f"{folder}/{best['relative_path']}"
        data = self.download_file(relative)
        return (data, _media_type(data)) if data else None


def _mtime(value: Any) -> int | None:
    number = _number(value, 0.0)
    return int(number) if number > 0 else None


def probe_klipper(address: str, api_key: str = "") -> dict[str, Any]:
    """Check an address for Moonraker, as the add-printer form's test does. Blocking.

    Returns ``success``, ``state``, ``model`` (None: Moonraker doesn't know the
    printer's model), ``reason`` and ``serial_number`` (an id read from the
    printer; see ``printer_id_from_system_info``).
    """
    moonraker = Moonraker(address, api_key)
    try:
        moonraker.base_url()
    except MoonrakerAuthError:
        return {"success": False, "state": None, "model": None, "reason": "unauthorized"}
    except MoonrakerError:
        return {"success": False, "state": None, "model": None, "reason": "unreachable"}

    hostname = None
    state = None
    try:
        info = moonraker.get("/printer/info")
        hostname = info.get("hostname") if isinstance(info, dict) else None
        status = moonraker.query_objects({"print_stats": ["state"], "webhooks": ["state"]})
        klippy = str(status.get("webhooks", {}).get("state") or "ready").lower()
        state = (
            "FAILED" if klippy in ("shutdown", "error") else normalize_state(status.get("print_stats", {}).get("state"))
        )
    except MoonrakerError as exc:
        # Moonraker answered but Klipper isn't ready: the printer is there.
        logger.info("Klipper at %s not ready during probe: %s", address, exc)
    try:
        system_info = moonraker.get("/machine/system_info")
    except MoonrakerError:
        system_info = {}
    return {
        "success": True,
        "state": state,
        "model": None,
        "reason": None,
        "serial_number": printer_id_from_system_info(system_info if isinstance(system_info, dict) else {}, hostname),
    }


async def probe_klipper_connection(address: str, api_key: str = "") -> dict[str, Any]:
    return await asyncio.to_thread(probe_klipper, address, api_key)


def klipper_camera_source(address: str, api_key: str = "") -> CameraSource | None:
    """Where the printer's main camera is. Blocking."""
    return Moonraker(address, api_key).camera_source()


def klipper_camera_sources(address: str, api_key: str = "") -> list[CameraSource]:
    """Every camera of the printer, the main one first. Blocking."""
    return Moonraker(address, api_key).camera_sources()


def is_light_pin_present(address: str, api_key: str = "") -> bool:
    """Whether a Moonraker printer has a light LayerPal can switch. Blocking."""
    try:
        result = Moonraker(address, api_key).get("/printer/objects/list")
    except MoonrakerError:
        return False
    return light_pin(result.get("objects", []) if isinstance(result, dict) else []) is not None
