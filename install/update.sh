#!/usr/bin/env bash
set -Eeuo pipefail

INSTALL_DIR="${INSTALL_DIR:-/opt/layerpal}"
SERVICE_NAME="${SERVICE_NAME:-layerpal}"
BRANCH="${BRANCH:-}"
VENV_PIP="${VENV_PIP:-$INSTALL_DIR/venv/bin/pip}"
FRONTEND_DIR="${FRONTEND_DIR:-$INSTALL_DIR/frontend}"
BACKUP_DIR="${BACKUP_DIR:-$INSTALL_DIR/backups}"
# LAYERPAL_API_URL / LAYERPAL_API_KEY; the old BAMBUDDY_API_* names still work.
LAYERPAL_API_URL="${LAYERPAL_API_URL:-${BAMBUDDY_API_URL:-http://127.0.0.1:8000/api/v1}}"
LAYERPAL_API_KEY="${LAYERPAL_API_KEY:-${BAMBUDDY_API_KEY:-}}"
BACKUP_MODE="${BACKUP_MODE:-auto}" # auto|require|skip
BACKUP_KEEP_COUNT=5
FORCE="${FORCE:-0}"

SERVICE_STOPPED=0
CODE_UPDATED=0
old_commit=""

log() {
  printf '[layerpal-update] %s\n' "$*"
}

warn() {
  printf '[layerpal-update] WARNING: %s\n' "$*" >&2
}

die() {
  printf '[layerpal-update] ERROR: %s\n' "$*" >&2
  exit 1
}

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "Missing required command: $1"
}

# Node 20 reached its end of life in April 2026, and the frontend toolchain asks
# for 22.12. The build still runs on 20.19, so an older Node only warns here:
# upgrading a system package belongs to the admin, not to an update.
warn_old_node() {
  local version major minor
  version="$(node --version 2>/dev/null | sed 's/^v//')" || return 0
  major="${version%%.*}"
  minor="$(echo "$version" | cut -d. -f2)"
  if [ -n "$major" ] && { [ "$major" -lt 22 ] || { [ "$major" -eq 22 ] && [ "${minor:-0}" -lt 12 ]; }; }; then
    warn "Node.js v$version is older than 22.12, which LayerPal now needs (Node 20 is out of support); install Node.js 22 from https://nodejs.org/. The build continues for now."
  fi
}

cleanup_old_backups() {
  local -a backup_files
  local max_count="$1"

  [ "$max_count" -gt 0 ] || return 0

  mapfile -t backup_files < <(ls -1t "$BACKUP_DIR"/layerpal-backup-*.zip 2>/dev/null || true)
  if [ "${#backup_files[@]}" -le "$max_count" ]; then
    return 0
  fi

  for old_file in "${backup_files[@]:$max_count}"; do
    rm -f "$old_file"
  done

  log "Pruned old backups, kept newest $max_count file(s)"
}

