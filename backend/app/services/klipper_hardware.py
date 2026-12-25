"""A Klipper printer's hardware, from its objects list and its printer.cfg.

Moonraker lists the printer's objects (``/printer/objects/list``), and Klipper's
``configfile`` object carries the parsed printer.cfg (``settings``). From those
two this module works out, for any Klipper printer, what LayerPal can show and
set: heaters (print heads, the bed or its zones, a chamber), fans, lights,
filament sensors, the calibrations the printer can run and its macros. A
``klipper_models`` profile adds what a particular model's names don't say.

Nothing here talks to the printer. The live client (``klipper_local``) feeds
in Moonraker's answers, subscribes to ``status_objects()`` and sends the
G-code the ``*_command`` functions return.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from backend.app.services.klipper_models import KlipperModelProfile

NOZZLE = "nozzle"
BED = "bed"
CHAMBER = "chamber"
OTHER = "other"  # a heater that is none of the above
SENSOR = "sensor"  # a temperature sensor that heats nothing

PART = "part"  # part-cooling fan
HOTEND = "hotend"  # a print head's heat-break fan (heater_fan)
CONTROLLER = "controller"  # electronics fan (controller_fan)

# A light is an ``output_pin`` with one of these names, or "light" or "lamp" in it.
LIGHT_PIN_NAMES = ("caselight", "case_light", "chamber_light", "chamberlight", "light", "lights", "led", "leds", "lamp")

FILAMENT_SENSOR_PREFIXES = ("filament_switch_sensor ", "filament_motion_sensor ")

# Objects that are a Z probe. Bed meshes need one.
PROBE_OBJECTS = ("probe", "bltouch", "smart_effector", "beacon", "cartographer", "scanner")

_EXTRUDER = re.compile(r"^extruder(\d*)$")
_GCODE_COMMAND = re.compile(r"^[GMT]\d+(?:\.\d+)?$", re.IGNORECASE)
# Macros the printer runs as part of a print, not ones to start by hand.
_PRINT_MACROS = frozenset(
    {
        "PRINT_START",
        "START_PRINT",
        "PRINT_END",
        "END_PRINT",
        "PAUSE",
        "RESUME",
        "CANCEL_PRINT",
        "TIMELAPSE_TAKE_FRAME",
    }
)


@dataclass(frozen=True)
class Heater:
    """A heater or temperature sensor."""

    # The status object: "extruder1", "heater_bed", "heater_generic heater_bed1",
    # "temperature_sensor chamber". It is also the id the API uses.
    object: str
    kind: str
    # Print head number for nozzles (0 for "extruder", 1 for "extruder1"),
    # zone number for bed zones, else the order found.
    index: int
    min_temp: float | None = None
    max_temp: float | None = None
    # Bed zones: where the zone is and the part of the bed it covers.
    position: str | None = None
    area: tuple[float, float, float, float] | None = None

    @property
    def name(self) -> str:
        """The name ``SET_HEATER_TEMPERATURE HEATER=`` takes."""
        return self.object.split(" ", 1)[-1]

    @property
    def settable(self) -> bool:
        """A heater has a target; a temperature sensor (a chamber's, say) only a reading."""
        return not self.object.startswith("temperature_sensor ")


@dataclass(frozen=True)
class Fan:
    # The status object: "fan", "fan_generic exhaust", "heater_fan hotend_fan",
    # "controller_fan board", "output_pin fan1".
    object: str
    kind: str
    # Print head number for part and hotend fans, else the order found.
    index: int
    settable: bool
    # An output pin's VALUE range and whether it takes values between off and on.
    scale: float = 1.0
    pwm: bool = True

    @property
    def name(self) -> str:
        return self.object.split(" ", 1)[-1]


@dataclass(frozen=True)
class Light:
    pin: str
    scale: float = 1.0

    @property
    def object(self) -> str:
        return f"output_pin {self.pin}"


@dataclass(frozen=True)
class Macro:
    name: str
    description: str = ""


@dataclass(frozen=True)
class KlipperHardware:
    heaters: tuple[Heater, ...] = ()
    fans: tuple[Fan, ...] = ()
    lights: tuple[Light, ...] = ()
    filament_sensors: tuple[str, ...] = ()
    # Macros worth starting by hand (see ``user_macro``).
    macros: tuple[Macro, ...] = ()
    # Objects that say what the printer can do: exclude_object, bed_mesh,
    # z_tilt, quad_gantry_level, a probe (see ``PROBE_OBJECTS``) and so on.
    objects: frozenset[str] = field(default_factory=frozenset)

    def heater(self, heater_id: str) -> Heater | None:
        return next((h for h in self.heaters if h.object == heater_id), None)

    def fan(self, fan_id: str) -> Fan | None:
        return next((f for f in self.fans if f.object == fan_id), None)

    def of_kind(self, kind: str) -> list[Heater]:
        return [h for h in self.heaters if h.kind == kind]

    @property
    def has_probe(self) -> bool:
        return any(name in PROBE_OBJECTS or name.startswith("probe_eddy_current ") for name in self.objects)

    @property
    def can_exclude_objects(self) -> bool:
        return "exclude_object" in self.objects

    def status_objects(self) -> dict[str, list[str] | None]:
        """The objects and fields to subscribe to for this hardware."""
        wanted: dict[str, list[str] | None] = {}
        for heater in self.heaters:
            wanted[heater.object] = ["temperature", "target"] if heater.settable else ["temperature"]
        for fan in self.fans:
            if fan.object.startswith("output_pin "):
                wanted[fan.object] = ["value"]
            elif fan.object.startswith("temperature_fan "):
                wanted[fan.object] = ["speed", "temperature", "target"]
            else:
                wanted[fan.object] = ["speed"]
        for light in self.lights:
            wanted[light.object] = ["value"]
        for sensor in self.filament_sensors:
            wanted[sensor] = ["filament_detected", "enabled"]
        if self.can_exclude_objects:
            wanted["exclude_object"] = ["objects", "excluded_objects", "current_object"]
        wanted["configfile"] = ["save_config_pending"]
        return wanted


def _settings_of(settings: dict[str, Any], name: str) -> dict[str, Any]:
    """One section of ``configfile.settings``, whose keys Klipper lowercases."""
    section = settings.get(name.lower())
    return section if isinstance(section, dict) else {}


def _float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _is_light(pin: str) -> bool:
    lower = pin.lower()
    return lower in LIGHT_PIN_NAMES or "light" in lower or "lamp" in lower


def user_macro(name: str, macro_settings: dict[str, Any]) -> bool:
    """Whether a macro is one to offer for starting by hand.

    Not: helpers ("_NAME"), standard G/M/T codes a printer redefines, macros
    that replace a built-in command (``rename_existing``: PAUSE, RESUME and
    CANCEL_PRINT have their own buttons) and the start and end of a print.
    """
    return not (
        name.startswith("_")
        or _GCODE_COMMAND.match(name)
        or name.upper() in _PRINT_MACROS
        or macro_settings.get("rename_existing")
    )


def discover(
    objects: list[str] | tuple[str, ...],
    settings: dict[str, Any] | None = None,
    profile: KlipperModelProfile | None = None,
) -> KlipperHardware:
    """What a printer has, from its objects list and ``configfile.settings``."""
    names = [name for name in objects if isinstance(name, str)]
    present = set(names)
    config = settings if isinstance(settings, dict) else {}

    def limits(name: str) -> tuple[float | None, float | None]:
        section = _settings_of(config, name)
        return _float(section.get("min_temp")), _float(section.get("max_temp"))

    heaters: list[Heater] = []
    heads: list[tuple[int, str]] = []
    for name in names:
        match = _EXTRUDER.match(name)
        if match:
            heads.append((int(match.group(1) or 0), name))
    for head, name in sorted(heads):
        heaters.append(Heater(name, NOZZLE, head, *limits(name)))

    zones = profile.bed_zones if profile else ()
    zone_objects = {zone.heater for zone in zones}
    if zones and any(zone.heater in present for zone in zones):
        for number, zone in enumerate(zones):
            if zone.heater in present:
                heaters.append(
                    Heater(zone.heater, BED, number, *limits(zone.heater), position=zone.position, area=zone.area)
                )
    elif "heater_bed" in present:
        heaters.append(Heater("heater_bed", BED, 0, *limits("heater_bed")))

    extra = 0
    for name in names:
        if name in zone_objects:
            continue
        if name.startswith("heater_generic "):
            kind = CHAMBER if "chamber" in name.lower() else OTHER
        elif name.startswith("temperature_sensor "):
            kind = CHAMBER if "chamber" in name.lower() else SENSOR
        else:
            continue
        heaters.append(Heater(name, kind, extra, *limits(name)))
        extra += 1

    head_fan_pins = tuple(pin.lower() for pin in (profile.head_fan_pins if profile else ()))
    profile_lights = tuple(pin.lower() for pin in (profile.light_pins if profile else ()))
    fans: list[Fan] = []
    lights: list[Light] = []
    others = 0
    if "fan" in present:
        fans.append(Fan("fan", PART, 0, settable=True))
    for name in names:
        kind_name, _, short = name.partition(" ")
        if not short:
            continue
        section = _settings_of(config, name)
        if kind_name == "output_pin":
            scale = _float(section.get("scale")) or 1.0
            pwm = bool(section.get("pwm", False))
            if short.lower() in head_fan_pins:
                fans.append(Fan(name, PART, head_fan_pins.index(short.lower()), True, scale, pwm))
            elif short.lower() in profile_lights or _is_light(short):
                lights.append(Light(short, scale))
            elif "fan" in short.lower():
                fans.append(Fan(name, OTHER, others, True, scale, pwm))
                others += 1
        elif kind_name == "fan_generic":
            fans.append(Fan(name, CHAMBER if "chamber" in short.lower() else OTHER, others, settable=True))
            others += 1
        elif kind_name == "heater_fan":
            heater = section.get("heater")
            heater_name = heater[0] if isinstance(heater, list) and heater else heater
            match = _EXTRUDER.match(str(heater_name or "extruder").strip())
            fans.append(Fan(name, HOTEND, int(match.group(1) or 0) if match else 0, settable=False))
        elif kind_name == "controller_fan":
            fans.append(Fan(name, CONTROLLER, others, settable=False))
            others += 1
        elif kind_name == "temperature_fan":
            fans.append(Fan(name, CHAMBER if "chamber" in short.lower() else OTHER, others, settable=False))
            others += 1
    # The profile's order (head 1's light first), then the rest as listed.
    lights.sort(
        key=lambda light: profile_lights.index(light.pin.lower()) if light.pin.lower() in profile_lights else 99
    )

    sensors = tuple(name for name in names if name.startswith(FILAMENT_SENSOR_PREFIXES))
    macros = []
    for name in names:
        if name.startswith("gcode_macro "):
            macro = name.split(" ", 1)[1]
            section = _settings_of(config, name)
            hidden = profile is not None and macro.lower() in {m.lower() for m in profile.hidden_macros}
            if not hidden and user_macro(macro, section):
                description = str(section.get("description") or "").strip()
                macros.append(Macro(macro, "" if description == "G-Code macro" else description))
    return KlipperHardware(
        heaters=tuple(heaters),
        fans=tuple(fans),
        lights=tuple(lights),
        filament_sensors=sensors,
        macros=tuple(sorted(macros, key=lambda m: m.name.lower())),
        objects=frozenset(names),
    )


# --- Status ----------------------------------------------------------------


def _reading(status: dict[str, Any], name: str) -> dict[str, Any]:
    value = status.get(name)
    return value if isinstance(value, dict) else {}


def _round(value: Any) -> float:
    number = _float(value)
    return round(number, 1) if number is not None else 0.0


def heater_status(hardware: KlipperHardware, status: dict[str, Any]) -> list[dict[str, Any]]:
    """Every heater and sensor with its reading, as the printer card shows them."""
    result = []
    for heater in hardware.heaters:
        reading = _reading(status, heater.object)
        result.append(
            {
                "id": heater.object,
                "kind": heater.kind,
                "index": heater.index,
                "temperature": _round(reading.get("temperature")),
                "target": _round(reading.get("target")) if heater.settable else None,
                "max_temp": heater.max_temp,
                "settable": heater.settable,
                "position": heater.position,
                "area": list(heater.area) if heater.area else None,
            }
        )
    return result


def fan_status(hardware: KlipperHardware, status: dict[str, Any]) -> list[dict[str, Any]]:
    """Every fan with its speed in percent."""
    result = []
    for fan in hardware.fans:
        reading = _reading(status, fan.object)
        # An output pin reports VALUE divided by its scale: 0 to 1 like a fan's speed.
        speed = reading.get("value") if fan.object.startswith("output_pin ") else reading.get("speed")
        result.append(
            {
                "id": fan.object,
                "kind": fan.kind,
                "index": fan.index,
                "name": fan.name,
                "speed": round((_float(speed) or 0.0) * 100),
                "settable": fan.settable,
            }
        )
    return result


def filament_sensor_status(hardware: KlipperHardware, status: dict[str, Any]) -> list[dict[str, Any]]:
    result = []
    for sensor in hardware.filament_sensors:
        reading = _reading(status, sensor)
        detected = reading.get("filament_detected")
        result.append(
            {
                "id": sensor,
                "name": sensor.split(" ", 1)[-1],
                "enabled": bool(reading.get("enabled", True)),
                "detected": bool(detected) if detected is not None else None,
            }
        )
    return result


def summary_temperatures(hardware: KlipperHardware, status: dict[str, Any]) -> dict[str, Any]:
    """``PrinterState.temperatures``: one nozzle, one bed and the chamber, as every printer reports them.

    The nozzle is print head 1. A bed in zones shows the hottest zone that is
    heating, or the hottest zone when none is, and the highest target: a
    finished print's bed is cool once every zone is.
    """
    temperatures: dict[str, Any] = {}

    def reading(heater: Heater) -> tuple[float, float]:
        values = _reading(status, heater.object)
        return _float(values.get("temperature")) or 0.0, _float(values.get("target")) or 0.0

    nozzles = hardware.of_kind(NOZZLE)
    if nozzles:
        temperature, target = reading(nozzles[0])
        temperatures.update(nozzle=temperature, nozzle_target=target, nozzle_heating=target > temperature + 1)
    beds = [reading(heater) for heater in hardware.of_kind(BED)]
    if beds:
        heating = [pair for pair in beds if pair[1] > 0]
        temperature = max(t for t, _ in (heating or beds))
        target = max(target for _, target in beds)
        temperatures.update(
            bed=temperature,
            bed_target=target,
            bed_heating=any(target > t + 1 for t, target in beds),
        )
    chambers = hardware.of_kind(CHAMBER)
    if chambers:
        temperature, target = reading(chambers[0])
        temperatures["chamber"] = temperature
        if chambers[0].settable:
            temperatures.update(chamber_target=target, chamber_heating=target > temperature + 1)
    return temperatures


def printable_objects(status: dict[str, Any]) -> tuple[dict[int, dict[str, Any]], list[int], list[float] | None]:
    """The objects of the running print as the skip-objects card lists them.

    Klipper's ``exclude_object`` names the objects the file defines
    (``EXCLUDE_OBJECT_DEFINE``); LayerPal numbers them from 1 in that order.
    Returns the objects, the numbers of those already excluded and the
    bounding box of all of them (x0, y0, x1, y1 in mm), when they have outlines.
    """
    exclude = _reading(status, "exclude_object")
    raw_objects = exclude.get("objects")
    listed = raw_objects if isinstance(raw_objects, list) else []
    excluded = {str(name) for name in exclude.get("excluded_objects") or []}
    objects: dict[int, dict[str, Any]] = {}
    points: list[tuple[float, float]] = []
    for number, item in enumerate(listed, start=1):
        if not isinstance(item, dict) or not item.get("name"):
            continue
        raw_center = item.get("center")
        center = raw_center if isinstance(raw_center, list) else []
        polygon = [
            (x, y)
            for point in item.get("polygon") or []
            if isinstance(point, list) and len(point) >= 2
            for x, y in [(_float(point[0]), _float(point[1]))]
            if x is not None and y is not None
        ]
        points.extend(polygon)
        objects[number] = {
            "name": str(item["name"]),
            "x": _float(center[0]) if len(center) > 0 else None,
            "y": _float(center[1]) if len(center) > 1 else None,
            "polygon": [list(point) for point in polygon] or None,
        }
    skipped = [number for number, item in objects.items() if item["name"] in excluded]
    bbox = (
        [min(x for x, _ in points), min(y for _, y in points), max(x for x, _ in points), max(y for _, y in points)]
        if points
        else None
    )
    return objects, skipped, bbox


# --- Actions ---------------------------------------------------------------


def machine_actions(hardware: KlipperHardware, status: dict[str, Any], printer_state: str) -> list[dict[str, Any]]:
    """What can be run on the printer by hand, and whether each can run now.

    Homing and the motors are always there; the calibrations the printer's
    objects provide (Z tilt, quad gantry level, a bed mesh with a probe);
    SAVE_CONFIG once a calibration left results to keep; a firmware restart,
    which is also how a shut-down Klipper comes back; and the printer's own
    macros (see ``user_macro``). None of them while a print runs: they move
    the printer or restart it, and a macro may do either. Nor while Klipper is
    still busy with a command (a bed mesh started here runs for minutes with
    no print), except the firmware restart, which stops it.
    """
    klippy_state = str(_reading(status, "webhooks").get("state") or "ready").lower()
    ready = klippy_state == "ready"
    busy = str(_reading(status, "idle_timeout").get("state") or "").lower() == "printing"
    idle = printer_state not in ("RUNNING", "PAUSE")
    actions: list[dict[str, Any]] = []

    def add(action_id: str, kind: str, gcode: str, *, name: str = "", description: str = "", needs_ready: bool = True):
        actions.append(
            {
                "id": action_id,
                "kind": kind,
                "name": name,
                "description": description,
                "gcode": gcode,
                "needs_idle": True,
                "available": idle and ((ready and not busy) or not needs_ready),
            }
        )

    add("home", "calibration", "G28")
    if "z_tilt" in hardware.objects:
        add("z_tilt", "calibration", "Z_TILT_ADJUST")
    if "quad_gantry_level" in hardware.objects:
        add("quad_gantry_level", "calibration", "QUAD_GANTRY_LEVEL")
    if "bed_mesh" in hardware.objects and hardware.has_probe:
        add("bed_mesh", "calibration", "BED_MESH_CALIBRATE")
    if _reading(status, "configfile").get("save_config_pending"):
        add("save_config", "system", "SAVE_CONFIG")
    add("motors_off", "system", "M84")
    add("firmware_restart", "system", "FIRMWARE_RESTART", needs_ready=False)
    for macro in hardware.macros:
        add(f"macro:{macro.name}", "macro", macro.name, name=macro.name, description=macro.description)
    return actions


# --- Commands --------------------------------------------------------------


def _number(value: float) -> str:
    """A G-code parameter without a needless fraction: 255, 0.5."""
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return text or "0"


def heater_command(heater: Heater, target: int) -> str:
    return f"SET_HEATER_TEMPERATURE HEATER={heater.name} TARGET={int(target)}"


def fan_command(fan: Fan, percent: int) -> str | None:
    """The G-code that sets a fan to a percentage of full speed. None: it can't be set."""
    if not fan.settable:
        return None
    fraction = max(0, min(100, int(percent))) / 100
    if fan.object == "fan":
        return f"M106 S{round(fraction * 255)}"
    if fan.object.startswith("fan_generic "):
        return f"SET_FAN_SPEED FAN={fan.name} SPEED={_number(fraction)}"
    if fan.object.startswith("output_pin "):
        value = fan.scale * fraction if fan.pwm else (fan.scale if fraction > 0 else 0.0)
        if fan.scale > 1:
            value = round(value)
        return f"SET_PIN PIN={fan.name} VALUE={_number(value)}"
    return None


def light_command(light: Light, on: bool) -> str:
    return f"SET_PIN PIN={light.pin} VALUE={_number(light.scale if on else 0.0)}"


def filament_sensor_command(sensor: str, enabled: bool) -> str:
    return f"SET_FILAMENT_SENSOR SENSOR={sensor.split(' ', 1)[-1]} ENABLE={1 if enabled else 0}"


def exclude_object_command(name: str) -> str:
    # Klipper splits a command's parameters as a shell would, so a name with
    # a space goes in quotes.
    if any(c.isspace() for c in name):
        return 'EXCLUDE_OBJECT NAME="{}"'.format(name.replace('"', ""))
    return f"EXCLUDE_OBJECT NAME={name}"
