"""What LayerPal makes of a Klipper printer's objects list and printer.cfg.

The Giga's answers are recorded ones (``_fixtures/moonraker_giga``); the other
printer is a typical Voron-style setup, written out by hand.
"""

import json
from pathlib import Path

import pytest

from backend.app.services import klipper_hardware as kh
from backend.app.services.klipper_models import ORANGESTORM_GIGA, profile_for

FIXTURES = Path(__file__).resolve().parents[2] / "_fixtures" / "moonraker_giga"


def fixture(name: str):
    return json.loads((FIXTURES / f"{name}.json").read_text())


GIGA_OBJECTS = fixture("printer_objects_list")["result"]["objects"]
GIGA_SETTINGS = fixture("printer_objects_query_configfile")["result"]["status"]["configfile"]["settings"]

VORON_OBJECTS = [
    "webhooks",
    "configfile",
    "extruder",
    "heater_bed",
    "fan",
    "heater_fan hotend_fan",
    "controller_fan electronics",
    "fan_generic nevermore",
    "temperature_sensor chamber",
    "temperature_sensor raspberry_pi",
    "output_pin caselight",
    "filament_motion_sensor btt_sfs",
    "probe",
    "bed_mesh",
    "quad_gantry_level",
    "exclude_object",
    "gcode_macro _HELPER",
    "gcode_macro PRINT_START",
    "gcode_macro M600",
    "gcode_macro PAUSE",
    "gcode_macro CLEAN_NOZZLE",
    "gcode_macro LOAD_FILAMENT",
]
VORON_SETTINGS = {
    "extruder": {"min_temp": 0.0, "max_temp": 300.0},
    "heater_bed": {"min_temp": 0.0, "max_temp": 120.0},
    "output_pin caselight": {"pwm": True, "scale": 100.0},
    "gcode_macro pause": {"rename_existing": "BASE_PAUSE"},
    "gcode_macro clean_nozzle": {"description": "Wipe the nozzle on the brush"},
    "gcode_macro load_filament": {"description": "G-Code macro"},
}


@pytest.fixture
def giga() -> kh.KlipperHardware:
    return kh.discover(GIGA_OBJECTS, GIGA_SETTINGS, ORANGESTORM_GIGA)


@pytest.fixture
def voron() -> kh.KlipperHardware:
    return kh.discover(VORON_OBJECTS, VORON_SETTINGS)


class TestProfiles:
    def test_the_giga_is_found_by_its_name(self):
        assert profile_for("elegoo orangestorm giga ") is ORANGESTORM_GIGA

    def test_other_names_have_no_profile(self):
        assert profile_for("Voron 2.4") is None
        assert profile_for(None) is None
        assert profile_for("") is None