# Restore the --loop asyncio pin on a unit file written before it existed (#3001).
#
# install.sh has pinned the loop since 2026-07-05 (#1896), but this script has
# never rewritten a unit file, and nothing else does either -- so an install
# created before that date still runs on uvloop today no matter how many times
# it has been updated. uvloop has been in every native venv since
# uvicorn[standard] landed on 2025-11-28, and uvicorn's --loop auto prefers it,
# so that is a seven-month window of installs still on the wrong loop. It cost
# them every RTSP camera on 1.2.5.4 (#3001), and before that it exposed them to
# Virtual Printer FTP uploads being silently truncated (#1896). Neither is
# discoverable from the outside, which is why this repairs rather than reports.
#
# Only ever inserts the one flag. Everything else in the unit -- hardening,
# environment, ExecStartPre, a hand-edited port -- is left byte-identical, and
# the file is copied aside first.
repair_loop_flag() {
  local fragment exec_line backup

  # The effective ExecStart, so a drop-in that already pins the loop counts.
  if systemctl show "$SERVICE_NAME" --property=ExecStart --value 2>/dev/null | grep -q -- '--loop'; then
    return 0
  fi

  fragment="$(systemctl show "$SERVICE_NAME" --property=FragmentPath --value 2>/dev/null || true)"
  if [ -z "$fragment" ] || [ ! -f "$fragment" ]; then
    warn "Cannot locate the unit file for $SERVICE_NAME; not repairing the --loop flag."
    return 0
  fi

  # A drop-in, not the fragment, may be what defines ExecStart. Editing the
  # fragment would then change nothing while reporting success.
  if [ -n "$(systemctl show "$SERVICE_NAME" --property=DropInPaths --value 2>/dev/null || true)" ]; then
    warn "$SERVICE_NAME has systemd drop-ins; add '--loop asyncio' to its uvicorn command by hand. See #1896."
    return 0
  fi

  # Anything but exactly one single-line uvicorn ExecStart is someone else's
  # arrangement -- a wrapper script, a continuation, several ExecStart lines --
  # and is described rather than edited.
  if [ "$(grep -c '^ExecStart=' "$fragment")" -ne 1 ]; then
    warn "$fragment has no single ExecStart line; add '--loop asyncio' to its uvicorn command by hand. See #1896."
    return 0
  fi
  exec_line="$(grep '^ExecStart=' "$fragment")"
  case "$exec_line" in
    *uvicorn*) ;;
    *)
      warn "$fragment does not start uvicorn directly; add '--loop asyncio' to it by hand. See #1896."
      return 0
      ;;
  esac
  case "$exec_line" in
    *\\)
      warn "$fragment continues its ExecStart onto another line; add '--loop asyncio' by hand. See #1896."
      return 0
      ;;
  esac
  if [ ! -w "$fragment" ]; then
    warn "$fragment is not writable; add '--loop asyncio' to its uvicorn command by hand. See #1896."
    return 0
  fi

  backup="$fragment.bak-$(date +%Y%m%d-%H%M%S)"
  cp -p "$fragment" "$backup" || {
    warn "Could not back up $fragment; leaving it alone."
    return 0
  }

  # Appended, not spliced: uvicorn accepts its options in any order after the
  # app path, and appending cannot disturb a value already on the line.
  if ! sed -i 's|^ExecStart=.*|& --loop asyncio|' "$fragment"; then
    warn "Failed to edit $fragment; restoring from $backup."
    cp -p "$backup" "$fragment" || true
    return 0
  fi

  log "Added the missing '--loop asyncio' flag to $fragment (was written before #1896; backup at $backup)"
  log "Without it LayerPal runs on uvloop, which breaks RTSP cameras (#3001) and can truncate Virtual Printer FTP uploads (#1896)."
  systemctl daemon-reload || warn "systemctl daemon-reload failed; the new flag applies after the next reload."
}

on_error() {
  local exit_code="$1"

  if [ "$SERVICE_STOPPED" -eq 1 ]; then
    if [ "$CODE_UPDATED" -eq 1 ] && [ -n "$old_commit" ]; then
      warn "Update failed after code change, attempting rollback to $old_commit"
      git reset --hard "$old_commit" || warn "Rollback reset failed"
    fi

    warn "Update failed, attempting to restart service: $SERVICE_NAME"
    systemctl start "$SERVICE_NAME" || true
  fi

  exit "$exit_code"
}
trap 'on_error $?' ERR

create_backup() {
  local ts backup_file
  local -a auth_args=()

  if [ "$BACKUP_MODE" = "skip" ]; then
    log "Skipping backup (BACKUP_MODE=skip)"
    return 0
  fi

  if ! systemctl is-active --quiet "$SERVICE_NAME"; then
    if [ "$BACKUP_MODE" = "require" ]; then
      die "Service is not running; cannot call built-in backup API."
    fi
    warn "Service is not running; skipping built-in backup API call."
    return 0
  fi

  mkdir -p "$BACKUP_DIR"
  ts="$(date +%Y%m%d-%H%M%S)"
  backup_file="$BACKUP_DIR/layerpal-backup-$ts.zip"

  [ -n "$LAYERPAL_API_KEY" ] && auth_args=(-H "X-API-Key: $LAYERPAL_API_KEY")

  log "Creating built-in backup via API: $backup_file"
  if curl --silent --show-error --fail --location \
    --connect-timeout 5 --max-time 900 \
    "${auth_args[@]}" \
    "$LAYERPAL_API_URL/settings/backup" \
    --output "$backup_file"; then
    log "Backup created successfully"
    cleanup_old_backups "$BACKUP_KEEP_COUNT"
    return 0
  fi

  rm -f "$backup_file"
  if [ "$BACKUP_MODE" = "require" ]; then
    die "Built-in backup API call failed (BACKUP_MODE=require)."
  fi
  warn "Built-in backup API call failed. Continuing because BACKUP_MODE=auto."
}

