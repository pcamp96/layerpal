# LayerPal Windows Installer

Builds a self-contained Windows installer (`.exe`) for LayerPal: embedded
Python 3.13 distribution + pre-built frontend + NSSM-supervised Windows
service. No Python or Node installation required on the target machine.
It comes from Bambuddy's installer and works the same way.

## Architecture

- **Install target:** `C:\Program Files\LayerPal\`
- **Data target:** `C:\ProgramData\LayerPal\data\` (preserved on uninstall)
- **Logs target:** `C:\ProgramData\LayerPal\logs\`
- **Service:** `LayerPal`, registered via NSSM, runs as `LocalSystem`, autostart on boot
- **Service command:** `python.exe -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000 --loop asyncio` (`--loop asyncio` avoids a uvloop TLS bug that can truncate VP FTP uploads, #1896)
- **Bundled binaries:** Python 3.13 embeddable, NSSM, ffmpeg static build
- **AppId:** `{F5B1A229-2FF5-4623-B7D4-E8AAF901E697}`. Never reuse Bambuddy's
  (`{8C9C9E1A-7C5A-4F2A-9F1B-BAMBUDDY00001}`), or Windows would treat LayerPal
  and Bambuddy as two versions of one app.

Browser is the UI. Start Menu shortcut opens `http://localhost:8000`.

## Moving from Bambuddy

LayerPal uses Bambuddy's data format unchanged (the database is still
`bambuddy.db`, and LayerPal's startup migrations bring an older Bambuddy
schema forward). So Setup can bring a Bambuddy install across:

- **When it's offered:** `C:\ProgramData\Bambuddy\data\` holds a database and
  `C:\ProgramData\LayerPal\data\` doesn't. An upgrade or reinstall of
  LayerPal never imports, so it can't overwrite LayerPal data.
- **The choices:** copy (the default; Bambuddy keeps its data, at the cost of
  a second copy of the archive), move (instant, no extra space, Bambuddy is
  left without data), or don't import.
- **The Bambuddy service:** if one is registered, Setup stops it and sets it
  to Disabled, because both apps listen on port 8000. This happens even when
  you don't import. Bambuddy itself stays installed; uninstall it from
  Settings > Apps when you're happy with LayerPal. It keeps its data folder
  on uninstall, as LayerPal does.
- **If the copy fails:** Setup stops before installing anything, removes
  the partial copy, turns the Bambuddy service back on and starts it, and
  points to the robocopy log at
  `C:\ProgramData\LayerPal\logs\bambuddy-import.log`.
- **Silent installs:** `/BAMBUDDY=copy` (the default), `/BAMBUDDY=move` or
  `/BAMBUDDY=skip`, for example
  `layerpal-windows-x64-setup.exe /VERYSILENT /BAMBUDDY=move`.

All of this lives in the `[Code]` section of `layerpal.iss`, run from
`PrepareToInstall` so the data is in place before the LayerPal service first
starts.

People on Docker or a source install move across by pointing LayerPal at
Bambuddy's data folder, or by restoring a Bambuddy backup in
Settings > Backup. See the main README.

## Build prerequisites

The build runs on Windows (or in a Windows GitHub Actions runner). Cross-
building from Linux is possible via Wine but not officially supported.

- Windows 10/11 x64 (or `windows-latest` GitHub Actions runner)
- Python 3.11+ (for running `build.py`; the embedded Python that ships
  in the installer is downloaded fresh by the build script)
- Node.js 22 LTS + npm (for building the frontend bundle)
- [Inno Setup 6](https://jrsoftware.org/isdl.php) (for compiling
  `layerpal.iss` → `.exe`)

The build script downloads everything else automatically (embedded Python,
ffmpeg); NSSM is vendored under `vendor/`.

## Build steps

```cmd
:: From the repo root on a Windows machine
cd installers\windows
python build.py
"C:\Program Files (x86)\Inno Setup 6\ISCC.exe" layerpal.iss
```

Output: `installers\windows\build\output\layerpal-<version>-windows-x64-setup.exe`.
Set `INSTALLER_VERSION` to override the version `build.py` reads from
`backend/app/core/config.py`.

## Signing

Release builds are Authenticode-signed with Azure Artifact Signing (formerly
Trusted Signing) as Campanale LLC: account `personal-signing`, certificate
profile `campanale-llc`, endpoint `https://eus.codesigning.azure.net/`. The
workflow logs in to Azure with OpenID Connect, so the repository holds no
Azure secret. It needs:

- A `release` environment in the repository, holding the variables
  `AZURE_CLIENT_ID` and `AZURE_TENANT_ID`: the Entra app registration with
  the **Artifact Signing Certificate Profile Signer** role on the signing
  account (the same app the Laser Workshop desktop build uses). Don't add
  required reviewers to the environment, or the daily build waits for
  approval every night.
- A federated credential on that app for the subject
  `repo:pcamp96/layerpal:environment:release`.

A local build is unsigned. Windows SmartScreen shows "Windows protected your
PC" on first run; click **More info** → **Run anyway**.

## CI build

`.github/workflows/windows-installer.yml` builds and signs the installer.
`.github/workflows/release.yml` calls it for every stable, beta and daily
release and attaches the result to the GitHub release. Stable and beta
releases also get an unversioned `layerpal-windows-x64-setup.exe`, so this
link always serves the newest stable installer:

https://github.com/pcamp96/layerpal/releases/latest/download/layerpal-windows-x64-setup.exe

Run the workflow by hand (Actions → Windows Installer → Run workflow) to
test a build; tick **sign** to test signing too.

## Known limitations / open questions

- **VP feature on Windows:** the Virtual Printer needs to bind 322/990/8883
  (privileged ports). Service runs as LocalSystem which can bind these
  ports, but the user's Windows Firewall will prompt on first VP enable.
- **Spoolman:** not bundled. Users who want Spoolman install it
  separately; internal inventory mode is the default on Windows.
- **Bundle size:** roughly 250–350MB installed (mostly opencv + ffmpeg +
  matplotlib).
- **Uninstaller signature:** only the setup `.exe` is signed. Inno Setup
  writes `unins000.exe` at install time, so signing it would mean running
  the signer from inside ISCC (`SignTool=` with `SignedUninstaller=yes`).
