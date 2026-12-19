<p align="center">
  <img src="docs/brand/layerpal-banner.svg" alt="LayerPal: every printer in your farm, whatever the brand" width="100%">
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-12a594?style=flat-square" alt="License: AGPL-3.0"></a>
  <a href="https://github.com/maziggy/bambuddy"><img src="https://img.shields.io/badge/fork_of-Bambuddy-2a3236?style=flat-square" alt="Fork of Bambuddy"></a>
  <a href="https://github.com/pcamp96/layerpal-ios"><img src="https://img.shields.io/badge/iPhone_app-LayerPal-12a594?style=flat-square&logo=apple&logoColor=white" alt="LayerPal for iPhone"></a>
</p>

<p align="center">
  <a href="#supported-printers">Supported printers</a> ·
  <a href="#get-started">Get started</a> ·
  <a href="#the-layerpal-app">iPhone app</a> ·
  <a href="#adding-a-printer-brand">Add a brand</a> ·
  <a href="#license-and-credit">License and credit</a>
</p>

---

LayerPal is a self-hosted manager for a 3D printer farm: live status, cameras, a print queue, archives, spool inventory, notifications and maintenance, all on your own server with no cloud account. It's for farms that run more than one brand. Bambu Lab, FlashForge and Klipper (Moonraker) printers work today, with Elegoo and others being added.

