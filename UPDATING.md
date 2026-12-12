# Updating LayerPal

Take a backup first: Settings > Backup > **Create Backup** downloads a ZIP with
the database and all stateful folders. `update.sh` makes one for you; Docker and
manual updates don't.

Database schema migrations run automatically on startup, whichever way you
installed.

Pick the section that matches how LayerPal was installed.

---

## Docker

```bash
# 1. Check your compose file. The image line should read one of:
#      image: ghcr.io/pcamp96/layerpal:latest   (stable)
#      image: ghcr.io/pcamp96/layerpal:beta     (beta)
#      image: ghcr.io/pcamp96/layerpal:daily    (daily)
#    If it pins a version tag such as :1.3.3b1, change the tag first.

# 2. Pull and restart
docker compose pull
docker compose up -d
```

If your `docker-compose.yml` is old, compare it with the current one, since
releases sometimes add ports, capabilities or an optional Postgres block:

```bash
curl -fsSL https://raw.githubusercontent.com/pcamp96/layerpal/main/docker-compose.yml \
  -o docker-compose.yml.new
# Diff against yours, merge by hand, then:
docker compose up -d
```

---

## Windows installer

Download the newest `layerpal-windows-x64-setup.exe` from
[Releases](https://github.com/pcamp96/layerpal/releases/latest) and run it.
It updates the installed copy in place and keeps your data.

---

## Native install (`install.sh` or `git clone`)

Both leave a git working tree in the install folder, so they update the same
way:

```bash
sudo /opt/layerpal/install/update.sh
```

`update.sh` stops the service, backs up the database through the built-in
backup API, fast-forwards to `origin/main`, installs Python dependencies,
rebuilds the frontend and restarts the service. If any step fails, it rolls
back. On macOS, run `install/update_macos.sh` instead.

### Doing it by hand

```bash
cd /opt/layerpal
sudo systemctl stop layerpal
sudo -u layerpal git fetch origin
sudo -u layerpal git reset --hard origin/main
sudo -u layerpal venv/bin/pip install -r requirements.lock
sudo systemctl start layerpal
```

Replace `/opt/layerpal` with your install path if it's different.

---

## Installed from a ZIP or tarball

These installs have no `.git` folder, so neither `update.sh` nor `git pull`
works. Reinstall:

```bash
# 1. Back up your data
sudo systemctl stop layerpal
sudo tar czf ~/layerpal-backup.tgz -C /opt/layerpal \
  data bambuddy.db bambuddy.db-shm bambuddy.db-wal \
  virtual_printer archive projects icons .env 2>/dev/null || true

# 2. Remove the old install and reinstall with install.sh
sudo rm -rf /opt/layerpal
curl -fsSL https://raw.githubusercontent.com/pcamp96/layerpal/main/install/install.sh \
  -o /tmp/install.sh && sudo bash /tmp/install.sh --path /opt/layerpal

# 3. Restore your data
sudo systemctl stop layerpal
sudo tar xzf ~/layerpal-backup.tgz -C /opt/layerpal
sudo systemctl start layerpal
```

The database file keeps its Bambuddy name, `bambuddy.db`.

---

## Coming from Bambuddy

Updating doesn't apply: install LayerPal and bring your data across. See
[Moving from Bambuddy](README.md#get-started) in the README.