class TestTheGiga:
    def test_one_print_head_with_its_limits(self, giga):
        nozzles = giga.of_kind(kh.NOZZLE)
        assert [(h.object, h.index, h.max_temp) for h in nozzles] == [("extruder", 0, 330.0)]

    def test_four_bed_zones_where_the_slicer_puts_them(self, giga):
        zones = giga.of_kind(kh.BED)
        assert [(h.object, h.index, h.position) for h in zones] == [
            ("heater_bed", 0, "front_left"),
            ("heater_generic heater_bed1", 1, "front_right"),
            ("heater_generic heater_bed2", 2, "back_right"),
            ("heater_generic heater_bed3", 3, "back_left"),
        ]
        assert all(h.max_temp == 130.0 for h in zones)
        assert zones[1].area == (0.5, 0.0, 1.0, 0.5)
        # SET_HEATER_TEMPERATURE takes a heater_generic by its own name.
        assert zones[1].name == "heater_bed1"

    def test_the_zones_are_not_also_other_heaters(self, giga):
        assert giga.of_kind(kh.OTHER) == []

    def test_the_part_fan_is_the_output_pin_m106_drives(self, giga):
        part = [f for f in giga.fans if f.kind == kh.PART]
        assert [(f.object, f.index, f.settable, f.scale) for f in part] == [("output_pin fan1", 0, True, 255.0)]

    def test_the_hotend_and_electronics_fans_are_only_shown(self, giga):
        shown = {f.object: (f.kind, f.settable) for f in giga.fans if f.kind != kh.PART}
        assert shown == {
            "heater_fan heater1fan": (kh.HOTEND, False),
            "controller_fan controller_fan1": (kh.CONTROLLER, False),
        }

    def test_light_sensor_probe_and_object_exclusion(self, giga):
        assert [light.pin for light in giga.lights] == ["caselight"]
        assert giga.filament_sensors == ("filament_switch_sensor fila",)
        assert giga.has_probe
        assert giga.can_exclude_objects

    def test_no_macros_to_offer(self, giga):
        # Elegoo's are print start/end, overrides of standard commands and
        # power-loss helpers that only its own slicer's G-code feeds.
        assert giga.macros == ()

    def test_it_subscribes_to_what_it_shows(self, giga):
        wanted = giga.status_objects()
        assert wanted["heater_generic heater_bed3"] == ["temperature", "target"]
        assert wanted["output_pin fan1"] == ["value"]
        assert wanted["heater_fan heater1fan"] == ["speed"]
        assert wanted["exclude_object"] == ["objects", "excluded_objects", "current_object"]
        assert wanted["configfile"] == ["save_config_pending"]
        assert "settings" not in str(wanted["configfile"])

    def test_more_print_heads_when_they_are_fitted(self):
        objects = [*GIGA_OBJECTS, "extruder1", "output_pin fan2", "output_pin caselight1", "heater_fan heater2fan"]
        settings = {**GIGA_SETTINGS, "heater_fan heater2fan": {"heater": ["extruder1"]}}
        hardware = kh.discover(objects, settings, ORANGESTORM_GIGA)
        assert [(h.object, h.index) for h in hardware.of_kind(kh.NOZZLE)] == [("extruder", 0), ("extruder1", 1)]
        assert [(f.object, f.index) for f in hardware.fans if f.kind == kh.PART] == [
            ("output_pin fan1", 0),
            ("output_pin fan2", 1),
        ]
        assert [(f.object, f.index) for f in hardware.fans if f.kind == kh.HOTEND] == [
            ("heater_fan heater1fan", 0),
            ("heater_fan heater2fan", 1),
        ]
        assert [light.pin for light in hardware.lights] == ["caselight", "caselight1"]


class TestAnotherKlipperPrinter:
    def test_heaters_and_sensors(self, voron):
        assert [(h.object, h.kind) for h in voron.heaters] == [
            ("extruder", kh.NOZZLE),
            ("heater_bed", kh.BED),
            ("temperature_sensor chamber", kh.CHAMBER),
            ("temperature_sensor raspberry_pi", kh.SENSOR),
        ]
        assert not voron.heater("temperature_sensor chamber").settable

    def test_fans(self, voron):
        assert {f.object: (f.kind, f.settable) for f in voron.fans} == {
            "fan": (kh.PART, True),
            "heater_fan hotend_fan": (kh.HOTEND, False),
            "controller_fan electronics": (kh.CONTROLLER, False),
            "fan_generic nevermore": (kh.OTHER, True),
        }

    def test_macros_worth_starting_by_hand(self, voron):
        # Not helpers, standard G-codes, print start or overrides of PAUSE.
        assert voron.macros == (
            kh.Macro("CLEAN_NOZZLE", "Wipe the nozzle on the brush"),
            kh.Macro("LOAD_FILAMENT", ""),
        )

    def test_a_bed_mesh_needs_a_probe(self):
        assert not kh.discover(["bed_mesh"]).has_probe
        assert kh.discover(["bed_mesh", "bltouch"]).has_probe
        assert kh.discover(["probe_eddy_current btt_eddy"]).has_probe