> [!NOTE]
> **LayerPal is a fork of [Bambuddy](https://github.com/maziggy/bambuddy)** by [maziggy](https://github.com/maziggy) and its contributors. Almost everything here is their work. Bambuddy supports Bambu Lab printers only and doesn't accept other brands, so LayerPal exists to add them. It isn't affiliated with or endorsed by the Bambuddy project or Bambu Lab.
>
> **Report LayerPal problems [here](https://github.com/pcamp96/layerpal/issues), not to Bambuddy.** If you only run Bambu printers, use Bambuddy: it's the original, gets updates first, and has a live demo, installers and support.

## Supported printers

| Brand | Models | Status |
|---|---|---|
| Bambu Lab | X1, X1 Carbon, X1E, X2D, H2D, H2D Pro, H2C, H2S, H3C, P1P, P1S, P2S, A1, A1 Mini, A2L | **Full support**, everything Bambuddy does |
| FlashForge | Creator 5 Pro | **Works**: live status and ETA, camera, pause, resume and stop, temperatures, light, print speed, and listing and uploading files. Its LAN API can't download, delete or preview files, and it has no AMS |
| Klipper (Moonraker) | Elegoo OrangeStorm Giga; other Klipper printers by model name | **Works**: live status, progress, layers and ETA, camera, pause, resume and cancel, nozzle and bed temperatures, light, print speed, and uploading, listing, downloading and deleting files. A queued 3MF is stored as its G-code. No AMS or chamber heater |
| Elegoo | Centauri | **Planned** |
| xact90 | | **Planned** |

Each printer is saved with its brand, and a driver for that brand talks to it. Features a brand can't support, like Bambu's AMS or K-profiles on a FlashForge, stay off for that printer instead of sending it commands it won't understand.

Want a brand that isn't listed? [Open an issue](https://github.com/pcamp96/layerpal/issues) with the model and how it talks to the network (MQTT, HTTP, a TCP protocol, Moonraker...), or see [Adding a printer brand](#adding-a-printer-brand).

## What you get

Everything Bambuddy offers, including:

- **Monitoring and control**: live status, temperatures, progress and camera feeds for the whole farm, plus pause, resume, stop, lights and speed.
- **Print queue and scheduling**: send jobs to a specific printer or the first free one, with plate-clear checks between jobs.
- **Print archive**: every print saved with its file, thumbnail, filament used, time and cost.
- **Spool inventory**: built in, or synced with Spoolman.
- **Notifications**: Home Assistant, Discord, Telegram, ntfy, email, webhooks and more, with a photo of the finished print.
- **Library and projects**: your models and files in one place, with MakerWorld import.
- **Maintenance, stats and multi-user access** with roles and permissions.

LayerPal has no manual of its own yet. For features it inherited, read [Bambuddy's documentation](https://wiki.bambuddy.cool); LayerPal works the same way. On non-Bambu printers some features are limited; the table above says what each brand supports.

## Get started

LayerPal ships a Docker image and a signed Windows installer with every [release](https://github.com/pcamp96/layerpal/releases). Pick a channel:

| Channel | What it is | Docker tag |
|---|---|---|
| Stable | Tested releases | `latest` |
| Beta | Releases being tested, and every stable one | `beta` |
| Daily | Built each night from `main` when it has changed | `daily` |

Each release also has its own version tag, such as `1.3.3b1`. A `main` tag tracks every push to `main` and is meant for testing. To update a running install, see [UPDATING.md](UPDATING.md).

**Docker**

```bash
docker run -d --name layerpal --network host   -v layerpal_data:/app/data -v layerpal_logs:/app/logs   ghcr.io/pcamp96/layerpal:latest
```

Or take [`docker-compose.yml`](docker-compose.yml), replace its `build:` section with `image: ghcr.io/pcamp96/layerpal:latest`, and run `docker compose up -d`. Then open **http://localhost:8000** and add your printers.

**Windows**

Download `layerpal-windows-x64-setup.exe` from the [latest release](https://github.com/pcamp96/layerpal/releases/latest). It installs LayerPal as a Windows service on port 8000 and is signed by Campanale LLC.

**Linux and macOS (native)**

```bash
curl -fsSL https://raw.githubusercontent.com/pcamp96/layerpal/main/install/install.sh -o install.sh
chmod +x install.sh && ./install.sh
```

The script installs LayerPal to `/opt/layerpal` and runs it as the `layerpal` service (a launchd agent on macOS). If it finds a Bambuddy install, it offers to import its data. Run `./install.sh --help` for unattended options.

**From source**

You need Python 3.11+ and Node.js 22+.

```bash
git clone https://github.com/pcamp96/layerpal.git
cd layerpal
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.lock
cd frontend && npm ci && npm run build && cd ..
uvicorn backend.app.main:app --host 0.0.0.0 --port 8000 --loop asyncio
```

**Moving from Bambuddy**

LayerPal reads Bambuddy's data as is: logins, printers, archive, spools and settings all come across, and your printers stay Bambu printers. Stop Bambuddy first, since both use port 8000.

- **Windows installer:** Setup finds your Bambuddy data and offers to copy or move it into LayerPal. It turns off the Bambuddy service and leaves Bambuddy installed, so you can go back.
- **Docker:** stop the Bambuddy container and mount its data volume or folder at `/app/data` in LayerPal. To keep Bambuddy's copy untouched, copy the folder and mount the copy.
- **Anywhere:** in Bambuddy, make a backup in Settings > Backup. In LayerPal, restore it from the same page.

**Printer setup**

- **Bambu Lab**: turn on LAN-only mode and Developer Mode on the printer. [Bambuddy's documentation](https://wiki.bambuddy.cool) explains both; LayerPal works the same way.
- **FlashForge Creator 5 Pro**: choose FlashForge as the brand in Add Printer, then give it its IP address, its serial number, and its LAN check code in the access code field. LayerPal talks to it over its LAN HTTP API on port 8898 and reads the camera on port 8080. See [docs/flashforge-local-api.md](docs/flashforge-local-api.md).
- **Klipper printers (Moonraker)**, such as the Elegoo OrangeStorm Giga: choose Klipper (Moonraker) as the brand in Add Printer and give it the printer's IP address. The serial number and access code can stay empty: LayerPal reads an id from the printer, and the access code is only for a Moonraker API key. See [docs/klipper-moonraker.md](docs/klipper-moonraker.md).
- **Every other brand** (Prusa, Elegoo Centauri, Creality, Snapmaker, Anker...): needs a driver, and you can write one. See below.

## The LayerPal app

[LayerPal for iPhone](https://github.com/pcamp96/layerpal-ios) puts your whole farm on your Lock Screen. It shows every running print in one Live Activity and sends push alerts when a print finishes, fails or needs you. It also has a camera wall, printer controls, and your queue, spools and archives. It's in TestFlight beta; see [layerpal.campanale.me](https://layerpal.campanale.me). An Android app is planned.

The app works with LayerPal and with stock Bambuddy servers.

## Adding a printer brand

LayerPal is meant to run your printers whatever the brand, and new brands come from people who own the printers. If yours isn't supported, [CONTRIBUTING.md](CONTRIBUTING.md#adding-a-printer-brand) walks through writing its driver, and the [new printer brand issue template](https://github.com/pcamp96/layerpal/issues/new?template=printer_brand.yml) is the place to start.

Brands plug in through the driver layer in [`backend/app/services/printer_drivers/`](backend/app/services/printer_drivers):

- **[`base.py`](backend/app/services/printer_drivers/base.py)** is the contract. A driver connects, reports into the shared `PrinterState`, and handles start, stop, pause and resume, status refreshes, upload windows and its traffic log. It also declares a `PrinterCapabilities` saying what the brand supports.
- **[`registry.py`](backend/app/services/printer_drivers/registry.py)** maps a vendor key, such as `"flashforge"`, to a `DriverSpec` with three functions: `create` builds a driver, `probe` tests a connection before the printer is saved, and `capabilities` says what a model can do. Its `models` list fills the model menu in the Add Printer form, where every registered brand appears automatically, and its flags say whether the form needs a serial number and access code and whether the address may carry a port. A driver can also give `files` (a `PrinterFiles` store for printers without Bambu's FTPS) and `camera` (an HTTP camera), which the file manager, the queue's uploads and the camera views use.
- **[`bambu.py`](backend/app/services/printer_drivers/bambu.py)** is the reference driver. It wraps Bambuddy's MQTT client.

Brand-specific features stay outside the contract. Code that needs Bambu's AMS, HMS or K-profiles asks `printer_manager.get_client()`, which only returns Bambu clients, so those features can't reach a printer of another brand. `GET /api/v1/printers/vendors` lists the brands a server has drivers for.

## Staying in sync with Bambuddy

LayerPal follows Bambuddy closely and merges its releases regularly, so fixes and features made upstream reach LayerPal too. Changes stay small and contained so those merges stay easy. LayerPal's own work lives mostly in the driver layer and per-brand modules, not spread through Bambuddy's code.

## License and credit

LayerPal is licensed under the **[GNU Affero General Public License v3.0](LICENSE)**, the same license as Bambuddy.

- **Original work:** [Bambuddy](https://github.com/maziggy/bambuddy), copyright maziggy and the Bambuddy contributors, under AGPL-3.0.
- **Modifications:** LayerPal changes, copyright Patrick Campanale, from December 2026, under AGPL-3.0. The git history shows every change made on top of Bambuddy.

If you run a modified LayerPal for other people to use over a network, AGPL-3.0 requires you to offer them its source code.

The LayerPal iPhone app is a separate project under the MIT license.

If LayerPal is useful to you, please also [support Bambuddy](https://github.com/sponsors/maziggy). LayerPal wouldn't exist without it.
