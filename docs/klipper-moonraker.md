# Klipper printers (Moonraker)

LayerPal talks to Klipper printers through Moonraker, the API server that runs
beside Klipper and that Fluidd and Mainsail use. The driver was written for and
tested on the **Elegoo OrangeStorm Giga** (Klipper v0.11, Moonraker v0.7.1, API
1.0.5, as Elegoo ships it). It only uses long-standing Moonraker endpoints, so
other Klipper printers with a newer Moonraker should work too; pick or type
their model in Add Printer.

The code is in four parts, so that another Klipper printer can reuse it:

- `backend/app/services/klipper_local.py`: the Moonraker client (connection,
  status, commands, files, camera).
- `backend/app/services/klipper_hardware.py`: works out from Klipper's objects
  and `printer.cfg` settings what a printer has (heaters, fans, lights,
  filament sensors, probe, macros) and builds the G-code to set them. It
  knows nothing about any one model.
- `backend/app/services/klipper_models.py`: what Klipper doesn't say about a
  particular model, such as where each bed zone lies. See
  [Adding another Klipper printer](#adding-another-klipper-printer).
- `backend/app/services/printer_drivers/klipper.py`: the driver: its
  capabilities and how a model is matched.

## Adding a printer

In Add Printer, choose **Klipper (Moonraker)** as the brand and enter:

- **IP address**: the printer's address. Without a port LayerPal tries port 80
  (Moonraker behind Fluidd or Mainsail, as on the Giga) and then 7125
  (Moonraker on its own). Add `:7125` or another port to use only that one.
- **Serial number**: leave it empty. Moonraker doesn't report one, so LayerPal
  stores the printer under an id it reads from the printer: the CPU serial
  when the board has one, else the MAC address of its network interface, else
  its hostname (`KLIPPER-...`). If none can be read, enter any unique id.
- **Access code**: leave it empty if the printer trusts your network
  (Moonraker's `trusted_clients`; the Giga trusts private addresses). Otherwise
  enter a Moonraker API key.
- **Model**: pick *Elegoo OrangeStorm Giga* or type your printer's model.

## What works

| Feature | How |
|---|---|
| Live status, progress, layers, remaining time | Moonraker WebSocket (`printer.objects.subscribe`), with HTTP polling while it reconnects |
| Pause, resume, cancel | `/printer/print/pause`, `/resume`, `/cancel` |
| Nozzle and bed temperatures | `M104` for the first print head. A bed in zones gets `SET_HEATER_TEMPERATURE` for every zone, a single bed `M140` |
| Bed zones | The card shows the zones as they lie on the bed and sets each with `SET_HEATER_TEMPERATURE` (see [Bed zones](#bed-zones)) |
| Several print heads | Each head's temperature, set one by one (`extruder`, `extruder1`, ...) |
| Fans | Every fan Klipper has, named by what it does. Part-cooling fans can be set (`M106`, `SET_FAN_SPEED` or `SET_PIN`); hotend and electronics fans are only shown, Klipper runs them |
| Filament sensor | Whether there is filament, and switching the sensor off and on (`SET_FILAMENT_SENSOR`) |
| Light | `SET_PIN` on every light pin (the Giga's `caselight`, and one per extra head) |
| Print speed | `M220` with the same percentages as Bambu's four speed modes |
| Skipping objects | `EXCLUDE_OBJECT` when the printer has `[exclude_object]` and the file names its objects (OrcaSlicer with *Exclude objects* on) |
| Moving the print head and bed, homing | `G91`/`G1`/`G90` and `G28`, refused while printing and before the axes are homed. Extruding needs the nozzle at 170 °C or more |
| Maintenance | Homing, `Z_TILT_ADJUST`, `QUAD_GANTRY_LEVEL`, `BED_MESH_CALIBRATE`, `SAVE_CONFIG`, motors off, firmware restart and the printer's own macros, as far as the printer has them (see [Maintenance](#maintenance)) |
| Clearing errors | `FIRMWARE_RESTART` when Klipper has shut down |
| Upload and print from the queue | `/server/files/upload`, then `printer.print.start` on the WebSocket (`/printer/print/start` without one) |
| File list, download, delete, storage | `/server/files/directory`, `/server/files/gcodes/...` |
| Cameras | Every webcam in `/server/webcams/list`, else `/webcam/?action=stream` and `?action=snapshot` (the Giga's list is empty, but its camera is there). See [Cameras](#cameras) |
| Klipper shutdown and print errors | Shown as printer errors with Klipper's message |

Remaining time comes from the slicer's estimate in the file's metadata when
there is one, else from the time printed and the progress, as Fluidd does.
Layers come from the G-code's `SET_PRINT_STATS_INFO` when it has them, else
from the nozzle height and the file's layer height. Z-hops are ignored, so a
new layer read from the height shows about 3 seconds after it starts.

## What doesn't

These stay off on a Klipper printer's card and their routes refuse it:

- AMS-style filament slots, filament drying, K-profiles, and Bambu's AI
  print options and calibration.
- A chamber heater, unless the printer has one (a `heater_generic` named
  `chamber`). The Giga has none.
- The skip-objects picture of the plate: the list of objects works, the image
  of which is where needs Bambu's plate files.
- Elegoo's power-loss recovery (`RESUME_INTERRUPTED`). It needs G-code that
  records the file and every layer's height, which only Elegoo's own slicer
  profile writes, and it is started from the printer's screen.
- 3MF plate previews of stored files. File thumbnails show when the slicer put
  them in the G-code and Moonraker found them; OrcaSlicer 2.5 files on the
  Giga have none.

## Bed zones

The Giga's 800 × 800 mm bed is heated in four zones: `heater_bed` at the front
left and `heater_generic heater_bed1`, `heater_bed2` and `heater_bed3` going
clockwise. The bed tile on the card shows them as a small map, lit where a
zone heats, and the hottest heating zone's temperature. Its popover sets all
zones at once or each on its own.

A print heats only the zones under the part (see below). Setting a zone by
hand is for warming the part of the bed you are about to use, or switching a
zone off.

## Several print heads

The Giga takes up to four print heads on one gantry, each with its own board:
`extruder` to `extruder3`, each with a hotend fan, a part-cooling fan on
`output_pin fan1` to `fan4` and a light. LayerPal reads which heads are fitted
from Klipper, so a second head shows on the card as soon as it is in
`printer.cfg`. The nozzle tile then shows every head's temperature and sets
each. The queue doesn't choose heads: the G-code does, as the slicer wrote it.

## Maintenance

The wrench on the card lists what the printer can run by hand:

- **Calibration**: homing, gantry levelling (`Z_TILT_ADJUST` or
  `QUAD_GANTRY_LEVEL`, whichever the printer has) and a bed mesh (when it has
  a probe).
- **System**: saving calibration results (`SAVE_CONFIG`, offered only when
  there are results to save), switching the motors off, restarting the
  firmware.
- **Macros**: the printer's own `[gcode_macro]`s, with their descriptions.
  Helpers aren't listed: names starting with `_`, G-, M- and T-code
  overrides, the print start, end, pause, resume and cancel macros, and the
  ones a model's profile hides.

Each asks before it runs, and none runs while printing. Moonraker answers a
G-code command only when it has finished, so a long one (a bed mesh takes
minutes on the Giga) is sent and left running. Until Klipper has finished it,
the list offers only the firmware restart, which stops it.

Klipper runs one command at a time, so a print the queue starts meanwhile waits
its turn. The job stays with the printer and isn't sent again.

## Files: 3MF or G-code in, G-code on the printer

Moonraker prints plain G-code, not Bambu's `.gcode.3mf`. When LayerPal uploads
a sliced 3MF, it takes the G-code out of it (`Metadata/plate_<n>.gcode`) and
stores that: `Bracket.3mf` becomes `Bracket.gcode`, and a 3MF with several
sliced plates becomes `Bracket_plate1.gcode`, `Bracket_plate2.gcode` and so on.
Starting `Bracket.3mf` plate 2 starts `Bracket_plate2.gcode`. A 3MF without
sliced G-code is refused.

A plain `.gcode` file works too, as the slicer exports it: upload it to the
library or drop it on the printer's card, and it is stored on the printer under
its own name. LayerPal reads the print time, filament, layer count, nozzle,
printer model and preview from the slicer's comments in it.

Uploads of `.gcode` files are accepted once a printer that prints them is added
(`DriverSpec.plain_gcode`). Bambu and FlashForge printers take G-code only in a
sliced 3MF, so a `.gcode` file can't be queued for one, by printer or by model,
and the dispatch checks again before it sends anything.

The Giga's bed is in four zones. Elegoo's start G-code heats the zones under
the part (`M140 T1 S60`), but OrcaSlicer sets the bed temperature again at the
second layer with a plain `M140 S60`, which heats every zone. When LayerPal
sends G-code to the printer, from a 3MF or a `.gcode` file, a plain
`M140`/`M190` above zero that comes after zoned commands goes only to the zones
still heated. A file that names no zone, and `M140 S0`, are left as they are.

The print's job name is the stored name without `.gcode` and without the
`_plate<n>`, which is what the queue and the archive match it by.

## The queue

A Klipper printer has no filament changer and reports no loaded filament, so
the queue prints on it whatever is loaded: jobs that ask for filament types or
colours aren't held for them, and no tray mapping is sent. This comes from the
driver's capabilities (`filament_status` is off), not from the brand.

A powered-off printer isn't connected, so LayerPal doesn't know its brand when
deciding whether switching it on with a smart plug would help a waiting job;
it judges it like any other printer then.

## Slicing for the Giga

Bambu Studio has no Giga profile. OrcaSlicer has one (*Elegoo OrangeStorm Giga
0.6 nozzle*, with its process and filament profiles), so slicing for the Giga
needs the OrcaSlicer sidecar (`orca-slicer-api`). A slice whose printer profile
is for the Giga (`printer_model` "Elegoo OrangeStorm Giga") always goes to the
OrcaSlicer sidecar, even when Settings → Slicer prefers Bambu Studio, so
Bambu printers can keep slicing with Bambu Studio on the same install. Set the
OrcaSlicer sidecar's address there (or `SLICER_API_URL`).

The sidecar's printer list only offers Bambu Lab profiles, so import the
Giga's printer, process and filament profiles, fully expanded (no `inherits`),
as local presets and slice with those. Keep the printer profile's name,
*Elegoo OrangeStorm Giga 0.6 nozzle*: the process and filament profiles list
it as the printer they fit. Set the bed type in the process: it decides the
bed temperature (High Temp or Textured PEI Plate: 60 °C for PLA; Cool Plate:
35 °C).

## Things to know

- Moonraker sends something at least every second while connected. After 30
  seconds of silence LayerPal shows the printer offline and reconnects, backing
  off from 2 seconds to a minute.
- Uploads go over HTTP with a timeout of a minute plus the time to send the file
  at 100 kB/s, so large files on slow Wi-Fi have room.

## Cameras

Klipper itself has no cameras: Moonraker keeps the list, from `[webcam
<name>]` sections in `moonraker.conf` or cameras added in Fluidd or Mainsail,
and a streamer (crowsnest, mjpg-streamer, camera-streamer) serves them,
usually behind nginx at `/webcam/`, `/webcam2/` and so on.

LayerPal shows every enabled camera Moonraker lists, in its order, by the
name given there. It reads MJPEG streams and JPEG snapshots: a camera served
over WebRTC or HLS is shown through its snapshot URL, and one with neither
(a web page) is left out. The rotation and flips set in Moonraker are
applied. A printer that lists none, like the Giga, gets its camera at
`/webcam/`. On the Giga, `/webcam2/` and `/webcam3/` already answer from
nginx (502, nothing behind them), so a second camera needs a second streamer
on the printer and, to be named, a `[webcam]` section.

The first camera is the main one: snapshots, Home Assistant, the plate check,
failure detection, timelapses and the camera wall use it, and the rotation set
on the printer in LayerPal turns it. When the printer has more than one, the
camera window and the camera overlay on the card have a camera picker. An
external camera set on the printer in LayerPal is listed too, first: it is
then the main camera, as on a Bambu printer.

The API: `GET /api/v1/printers/{id}/cameras` lists them (`id`, `kind`,
`name`, `rotation`, flips), and `?camera=<id>` on `/camera/stream` and
`/camera/snapshot` picks one.

## Adding another Klipper printer

Most Klipper printers need nothing added: LayerPal reads the printer's objects
(`/printer/objects/list`) and its `printer.cfg` settings (the `configfile`
object) when it connects, and finds:

| Klipper object | Shown as |
|---|---|
| `extruder`, `extruder1`, ... | Print heads 1, 2, ... |
| `heater_bed` | The bed |
| `heater_generic` with `chamber` in its name | A chamber heater |
| `temperature_sensor` with `chamber` in its name | The chamber temperature |
| `fan` | The part-cooling fan |
| `fan_generic`, `heater_fan`, `controller_fan`, `temperature_fan` | Fans: settable, hotend, electronics, and shown only |
| `output_pin` named like a light (`caselight`, `chamber_light`, `led`, ...) | The light |
| `filament_switch_sensor`, `filament_motion_sensor` | Filament sensors |
| `probe`, `bltouch`, `beacon`, `cartographer`, ... | A probe, which allows a bed mesh |
| `z_tilt`, `quad_gantry_level`, `exclude_object` | The matching maintenance actions, skipping objects |
| `gcode_macro` | Macros |

What Klipper can't say goes in a model profile in
`backend/app/services/klipper_models.py`:

- `bed_zones`: which heaters are zones of one bed, where each lies and the part
  of the bed it covers.
- `head_fan_pins`: output pins that are a print head's part-cooling fan, for
  printers whose `M106` sets a pin (the Giga's `fan1` to `fan4`).
- `light_pins`: light pins with names LayerPal doesn't guess.
- `hidden_macros`: macros not to offer, such as helpers the printer's screen
  runs.

Add the profile to `PROFILES`. Its name is then offered as a model in Add
Printer, and a printer with that model gets the profile. Record the printer's
answers for the tests the way `backend/tests/_fixtures/moonraker_giga/` does
(with made-up addresses and serials) and test discovery against them, as
`backend/tests/unit/services/test_klipper_hardware.py` does for the Giga.

## Endpoints

`/server/info`, `/printer/info`, `/machine/system_info`, `/printer/objects/list`,
`/printer/objects/query` (once with `configfile=settings` on connecting), the
WebSocket at `/websocket`, `/printer/print/start|pause|resume|cancel`,
`/printer/gcode/script`, `/printer/firmware_restart`,
`/server/files/upload`, `/server/files/directory`, `/server/files/metadata`,
`/server/files/gcodes/<path>` (GET and DELETE) and `/server/webcams/list`.

Recorded answers from a Giga, with made-up addresses, are in
`backend/tests/_fixtures/moonraker_giga/`.
