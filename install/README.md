# LayerPal Installation Scripts

Interactive installation scripts for LayerPal with support for both native and Docker deployments.

## Quick Start

### Docker Installation (Recommended)

**Linux/macOS:**
```bash
curl -fsSL https://raw.githubusercontent.com/pcamp96/layerpal/main/install/docker-install.sh -o docker-install.sh && chmod +x docker-install.sh && ./docker-install.sh
```

**Windows (Command Prompt or PowerShell):**
```cmd
powershell -ExecutionPolicy Bypass -Command "iwr -useb https://raw.githubusercontent.com/pcamp96/layerpal/main/install/docker-install.ps1 -OutFile docker-install.ps1; .\docker-install.ps1"
```

> Requires Docker Desktop running. Printer auto-discovery is unavailable in Docker Desktop — add printers manually by IP.

### Native Installation

**Linux/macOS:**
```bash
curl -fsSL https://raw.githubusercontent.com/pcamp96/layerpal/main/install/install.sh -o install.sh && chmod +x install.sh && ./install.sh
```

### Windows Native Installation

Download `layerpal-windows-x64-setup.exe` from the [latest release](https://github.com/pcamp96/layerpal/releases/latest). It installs LayerPal as a Windows service on port 8000. See [`installers/windows`](../installers/windows/README.md) for how it works and its silent-install switches.

---

## Moving from Bambuddy

LayerPal reads Bambuddy's data as is (the database keeps its name, `bambuddy.db`), so every installer can bring a Bambuddy install across. LayerPal installs next to Bambuddy, never over it:

- **What is found:** `install.sh` looks at the `bambuddy` systemd service (or the `com.bambuddy.app` launch agent on macOS) for its data directory, then at `/opt/bambuddy/data` (and `~/bambuddy/data` on macOS). The Docker scripts look at the `bambuddy` container's `/app/data` mount, then at a `bambuddy_data` volume, then (Linux) at `/opt/bambuddy/data`.
- **The choices:** copy (the default; Bambuddy keeps its own copy), move (Bambuddy is left without data) or skip. Pass `--bambuddy copy|move|skip` (`-Bambuddy` in PowerShell) or set `LAYERPAL_BAMBUDDY=copy|move|skip` for unattended installs, the same choices as the Windows installer's `/BAMBUDDY=` switch. `--bambuddy-data` points at a data directory (or, for Docker, a volume) the search doesn't find.
- **Bambuddy is stopped:** both apps use port 8000, so the Bambuddy service is stopped and disabled, or the Bambuddy container stopped with its restart policy turned off. On a skip the scripts ask first. Bambuddy stays installed; the scripts print how to turn it back on.
- **LayerPal data is never overwritten:** if LayerPal already has a `bambuddy.db`, nothing is imported. A copy that fails removes its half-copied database and leaves Bambuddy's data untouched.

`update.sh` only updates LayerPal. Run in a Bambuddy install, it stops and tells you to run `install.sh` instead.

---

## Scripts Overview

| Script | Platform | Method |
|--------|----------|--------|
| `install.sh` | Linux, macOS | Native (Python venv) |
| `docker-install.sh` | Linux, macOS | Docker |
| `docker-install.ps1` | Windows (Docker Desktop) | Docker |
| `update.sh` | Linux (systemd) | Native update helper |
| `update_macos.sh` | macOS (launchd) | Native update helper |

---

## Native Installation Scripts

### `install.sh` (Linux/macOS)

Installs LayerPal with Python virtual environment and optional systemd/launchd service.

**Supported Systems:**
- Debian/Ubuntu (apt)
- RHEL/Fedora/CentOS (dnf/yum)
- Arch Linux (pacman)
- openSUSE (zypper)
- macOS (Homebrew)

**Options:**
```
--path PATH        Installation directory (default: /opt/layerpal, ~/layerpal on macOS)
--port PORT        Port to listen on (default: 8000)
--tz TIMEZONE      Timezone (default: system timezone)
--data-dir PATH    Data directory (default: INSTALL_PATH/data)
--log-dir PATH     Log directory (default: INSTALL_PATH/logs)
--debug            Enable debug mode
--log-level LEVEL  Log level: DEBUG, INFO, WARNING, ERROR (default: INFO)
--no-service       Skip systemd/launchd service setup
--bambuddy MODE    Existing Bambuddy data: copy (default), move or skip
--bambuddy-data PATH  Bambuddy data directory to import
--yes, -y          Non-interactive mode, accept defaults
```

**Examples:**
```bash
# Interactive installation
./install.sh

# Unattended with custom settings
./install.sh --path /srv/layerpal --port 3000 --tz America/New_York --yes

# Minimal unattended
./install.sh -y

# Unattended, start LayerPal empty even if Bambuddy is installed
./install.sh -y --bambuddy skip

# Skip service setup
./install.sh --no-service -y
```

---

## Docker Installation Scripts

### `docker-install.sh` (Linux/macOS)

Installs LayerPal using Docker containers. The image is `ghcr.io/pcamp96/layerpal`: `latest` is the stable release, and `beta`, `daily` and `main` follow newer code.

**Options:**
```
--path PATH        Installation directory (default: /opt/layerpal)
--port PORT        Port to expose (default: 8000)
--tz TIMEZONE      Timezone (default: system timezone)
--build            Build from source instead of using pre-built image
--bambuddy MODE    Existing Bambuddy data: copy (default), move or skip
--bambuddy-data SRC  Bambuddy data to import: a Docker volume or host directory
--yes, -y          Non-interactive mode, accept defaults
```

**Examples:**
```bash
# Interactive installation
./docker-install.sh

# Unattended with custom settings
./docker-install.sh --path /srv/layerpal --port 3000 --tz Europe/Berlin --yes

# Build from source
./docker-install.sh --build --yes
```

### `docker-install.ps1` (Windows)

PowerShell mirror of `docker-install.sh` for Windows + Docker Desktop. Verifies
Docker Desktop is running, downloads `docker-compose.yml`, rewrites it to use
port mappings instead of host networking (Docker Desktop doesn't support host
networking), and starts the container.

**Requirements:**
- Docker Desktop installed and running ([download](https://www.docker.com/products/docker-desktop))
- PowerShell 5.1+ (ships with Windows 10/11) or PowerShell 7+

**Parameters:**
```
-InstallPath PATH    Installation directory (default: %USERPROFILE%\layerpal)
-Port PORT           Port to expose (default: 8000)
-TimeZone TZ         IANA timezone (default: derived from Get-TimeZone or UTC)
-Build               Build from source instead of pulling pre-built image
-Bambuddy MODE       Existing Bambuddy data: copy (default), move or skip
-BambuddyData SRC    Bambuddy data to import: a Docker volume or host folder
-Yes                 Non-interactive mode, accept defaults
-Help                Show full help (Get-Help)
```

**Examples:**
```powershell
# Interactive
.\docker-install.ps1

# Unattended
.\docker-install.ps1 -InstallPath C:\layerpal -Port 8080 -TimeZone Europe/Berlin -Yes

# Build from source
.\docker-install.ps1 -Build -Yes
```

> **Limitations on Windows / Docker Desktop:** Printer auto-discovery (SSDP)
> does not work — add printers manually by IP. The Virtual Printer feature
> requires manually uncommenting the relevant port mappings in
> `docker-compose.yml` (the script leaves them commented because most users
> don't need them).

---

## Configuration Options

All scripts support these configuration options:

| Option | Description | Default |
|--------|-------------|---------|
| Install Path | Where LayerPal is installed | `/opt/layerpal` (Linux/Docker) |
| Port | HTTP port for web interface | `8000` |
| Timezone | Server timezone | System timezone or `UTC` |
| Data Directory | Database and archives | `INSTALL_PATH/data` |
| Log Directory | Application logs | `INSTALL_PATH/logs` |
| Debug Mode | Enable verbose logging | `false` |
| Log Level | INFO, WARNING, ERROR, DEBUG | `INFO` |

---

## Post-Installation

### Accessing LayerPal

After installation, open your browser to:
```
http://localhost:8000
```

Or use the port you specified during installation.

### Service Management

**Linux (systemd):**
```bash
sudo systemctl status layerpal    # Check status
sudo systemctl start layerpal     # Start
sudo systemctl stop layerpal      # Stop
sudo systemctl restart layerpal   # Restart
sudo journalctl -u layerpal -f    # View logs
```

**macOS (launchd):**
```bash
launchctl list | grep layerpal                                  # Check status
launchctl load ~/Library/LaunchAgents/com.layerpal.app.plist    # Start
launchctl unload ~/Library/LaunchAgents/com.layerpal.app.plist  # Stop
```

**Windows (service):**
```powershell
Get-Service LayerPal        # Check status
Start-Service LayerPal      # Start
Stop-Service LayerPal       # Stop
Restart-Service LayerPal    # Restart
```

**Docker:**
```bash
docker compose ps           # Check status
docker compose up -d        # Start
docker compose down         # Stop
docker compose restart      # Restart
docker compose logs -f      # View logs
```

### Updating

**Native installation (Linux):**
```bash
curl -fsSL https://raw.githubusercontent.com/pcamp96/layerpal/main/install/update.sh -o update.sh
chmod +x update.sh
sudo ./update.sh
```

On macOS, use `update_macos.sh` the same way, without `sudo`.

The updater performs:
- Root permission check (fails fast before any work)
- A check that the install is LayerPal, not Bambuddy (see [Moving from Bambuddy](#moving-from-bambuddy))
- Optional built-in backup API call (`/api/v1/settings/backup`) before update
- Keeps only the newest 5 local backup ZIP files
- Local-change warning + confirmation before `git reset --hard`
- If remote has no new commits, updater exits early without stopping the service
- Service stop/start with code rollback + service restart attempt if update fails

Useful environment overrides:
```bash
# Typical native install defaults
INSTALL_DIR=/opt/layerpal SERVICE_NAME=layerpal sudo ./update.sh

# Require backup to succeed (abort update if backup fails)
BACKUP_MODE=require sudo ./update.sh

# Skip backup API call
BACKUP_MODE=skip sudo ./update.sh

# Auth-enabled instances: provide API key for backup endpoint
# (the old BAMBUDDY_API_KEY / BAMBUDDY_API_URL names still work)
LAYERPAL_API_KEY=bb_xxx BACKUP_MODE=require sudo ./update.sh
```

**Docker (pre-built image):**
```bash
cd /opt/layerpal
docker compose pull
docker compose up -d
```

**Docker (from source):**
```bash
cd /opt/layerpal
git pull
docker compose up -d --build
```

**Windows (native):** run the newer `layerpal-windows-x64-setup.exe` over the existing install. Your data in `C:\ProgramData\LayerPal` is kept.

---

## Troubleshooting

### Permission Denied (Linux)
Run with `sudo` or ensure your user has appropriate permissions:
```bash
sudo ./install.sh
```

### Docker: Printer Discovery Not Working
Docker Desktop for macOS doesn't support host networking. Add printers manually by IP address in the LayerPal web interface.

### Service Won't Start
Check logs for errors:
```bash
# Linux
sudo journalctl -u layerpal -n 50

# Docker
docker compose logs layerpal
```

### Port Already in Use
Bambuddy uses port 8000 too. The installers stop it for you; if it was started again, stop it (`sudo systemctl disable --now bambuddy`, or `docker stop bambuddy`). Otherwise choose a different port during installation or stop the conflicting service:
```bash
# Find what's using port 8000
sudo lsof -i :8000  # Linux/macOS
```

```powershell
# Windows
Get-NetTCPConnection -LocalPort 8000 -State Listen
```

---

## Requirements

### Native Installation
- Python 3.11+ (automatically installed if missing; on Ubuntu 22.04, whose own `python3` is 3.10, the installer adds the `python3.11` package)
- Node.js 22.12+ (automatically installed if missing or older; an update only warns about an older one)
- Git (automatically installed if missing)
- ~500MB disk space

### Docker Installation
- Docker Engine 20+ or Docker Desktop
- ~1GB disk space (includes image)

---

## Support

- **Issues:** https://github.com/pcamp96/layerpal/issues (report LayerPal problems here, not to Bambuddy)
- **Documentation:** features LayerPal inherited from Bambuddy are covered by the [Bambuddy wiki](https://wiki.bambuddy.cool)