class TestStatus:
    def test_each_zone_and_the_summary(self, giga):
        status = {
            "extruder": {"temperature": 214.6, "target": 215.0},
            "heater_bed": {"temperature": 24.0, "target": 0.0},
            "heater_generic heater_bed1": {"temperature": 58.2, "target": 60.0},
            "heater_generic heater_bed2": {"temperature": 30.0, "target": 0.0},
            "heater_generic heater_bed3": {"temperature": 22.5, "target": 0.0},
        }
        zones = [h for h in kh.heater_status(giga, status) if h["kind"] == kh.BED]
        assert [(z["position"], z["temperature"], z["target"]) for z in zones] == [
            ("front_left", 24.0, 0.0),
            ("front_right", 58.2, 60.0),
            ("back_right", 30.0, 0.0),
            ("back_left", 22.5, 0.0),
        ]
        summary = kh.summary_temperatures(giga, status)
        # The bed is the zone being heated; a warm zone left over doesn't count.
        assert summary["bed"] == 58.2
        assert summary["bed_target"] == 60.0
        assert summary["bed_heating"] is True
        assert summary["nozzle"] == 214.6 and summary["nozzle_heating"] is False
        assert "chamber" not in summary

    def test_a_cooling_bed_shows_its_warmest_zone(self, giga):
        status = {
            "heater_bed": {"temperature": 41.0, "target": 0.0},
            "heater_generic heater_bed1": {"temperature": 47.0, "target": 0.0},
        }
        summary = kh.summary_temperatures(giga, status)
        assert summary["bed"] == 47.0 and summary["bed_target"] == 0.0 and summary["bed_heating"] is False

    def test_fan_speeds_in_percent(self, giga):
        status = {
            "output_pin fan1": {"value": 0.5},
            "heater_fan heater1fan": {"speed": 1.0},
            "controller_fan controller_fan1": {"speed": 0.0},
        }
        speeds = {f["id"]: f["speed"] for f in kh.fan_status(giga, status)}
        assert speeds == {
            "heater_fan heater1fan": 100,
            "output_pin fan1": 50,
            "controller_fan controller_fan1": 0,
        }

    def test_filament_sensor(self, giga):
        status = {"filament_switch_sensor fila": {"filament_detected": False, "enabled": True}}
        assert kh.filament_sensor_status(giga, status) == [
            {"id": "filament_switch_sensor fila", "name": "fila", "enabled": True, "detected": False}
        ]

    def test_a_chamber_sensor(self, voron):
        summary = kh.summary_temperatures(voron, {"temperature_sensor chamber": {"temperature": 38.4}})
        assert summary["chamber"] == 38.4
        assert "chamber_target" not in summary


class TestObjects:
    STATUS = {
        "exclude_object": {
            "objects": [
                {"name": "CUBE_ID_0_COPY_0", "center": [100.0, 100.0], "polygon": [[90, 90], [110, 90], [110, 110]]},
                {"name": "CUBE_ID_0_COPY_1", "center": [600.0, 200.0], "polygon": [[590, 190], [610, 210]]},
            ],
            "excluded_objects": ["CUBE_ID_0_COPY_1"],
            "current_object": "CUBE_ID_0_COPY_0",
        }
    }

    def test_numbered_from_one_with_outlines(self):
        objects, skipped, bbox = kh.printable_objects(self.STATUS)
        assert objects[1]["name"] == "CUBE_ID_0_COPY_0"
        assert (objects[2]["x"], objects[2]["y"]) == (600.0, 200.0)
        assert objects[1]["polygon"] == [[90.0, 90.0], [110.0, 90.0], [110.0, 110.0]]
        assert skipped == [2]
        assert bbox == [90.0, 90.0, 610.0, 210.0]

    def test_a_file_that_defines_no_objects(self):
        assert kh.printable_objects({"exclude_object": {"objects": [], "excluded_objects": []}}) == ({}, [], None)
        assert kh.printable_objects({}) == ({}, [], None)