[ "${EUID:-$(id -u)}" -eq 0 ] || die "Run as root (or with sudo)."

case "$BACKUP_MODE" in
  auto|require|skip) ;;
  *) die "Invalid BACKUP_MODE '$BACKUP_MODE' (expected: auto, require, skip)." ;;
esac

require_cmd git
require_cmd systemctl
require_cmd curl

# The SpoolBuddy installer's "full" mode puts LayerPal in /opt/bambuddy, where
# its remote updates expect it. That checkout points at LayerPal: use it.
if [ ! -d "$INSTALL_DIR" ] && grep -qi 'layerpal' /opt/bambuddy/.git/config 2>/dev/null; then
  INSTALL_DIR=/opt/bambuddy
  VENV_PIP="$INSTALL_DIR/venv/bin/pip"
  FRONTEND_DIR="$INSTALL_DIR/frontend"
  BACKUP_DIR="$INSTALL_DIR/backups"
  log "Updating the LayerPal install in $INSTALL_DIR"
fi
if [ ! -d "$INSTALL_DIR" ] && [ -d "/opt/bambuddy" ]; then
  die "No LayerPal install in $INSTALL_DIR, but there is a Bambuddy install in /opt/bambuddy. To move it to LayerPal, run install.sh: it installs LayerPal next to it and copies your data. See https://github.com/pcamp96/layerpal/blob/main/install/README.md"
fi
[ -d "$INSTALL_DIR" ] || die "Install directory not found: $INSTALL_DIR"
cd "$INSTALL_DIR"
if [ ! -d .git ]; then
  cat >&2 <<EOF
[layerpal-update] ERROR: No .git directory found in $INSTALL_DIR.

This update script requires a git-based install. If you installed by
downloading a ZIP or tarball from GitHub, reinstall from scratch:

  1. Back up your data:
       sudo systemctl stop $SERVICE_NAME
       sudo tar czf ~/layerpal-backup.tgz -C $INSTALL_DIR \\
         data bambuddy.db bambuddy.db-shm bambuddy.db-wal \\
         virtual_printer archive projects icons .env 2>/dev/null || true

  2. Remove the old install and reinstall via install.sh:
       sudo rm -rf $INSTALL_DIR
       curl -fsSL https://raw.githubusercontent.com/pcamp96/layerpal/main/install/install.sh \\
         -o /tmp/install.sh && sudo bash /tmp/install.sh --path $INSTALL_DIR

  3. Restore your data:
       sudo systemctl stop $SERVICE_NAME
       sudo tar xzf ~/layerpal-backup.tgz -C $INSTALL_DIR
       sudo systemctl start $SERVICE_NAME
EOF
  exit 1
fi

# A Bambuddy install is not turned into LayerPal in place: its service, user
# and paths would keep Bambuddy's names. install.sh sets LayerPal up next to
# it instead, copies the data across and stops Bambuddy. Read from the file:
# git itself may refuse a repository owned by the service user.
origin_url="$(sed -n '/^\[remote "origin"\]/,/^\[/s/^[[:space:]]*url[[:space:]]*=[[:space:]]*//p' .git/config 2>/dev/null | head -n 1 || true)"
case "$origin_url" in
  *[Ll]ayer[Pp]al*) ;;
  *)
    die "$INSTALL_DIR is a checkout of ${origin_url:-an unknown repository}, not LayerPal, so this script will not pull LayerPal into it. To move from Bambuddy to LayerPal, run install.sh instead: it installs LayerPal in its own directory, copies your Bambuddy data and stops Bambuddy. See https://github.com/pcamp96/layerpal/blob/main/install/README.md"
    ;;
