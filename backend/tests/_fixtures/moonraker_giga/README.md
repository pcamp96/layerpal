# Moonraker answers from an Elegoo OrangeStorm Giga

Recorded from a Giga (Klipper v0.11, Moonraker v0.7.1, API 1.0.5) while it was
idle, then made safe to publish:

- addresses changed to documentation values: IPv4 `192.0.2.72`, MAC
  `02:00:5e:00:53:4a` and the IPv6 link-local address made from that MAC
- file names in the job history and file lists replaced
- `printer_objects_query_idle.json` without the `configfile` object (the whole
  printer.cfg)
- `websocket_idle.json` without Moonraker's process-stat messages

| File | Request |
|---|---|
| `server_info.json` | `GET /server/info` |
| `printer_info.json` | `GET /printer/info` |
| `machine_system_info.json` | `GET /machine/system_info` (blank CPU serial, `wlan0` the only MAC) |
| `printer_objects_list.json` | `GET /printer/objects/list` |
| `printer_objects_query_idle.json` | `GET /printer/objects/query` for every object |
| `printer_objects_query_configfile.json` | `GET /printer/objects/query?configfile=settings`, cut down to the heaters, fans, pins, sensors, probe, steppers and macros (no board ids, macros without their G-code) |
| `server_webcams_list.json` | `GET /server/webcams/list` (empty, though the camera is at `/webcam/`) |
| `server_history_list.json` | `GET /server/history/list` |
| `server_files_directory_gcodes.json` | `GET /server/files/directory?path=gcodes` |
| `server_files_list_gcodes.json` | `GET /server/files/list?root=gcodes` |
| `server_files_metadata.json` | `GET /server/files/metadata` of an OrcaSlicer 2.5 file (no estimate, no thumbnails) |
| `websocket_idle.json` | The WebSocket: identify reply, subscribe reply, then status updates |

Fixtures of a print in progress aren't here yet; the tests build those
updates themselves (`tests/unit/services/test_klipper_local.py`).