class TestCommands:
    def test_a_heater_by_its_own_name(self, giga):
        zone = giga.heater("heater_generic heater_bed2")
        assert kh.heater_command(zone, 60) == "SET_HEATER_TEMPERATURE HEATER=heater_bed2 TARGET=60"

    def test_the_gigas_part_fan_is_set_on_its_pin(self, giga):
        fan = giga.fan("output_pin fan1")
        assert kh.fan_command(fan, 50) == "SET_PIN PIN=fan1 VALUE=128"
        assert kh.fan_command(fan, 100) == "SET_PIN PIN=fan1 VALUE=255"
        assert kh.fan_command(fan, 0) == "SET_PIN PIN=fan1 VALUE=0"

    def test_fans_of_other_kinds(self, voron):
        assert kh.fan_command(voron.fan("fan"), 40) == "M106 S102"
        assert kh.fan_command(voron.fan("fan_generic nevermore"), 75) == "SET_FAN_SPEED FAN=nevermore SPEED=0.75"
        assert kh.fan_command(voron.fan("heater_fan hotend_fan"), 50) is None

    def test_a_switched_pin_is_on_or_off(self):
        fan = kh.Fan("output_pin fan_relay", kh.OTHER, 0, True, scale=1.0, pwm=False)
        assert kh.fan_command(fan, 30) == "SET_PIN PIN=fan_relay VALUE=1"
        assert kh.fan_command(fan, 0) == "SET_PIN PIN=fan_relay VALUE=0"

    def test_a_dimmable_light_goes_full_on(self, voron):
        assert kh.light_command(voron.lights[0], True) == "SET_PIN PIN=caselight VALUE=100"
        assert kh.light_command(voron.lights[0], False) == "SET_PIN PIN=caselight VALUE=0"

    def test_filament_sensor_and_objects(self):
        assert kh.filament_sensor_command("filament_switch_sensor fila", False) == (
            "SET_FILAMENT_SENSOR SENSOR=fila ENABLE=0"
        )
        assert kh.exclude_object_command("CUBE_ID_0") == "EXCLUDE_OBJECT NAME=CUBE_ID_0"
        assert kh.exclude_object_command("Big part") == 'EXCLUDE_OBJECT NAME="Big part"'


class TestMachineActions:
    def test_what_the_giga_offers(self, giga):
        actions = kh.machine_actions(giga, {"webhooks": {"state": "ready"}}, "IDLE")
        assert [a["id"] for a in actions] == ["home", "z_tilt", "bed_mesh", "motors_off", "firmware_restart"]
        assert all(a["available"] for a in actions)

    def test_save_config_once_a_calibration_left_results(self, giga):
        status = {"webhooks": {"state": "ready"}, "configfile": {"save_config_pending": True}}
        ids = [a["id"] for a in kh.machine_actions(giga, status, "IDLE")]
        assert "save_config" in ids

    def test_nothing_runs_while_printing(self, giga):
        actions = kh.machine_actions(giga, {"webhooks": {"state": "ready"}}, "RUNNING")
        assert not any(a["available"] for a in actions)

    def test_while_a_command_runs_only_a_restart(self, giga):
        status = {"webhooks": {"state": "ready"}, "idle_timeout": {"state": "Printing"}}
        actions = kh.machine_actions(giga, status, "IDLE")
        assert [a["id"] for a in actions if a["available"]] == ["firmware_restart"]

    def test_a_shut_down_printer_can_only_be_restarted(self, giga):
        actions = kh.machine_actions(giga, {"webhooks": {"state": "shutdown"}}, "FAILED")
        assert [a["id"] for a in actions if a["available"]] == ["firmware_restart"]

    def test_macros_and_quad_gantry_level(self, voron):
        ids = [a["id"] for a in kh.machine_actions(voron, {}, "IDLE")]
        assert ids == [
            "home",
            "quad_gantry_level",
            "bed_mesh",
            "motors_off",
            "firmware_restart",
            "macro:CLEAN_NOZZLE",
            "macro:LOAD_FILAMENT",
        ]