esac

if [ -z "$BRANCH" ]; then
  BRANCH="$(git rev-parse --abbrev-ref HEAD)"
  [ "$BRANCH" = "HEAD" ] && BRANCH="main"
fi

load_state="$(systemctl show "$SERVICE_NAME" --property=LoadState --value 2>/dev/null || true)"
if [ -z "$load_state" ] || [ "$load_state" = "not-found" ]; then
  die "Service not found: ${SERVICE_NAME}.service"
fi

old_commit="$(git rev-parse --short HEAD || true)"

log "Fetching latest code from origin/$BRANCH"
git fetch --prune origin

remote_commit="$(git rev-parse --short "origin/$BRANCH" || true)"
log "Current commit: ${old_commit:-unknown}"
log "Remote commit: ${remote_commit:-unknown}"

if git diff --quiet HEAD "origin/$BRANCH"; then
  log "You are already running the latest version of LayerPal."
  read -r -p "Do you want to run the update process anyway? [y/N]: " run_anyway
  case "${run_anyway:-}" in
    y|Y|yes|YES) ;;
    *) exit 0 ;;
  esac
else
  read -r -p "An update for LayerPal is available. Install now? [y/N]: " install_now
  case "${install_now:-}" in
    y|Y|yes|YES) ;;
    *) exit 0 ;;
  esac
fi

if [ -n "$(git status --porcelain)" ]; then
  if [ "$FORCE" != "1" ]; then
    read -r -p "Local edits were detected in your installation. Updating now will overwrite those edits. Continue? [y/N]: " answer
    case "${answer:-}" in
      y|Y|yes|YES) ;;
      *) die "Update cancelled by user." ;;
    esac
  else
    warn "Proceeding without prompt because FORCE=1."
  fi
fi

create_backup

# The code needs Python 3.11+. An install whose venv is older has not started
# since then anyway; say so before stopping anything rather than half-update it.
VENV_PY="$(dirname "$VENV_PIP")/python"
if [ -x "$VENV_PY" ] && ! "$VENV_PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
  die "LayerPal needs Python 3.11 or newer, but this install's environment uses $("$VENV_PY" -c 'import platform; print(platform.python_version())'). Nothing has been changed. How to move it to Python 3.11: https://wiki.bambuddy.cool/reference/troubleshooting/#bambuddy-needs-python-311-or-newer"
fi

log "Stopping service: $SERVICE_NAME"
systemctl stop "$SERVICE_NAME"
SERVICE_STOPPED=1

log "Updating code to origin/$BRANCH"
git reset --hard "origin/$BRANCH"
CODE_UPDATED=1

# requirements.lock holds the exact, tested versions; requirements.txt only
# their lower bounds (kept as the fallback for a checkout without the lock).
REQUIREMENTS=requirements.lock
[ -f "$REQUIREMENTS" ] || REQUIREMENTS=requirements.txt
if [ -x "$VENV_PIP" ] && [ -f "$REQUIREMENTS" ]; then
  log "Updating Python dependencies ($REQUIREMENTS)"
  "$VENV_PIP" install -r "$REQUIREMENTS"
else
  warn "Skipping Python dependency update (venv pip or requirements file missing)."
fi

if [ -f "$FRONTEND_DIR/package.json" ]; then
  if command -v npm >/dev/null 2>&1; then
    warn_old_node
    log "Building frontend"
    (
      cd "$FRONTEND_DIR"
      npm ci
      npm run build
    )
  else
    warn "Skipping frontend build (npm not installed)."
  fi
else
  warn "Skipping frontend build (frontend/package.json not found)."
fi

repair_loop_flag

log "Starting service: $SERVICE_NAME"
systemctl start "$SERVICE_NAME"
SERVICE_STOPPED=0
systemctl --no-pager --lines=8 status "$SERVICE_NAME"

new_commit="$(git rev-parse --short HEAD || true)"
log "Update complete: ${old_commit:-unknown} -> ${new_commit:-unknown}"
