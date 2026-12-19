"""What LayerPal knows about particular Klipper printers that Klipper doesn't say.

Klipper names heaters, fans and pins as the printer's ``printer.cfg`` does, not
by what they are for. ``klipper_hardware`` works out what it can from those
names (an ``extruder1`` is a second print head, a ``fan`` is the part-cooling
fan). A profile here adds the rest for one model: which heaters are zones of
one bed and where each lies, and which output pins are a head's fan or light.

A Klipper printer without a profile works from its objects list alone. Adding
a printer that needs one means adding a profile to ``PROFILES``; its name then
shows in the add-printer form's model list too.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BedZone:
    """One separately heated part of a bed."""

    # The heater's Klipper object: "heater_bed" or "heater_generic <name>".
    heater: str
    # Where the zone is, as the printer card names it: front_left,
    # front_right, back_left, back_right.
    position: str
    # The part of the bed it covers, as fractions of the bed: x0, y0, x1, y1,
    # with y = 0 at the front.
    area: tuple[float, float, float, float]


@dataclass(frozen=True)
class KlipperModelProfile:
    name: str
    # Bed zones, in the order of the zone numbers the printer's G-code uses
    # ("M140 T<n>"). Empty: one bed heater.
    bed_zones: tuple[BedZone, ...] = ()
    # Output pins that drive a print head's part-cooling fan, head 1 first.
    # For printers whose M106 sets a pin rather than a Klipper [fan].
    head_fan_pins: tuple[str, ...] = ()
    # Output pins that drive a light, beyond the names discovery knows.
    light_pins: tuple[str, ...] = ()
    # Macros not to offer for starting by hand: helpers the printer's own
    # macros or screen run.
    hidden_macros: tuple[str, ...] = ()


# Elegoo OrangeStorm Giga (Klipper v0.11 as Elegoo ships it). Four bed zones:
# heater_bed and heater_generic heater_bed1..3, numbered as the start G-code
# of Elegoo's slicer profile does (zone 0 is x < 405, y < 402.5 of the
# 800 x 800 bed, and so on clockwise). Up to four print heads on one gantry,
# each with its own board (znp_thr1..4.cfg): extruder..extruder3, its fan on
# output_pin fan1..fan4 (M106 P<n>) and a light on caselight, caselight1..3.
ORANGESTORM_GIGA = KlipperModelProfile(
    name="Elegoo OrangeStorm Giga",
    bed_zones=(
        BedZone("heater_bed", "front_left", (0.0, 0.0, 0.5, 0.5)),
        BedZone("heater_generic heater_bed1", "front_right", (0.5, 0.0, 1.0, 0.5)),
        BedZone("heater_generic heater_bed2", "back_right", (0.5, 0.5, 1.0, 1.0)),
        BedZone("heater_generic heater_bed3", "back_left", (0.0, 0.5, 0.5, 1.0)),
    ),
    head_fan_pins=("fan1", "fan2", "fan3", "fan4"),
    light_pins=("caselight", "caselight1", "caselight2", "caselight3"),
    # Elegoo's power-loss recovery. It needs G-code that records the file and
    # each layer's height (save_last_file, LOG_Z), which only Elegoo's own
    # slicer profile writes, and it is started from the printer's screen.
    hidden_macros=("save_last_file", "clear_last_file", "LOG_Z", "RESUME_INTERRUPTED"),
)

PROFILES: tuple[KlipperModelProfile, ...] = (ORANGESTORM_GIGA,)


def profile_for(model: str | None) -> KlipperModelProfile | None:
    """The profile of a model name, matched without regard to case or outer spaces."""
    wanted = (model or "").strip().lower()
    if not wanted:
        return None
    for profile in PROFILES:
        if profile.name.lower() == wanted:
            return profile
    return None
