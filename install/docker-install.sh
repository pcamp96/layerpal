#!/usr/bin/env bash
#
# LayerPal Docker Installation Script
# Supports: Linux (all distros), macOS
#
# Usage:
#   Interactive:  curl -fsSL https://raw.githubusercontent.com/pcamp96/layerpal/main/install/docker-install.sh -o docker-install.sh && chmod +x docker-install.sh && ./docker-install.sh
#   Unattended:   ./docker-install.sh --path /opt/layerpal --port 8000 --yes
#
# Options:
#   --path PATH        Installation directory (default: /opt/layerpal)
#   --port PORT        Port to expose (default: 8000)
#   --tz TIMEZONE      Timezone (default: system timezone or UTC)
#   --build            Build from source instead of using pre-built image
#   --bambuddy MODE    What to do with an existing Bambuddy install's data:
#                      copy (default), move or skip. Env: LAYERPAL_BAMBUDDY
#   --bambuddy-data SRC  Bambuddy data to import: a Docker volume name or a
#                      host directory (default: found automatically)
#   --yes, -y          Non-interactive mode, accept defaults
#   --redirect-990     (Deprecated, no longer needed — FTP binds to port 990 directly)
#   --help, -h         Show this help message
#

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
CYAN='\033[0;36m'
NC='\033[0m' # No Color
BOLD='\033[1m'

# Default values
DEFAULT_INSTALL_PATH="/opt/layerpal"
DEFAULT_PORT="8000"

# Script variables
INSTALL_PATH=""
PORT=""
TIMEZONE=""
BUILD_FROM_SOURCE="false"
NON_INTERACTIVE="false"
OS_TYPE=""
DOCKER_CMD=""
REDIRECT_990="false"

# Bambuddy migration. The modes mirror the Windows installer's
# /BAMBUDDY=copy|move|skip switch.
BAMBUDDY_IMPORT="${LAYERPAL_BAMBUDDY:-}"
BAMBUDDY_SOURCE=""
BAMBUDDY_CONTAINER=""
BAMBUDDY_SERVICE_FOUND="false"
STOP_BAMBUDDY="true"

# -----------------------------------------------------------------------------
# Helper Functions
# -----------------------------------------------------------------------------

print_banner() {
    local line
    echo -e "${CYAN}"
    echo "╔════════════════════════════════════════════════════════╗"
    echo "║                                                        ║"
    while IFS= read -r line; do
        printf '║  %-52s  ║
' "$line"
    done <<'BANNER'
 _                                ____          _
| |      __ _  _   _   ___  _ __ |  _ \   __ _ | |
| |     / _` || | | | / _ \| '__|| |_) | / _` || |
| |___ | (_| || |_| ||  __/| |   |  __/ | (_| || |
|_____| \__,_| \__, | \___||_|   |_|     \__,_||_|
               |___/

             Docker Installation Script
BANNER
    echo "║                                                        ║"
    echo "╚════════════════════════════════════════════════════════╝"
    echo -e "${NC}"
}

log_info() {
    echo -e "${BLUE}[INFO]${NC} $1"
}

log_success() {
    echo -e "${GREEN}[OK]${NC} $1"
}

log_warn() {
    echo -e "${YELLOW}[WARN]${NC} $1"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

prompt() {
    local prompt_text="$1"
    local default_value="$2"
    local var_name="$3"

    if [[ "$NON_INTERACTIVE" == "true" ]]; then
        eval "$var_name=\"$default_value\""
        return
    fi

    if [[ -n "$default_value" ]]; then
        echo -en "${BOLD}$prompt_text${NC} [${CYAN}$default_value${NC}]: "
    else
        echo -en "${BOLD}$prompt_text${NC}: "
    fi

    read -r input
    if [[ -z "$input" ]]; then
        eval "$var_name=\"$default_value\""
    else
        eval "$var_name=\"$input\""
    fi
}

prompt_yes_no() {
    local prompt_text="$1"
    local default="$2"  # y or n

    if [[ "$NON_INTERACTIVE" == "true" ]]; then
        [[ "$default" == "y" ]] && return 0 || return 1
    fi

    local yn_hint="[y/n]"
    [[ "$default" == "y" ]] && yn_hint="[Y/n]"
    [[ "$default" == "n" ]] && yn_hint="[y/N]"

    while true; do
        echo -en "${BOLD}$prompt_text${NC} $yn_hint: "
        read -r yn
        [[ -z "$yn" ]] && yn="$default"
        case "$yn" in
            [Yy]* ) return 0;;
            [Nn]* ) return 1;;
            * ) echo "Please answer yes or no.";;
        esac
    done
}

show_help() {
    echo "LayerPal Docker Installation Script"
    echo ""
    echo "Usage: $0 [OPTIONS]"
    echo ""
    echo "Options:"
    echo "  --path PATH        Installation directory (default: /opt/layerpal)"
    echo "  --port PORT        Port to expose (default: 8000)"
    echo "  --tz TIMEZONE      Timezone (default: system timezone or UTC)"
    echo "  --build            Build from source instead of using pre-built image"
    echo "  --bambuddy MODE    Existing Bambuddy data: copy (default), move or skip"
    echo "                     (or set LAYERPAL_BAMBUDDY=copy|move|skip)"
    echo "  --bambuddy-data SRC  Bambuddy data to import: Docker volume or host directory"
    echo "  --yes, -y          Non-interactive mode, accept defaults"
    echo "  --redirect-990     (Deprecated, no longer needed)"
    echo "  --help, -h         Show this help message"
    echo ""
    echo "Examples:"
    echo "  Interactive installation:"
    echo "    ./docker-install.sh"
    echo ""
    echo "  Unattended installation with custom settings:"
    echo "    ./docker-install.sh --path /srv/layerpal --port 3000 --tz America/New_York --yes"
    echo ""
    echo "  Build from source:"
    echo "    ./docker-install.sh --build --yes"
    exit 0
}

# -----------------------------------------------------------------------------
# System Detection
# -----------------------------------------------------------------------------

detect_os() {
    if [[ "$OSTYPE" == "darwin"* ]]; then
        OS_TYPE="macos"
        return
    fi

    if [[ -f /etc/os-release ]]; then
        OS_TYPE="linux"
    else
        log_error "Cannot detect operating system"
        exit 1
    fi
}

detect_docker() {
    # Check for docker compose (v2) or docker-compose (v1)
    if docker compose version &>/dev/null 2>&1; then
        DOCKER_CMD="docker compose"
        log_success "Found Docker Compose v2"
        return 0
    elif docker-compose --version &>/dev/null 2>&1; then
        DOCKER_CMD="docker-compose"
        log_success "Found Docker Compose v1"
        return 0
    fi
    return 1
}

detect_timezone() {
    if [[ -n "$TIMEZONE" ]]; then
        return 0
    fi

    # Try to get system timezone (with error handling for set -e)
    TIMEZONE=""
    if [[ -f /etc/timezone ]]; then
        TIMEZONE=$(cat /etc/timezone 2>/dev/null) || true
    fi

    if [[ -z "$TIMEZONE" ]] && [[ -L /etc/localtime ]]; then
        TIMEZONE=$(readlink /etc/localtime 2>/dev/null | sed 's|.*/zoneinfo/||') || true
    fi

    if [[ -z "$TIMEZONE" ]] && command -v timedatectl &>/dev/null; then
        TIMEZONE=$(timedatectl show --property=Timezone --value 2>/dev/null) || true
    fi

    # Default to UTC if not found (use if/then to avoid set -e issue with &&)
    if [[ -z "$TIMEZONE" ]]; then
        TIMEZONE="UTC"
    fi
    return 0
}

# -----------------------------------------------------------------------------
# Installation Functions
# -----------------------------------------------------------------------------

install_docker() {
    log_info "Docker not found, installing..."

    case "$OS_TYPE" in
        linux)
            # Use Docker's convenience script
            curl -fsSL https://get.docker.com | sh

            # Add current user to docker group
            if [[ -n "$SUDO_USER" ]]; then
                sudo usermod -aG docker "$SUDO_USER"
                log_warn "Added $SUDO_USER to docker group. You may need to log out and back in."
            else
                sudo usermod -aG docker "$USER"
                log_warn "Added $USER to docker group. You may need to log out and back in."
            fi

            # Start Docker service
            sudo systemctl enable docker
            sudo systemctl start docker
            ;;
        macos)
            log_error "Docker Desktop not found."
            log_error "Please install Docker Desktop for Mac from: https://www.docker.com/products/docker-desktop"
            exit 1
            ;;
    esac

    log_success "Docker installed"
}

create_install_dir() {
    log_info "Creating installation directory..."

    if ! mkdir -p "$INSTALL_PATH" 2>/dev/null; then
        # The default `/opt/layerpal` (and any other root-owned parent) needs
        # elevation. Try without sudo first so user-supplied custom paths
        # under $HOME / /srv / etc. don't drag in an unnecessary password
        # prompt. On the fallback path, chown the result to the invoking
        # user so they can edit docker-compose.yml + .env afterwards
        # without sudo every time (#1774).
        log_info "$INSTALL_PATH requires sudo to create..."
        sudo mkdir -p "$INSTALL_PATH"
        sudo chown -R "$USER:$USER" "$INSTALL_PATH"
    fi
    cd "$INSTALL_PATH"

    log_success "Directory created: $INSTALL_PATH"
}

download_compose_file() {
    log_info "Downloading docker-compose.yml..."

    if [[ "$BUILD_FROM_SOURCE" == "true" ]]; then
        # Clone the full repo for building
        if [[ -d ".git" ]]; then
            log_info "Existing repository found, updating..."
            git fetch origin
            git reset --hard origin/main
        else
            git clone https://github.com/pcamp96/layerpal.git .
        fi
    else
        # Just download the compose file
        curl -fsSL -o docker-compose.yml \
            https://raw.githubusercontent.com/pcamp96/layerpal/main/docker-compose.yml
    fi

    log_success "docker-compose.yml ready"
}

create_env_file() {
    log_info "Creating environment configuration..."

    cat > .env << EOF
# LayerPal Docker Configuration
# Generated by docker-install.sh on $(date)

# Port LayerPal runs on
PORT=$PORT

# Timezone
TZ=$TIMEZONE
EOF

    log_success "Environment file created"
}

customize_compose() {
    # Detect if we need to disable host networking (macOS/Windows in Docker Desktop)
    if [[ "$OS_TYPE" == "macos" ]]; then
        log_warn "Docker Desktop detected. Host networking is not supported."
        log_info "Modifying docker-compose.yml for port mapping..."

        # Create a modified compose file for macOS
        if [[ -f docker-compose.yml ]]; then
            # Comment out network_mode: host and uncomment ports section
            sed -i.bak \
                -e 's/^[[:space:]]*network_mode: host/#    network_mode: host/' \
                -e 's/^[[:space:]]*#ports:/    ports:/' \
                -e 's/^[[:space:]]*#[[:space:]]*- "\${PORT:-8000}:8000"/      - "\${PORT:-8000}:8000"/' \
                docker-compose.yml

            log_warn "Printer discovery may not work. Add printers manually by IP address."
        fi
    fi
}

create_container() {
    log_info "Creating the LayerPal container..."

    if [[ "$BUILD_FROM_SOURCE" == "true" ]]; then
        $DOCKER_CMD up --no-start --build
    else
        $DOCKER_CMD up --no-start
    fi
}

start_container() {
    log_info "Starting LayerPal..."

    $DOCKER_CMD up -d

    # Wait for container to start
    log_info "Waiting for container to start..."
    local max_attempts=15
    local attempt=0

    while [[ $attempt -lt $max_attempts ]]; do
        # Check if container is running (Up)
        if $DOCKER_CMD ps | grep -q "Up"; then
            log_success "LayerPal container is running"
            return 0
        fi

        # Check if container failed
        if $DOCKER_CMD ps -a | grep -q "Exited"; then
            log_error "Container failed to start"
            log_info "Check logs with: $DOCKER_CMD logs layerpal"
            return 1
        fi

        sleep 2
        ((attempt++))
    done

    log_warn "Container may still be starting. Check with: $DOCKER_CMD ps"
}

# -----------------------------------------------------------------------------
# Moving from Bambuddy
# -----------------------------------------------------------------------------
#
# LayerPal installs next to Bambuddy, not over it. The Bambuddy data found
# (a Docker container's /app/data, a bambuddy_data volume, or a native
# install's data directory) is copied into LayerPal's data volume after the
# Bambuddy container or service is stopped: both use port 8000. LayerPal data
# that already exists is never overwritten, and Bambuddy stays installed.

# Small image used to copy between volumes; the LayerPal image may not exist yet.
HELPER_IMAGE="busybox:stable"
# LayerPal's data volume, as named in docker-compose.yml
NEW_DATA_VOLUME="layerpal_data"

# Prints "volume NAME" or "bind PATH" for a container's /app/data mount.
container_data_mount() {
    docker inspect -f '{{range .Mounts}}{{if eq .Destination "/app/data"}}{{.Type}} {{if eq .Type "volume"}}{{.Name}}{{else}}{{.Source}}{{end}}{{end}}{{end}}' "$1" 2>/dev/null || true
}

# True when the volume name or host path holds the app database. LayerPal
# keeps Bambuddy's file name, bambuddy.db.
source_has_database() {
    docker run --rm -v "$1:/from:ro" "$HELPER_IMAGE" test -f /from/bambuddy.db >/dev/null 2>&1
}

detect_bambuddy() {
    local mount="" c=""

    # A Bambuddy container, by its compose name or its image
    if docker inspect bambuddy >/dev/null 2>&1; then
        BAMBUDDY_CONTAINER="bambuddy"
    else
        BAMBUDDY_CONTAINER=$(docker ps -a --format '{{.Names}}' --filter ancestor=ghcr.io/maziggy/bambuddy 2>/dev/null | head -n 1) || true
    fi
    if [[ -n "$BAMBUDDY_CONTAINER" ]]; then
        mount=$(container_data_mount "$BAMBUDDY_CONTAINER")
    fi

    # A native Bambuddy service on this host
    if [[ "$OS_TYPE" == "linux" ]] && command -v systemctl &>/dev/null && systemctl cat bambuddy.service &>/dev/null; then
        BAMBUDDY_SERVICE_FOUND="true"
    fi

    if [[ -n "$BAMBUDDY_SOURCE" ]]; then
        : # --bambuddy-data given
    elif [[ -n "$mount" ]]; then
        BAMBUDDY_SOURCE="${mount#* }"
    else
        # A volume left by Bambuddy's compose file (bambuddy_data, or
        # <project>_bambuddy_data), then a native install's data directory
        c=$(docker volume ls -q 2>/dev/null | grep -E '(^|_)bambuddy_data$' | head -n 1) || true
        if [[ -n "$c" ]]; then
            BAMBUDDY_SOURCE="$c"
        elif [[ -f /opt/bambuddy/data/bambuddy.db ]] || sudo -n test -f /opt/bambuddy/data/bambuddy.db 2>/dev/null; then
            BAMBUDDY_SOURCE="/opt/bambuddy/data"
        fi
    fi

    if [[ -n "$BAMBUDDY_SOURCE" ]] && ! source_has_database "$BAMBUDDY_SOURCE"; then
        BAMBUDDY_SOURCE=""
    fi
    return 0
}

choose_bambuddy_import() {
    log_info "Looking for an existing Bambuddy install..."
    detect_bambuddy

    # Checked only if the volume exists: `docker run -v` would create it.
    if [[ -n "$BAMBUDDY_SOURCE" ]] && docker volume inspect "$NEW_DATA_VOLUME" >/dev/null 2>&1         && source_has_database "$NEW_DATA_VOLUME"; then
        log_info "Found Bambuddy data in $BAMBUDDY_SOURCE"
        log_warn "LayerPal already has a database in the $NEW_DATA_VOLUME volume. It is kept, and Bambuddy's data is not copied over it."
        BAMBUDDY_IMPORT="skip"
    elif [[ -n "$BAMBUDDY_SOURCE" ]]; then
        log_info "Found Bambuddy data in $BAMBUDDY_SOURCE"
        if [[ -z "$BAMBUDDY_IMPORT" ]] && [[ "$NON_INTERACTIVE" == "true" ]]; then
            BAMBUDDY_IMPORT="copy"
        elif [[ -z "$BAMBUDDY_IMPORT" ]]; then
            local choice=""
            echo "LayerPal can bring across your logins, printers, archive, spools and settings."
            echo "  1) Copy it. Bambuddy keeps its own copy, so you can go back."
            echo "  2) Move it. Bambuddy is left with no data."
            echo "  3) Skip it. LayerPal starts empty."
            prompt "Choice" "1" choice
            case "$choice" in
                2|move) BAMBUDDY_IMPORT="move" ;;
                3|skip) BAMBUDDY_IMPORT="skip" ;;
                *)      BAMBUDDY_IMPORT="copy" ;;
            esac
        fi
    else
        if [[ "$BAMBUDDY_IMPORT" == "copy" ]] || [[ "$BAMBUDDY_IMPORT" == "move" ]]; then
            log_warn "No Bambuddy data found to $BAMBUDDY_IMPORT (looked for bambuddy.db). LayerPal starts empty."
        fi
        BAMBUDDY_IMPORT="skip"
    fi

    # Both listen on port 8000, and a copy or move needs Bambuddy stopped so
    # its database is not copied half written. Only a skip may keep it running.
    if [[ -n "$BAMBUDDY_CONTAINER" || "$BAMBUDDY_SERVICE_FOUND" == "true" ]] && [[ "$BAMBUDDY_IMPORT" == "skip" ]]; then
        if ! prompt_yes_no "Stop Bambuddy and keep it from starting again? Both use port 8000" "y"; then
            STOP_BAMBUDDY="false"
        fi
    fi
}

stop_bambuddy() {
    if [[ -n "$BAMBUDDY_CONTAINER" ]]; then
        log_info "Stopping the $BAMBUDDY_CONTAINER container and turning off its restart policy..."
        docker stop "$BAMBUDDY_CONTAINER" >/dev/null 2>&1 || true
        docker update --restart=no "$BAMBUDDY_CONTAINER" >/dev/null 2>&1 || true
        log_success "Bambuddy stopped. It is still there; to go back: docker update --restart=unless-stopped $BAMBUDDY_CONTAINER && docker start $BAMBUDDY_CONTAINER"
    fi
    if [[ "$BAMBUDDY_SERVICE_FOUND" == "true" ]]; then
        log_info "Stopping and disabling the native Bambuddy service..."
        sudo systemctl stop bambuddy.service 2>/dev/null || true
        sudo systemctl disable bambuddy.service 2>/dev/null || true
        log_success "Bambuddy stopped. It is still installed; to go back: sudo systemctl enable --now bambuddy"
    fi
}

# Runs after `up --no-start`, so LayerPal's container and data volume exist
# but LayerPal has not started and written a fresh database yet.
import_bambuddy() {
    if [[ "$STOP_BAMBUDDY" == "true" ]]; then
        stop_bambuddy
    fi

    case "$BAMBUDDY_IMPORT" in
        copy|move) ;;
        *) return 0 ;;
    esac
    [[ -n "$BAMBUDDY_SOURCE" ]] || return 0

    # Copy into whatever the LayerPal container mounts at /app/data, so a
    # compose file edited to use a host folder works too.
    local target rc=0
    target=$(container_data_mount layerpal)
    target="${target#* }"
    if [[ -z "$target" ]]; then
        log_warn "Could not find the LayerPal container's data volume; Bambuddy's data was not imported."
        return 0
    fi

    log_info "Bringing Bambuddy data from $BAMBUDDY_SOURCE into $target ($BAMBUDDY_IMPORT)..."
    # Exit 3: LayerPal data already there, never overwritten. A failed copy
    # removes the half-copied database so it can't pass for real data later.
    # shellcheck disable=SC2016  # $1 belongs to the inner shell
    local from_mode="ro"
    [[ "$BAMBUDDY_IMPORT" == "move" ]] && from_mode="rw"
    docker run --rm -v "$BAMBUDDY_SOURCE:/from:$from_mode" -v "$target:/to" "$HELPER_IMAGE" sh -c '
        [ -e /to/bambuddy.db ] && exit 3
        cp -a /from/. /to/ || { rm -f /to/bambuddy.db /to/bambuddy.db-wal /to/bambuddy.db-shm; exit 1; }
        if [ "$1" = move ]; then
            rm -rf /from/* /from/.[!.]* /from/..?* 2>/dev/null || true
        fi
    ' sh "$BAMBUDDY_IMPORT" || rc=$?

    case "$rc" in
        0) log_success "Bambuddy data imported" ;;
        3) log_warn "LayerPal already has a database in $target; Bambuddy's data was not copied over it." ;;
        *)
            log_error "Copying Bambuddy's data failed (is the disk full?). Bambuddy's data is untouched."
            exit 1
            ;;
    esac
}

# -----------------------------------------------------------------------------
# Main Installation Flow
# -----------------------------------------------------------------------------

parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --path)
                INSTALL_PATH="$2"
                shift 2
                ;;
            --port)
                PORT="$2"
                shift 2
                ;;
            --tz)
                TIMEZONE="$2"
                shift 2
                ;;
            --build)
                BUILD_FROM_SOURCE="true"
                shift
                ;;
            --bambuddy)
                BAMBUDDY_IMPORT="$2"
                shift 2
                ;;
            --bambuddy-data)
                BAMBUDDY_SOURCE="$2"
                shift 2
                ;;
            --yes|-y)
                NON_INTERACTIVE="true"
                shift
                ;;
            --redirect-990)
                REDIRECT_990="true"
                shift
                ;;
            --help|-h)
                show_help
                ;;
            *)
                log_error "Unknown option: $1"
                show_help
                ;;
        esac
    done

    case "$BAMBUDDY_IMPORT" in
        ""|copy|move|skip) ;;
        *)
            log_error "--bambuddy must be copy, move or skip (got '$BAMBUDDY_IMPORT')"
            exit 1
            ;;
    esac
}

check_sudo() {
    if ! command -v sudo &>/dev/null; then
        log_error "sudo is required for iptables redirect but is not installed. Skipping iptables redirect."
        return 1
    fi
    if ! command -v iptables &>/dev/null; then
        log_error "iptables is required for iptables redirect but is not installed. Skipping iptables redirect."
        return 1
    fi
    return 0
}

configure_iptables_redirect() {
    # Deprecated: FTP now binds directly to port 990 (requires CAP_NET_BIND_SERVICE).
    # The iptables 990→9990 redirect is no longer needed and caused issues with
    # multi-VP setups (REDIRECT rewrites dest IP to the interface's primary address).
    if [[ "$REDIRECT_990" == "true" ]]; then
        log_warn "The --redirect-990 flag is deprecated. FTP now binds directly to port 990."
        log_warn "No iptables redirect is needed. Skipping."
    fi
}

gather_config() {
    echo ""
    echo -e "${BOLD}Installation Configuration${NC}"
    echo -e "${CYAN}─────────────────────────────────────────${NC}"
    echo ""

    # Installation path
    [[ -z "$INSTALL_PATH" ]] && prompt "Installation directory" "$DEFAULT_INSTALL_PATH" INSTALL_PATH

    # Port
    [[ -z "$PORT" ]] && prompt "Port to expose" "$DEFAULT_PORT" PORT

    # Timezone
    detect_timezone
    prompt "Timezone" "$TIMEZONE" TIMEZONE

    # Build from source?
    if [[ "$BUILD_FROM_SOURCE" != "true" ]] && [[ "$NON_INTERACTIVE" != "true" ]]; then
        if prompt_yes_no "Build from source? (No = use pre-built image)" "n"; then
            BUILD_FROM_SOURCE="true"
        fi
    fi

    # An existing Bambuddy install: import its data, stop it
    echo ""
    choose_bambuddy_import

    # Confirm
    echo ""
    echo -e "${BOLD}Installation Summary${NC}"
    echo -e "${CYAN}─────────────────────────────────────────${NC}"
    echo -e "  Install path:  ${GREEN}$INSTALL_PATH${NC}"
    echo -e "  Port:          ${GREEN}$PORT${NC}"
    echo -e "  Timezone:      ${GREEN}$TIMEZONE${NC}"
    echo -e "  Build source:  ${GREEN}$BUILD_FROM_SOURCE${NC}"
    echo -e "  Redirect 990:  ${GREEN}$REDIRECT_990${NC}"
    if [[ -n "$BAMBUDDY_SOURCE" ]] && [[ "$BAMBUDDY_IMPORT" != "skip" ]]; then
        echo -e "  Bambuddy data: ${GREEN}$BAMBUDDY_IMPORT${NC} from $BAMBUDDY_SOURCE"
    fi
    if [[ -n "$BAMBUDDY_CONTAINER" || "$BAMBUDDY_SERVICE_FOUND" == "true" ]] && [[ "$STOP_BAMBUDDY" == "true" ]]; then
        echo -e "  Bambuddy:      ${YELLOW}will be stopped and kept from restarting${NC}"
    fi
    echo ""

    if ! prompt_yes_no "Proceed with installation?" "y"; then
        echo "Installation cancelled."
        exit 0
    fi
}

main() {
    parse_args "$@"
    print_banner

    # Check if running via pipe (curl | bash) - interactive mode won't work
    if [[ ! -t 0 ]] && [[ "$NON_INTERACTIVE" != "true" ]]; then
        log_error "Interactive mode requires a terminal."
        log_info "When using 'curl | bash', you must use non-interactive mode:"
        echo ""
        echo "    curl -fsSL URL | bash -s -- --yes"
        echo ""
        log_info "Or download and run directly:"
        echo ""
        echo "    curl -fsSL URL -o docker-install.sh && chmod +x docker-install.sh && ./docker-install.sh"
        echo ""
        exit 1
    fi

    # Detect system
    log_info "Detecting system..."
    detect_os
    log_success "Detected: $OS_TYPE"

    # Check for Docker
    if ! command -v docker &>/dev/null; then
        install_docker
    fi

    if ! detect_docker; then
        log_error "Docker Compose not found. Please install Docker Compose."
        exit 1
    fi

    # Check if Docker daemon is running
    if ! docker info &>/dev/null; then
        log_error "Docker daemon is not running. Please start Docker and try again."
        exit 1
    fi

    # Gather configuration
    gather_config

    # Install steps
    echo ""
    echo -e "${BOLD}Starting Installation${NC}"
    echo -e "${CYAN}─────────────────────────────────────────${NC}"
    echo ""

    create_install_dir
    download_compose_file
    create_env_file
    customize_compose
    create_container
    import_bambuddy
    start_container
    configure_iptables_redirect

    # Done!
    echo ""
    echo -e "${GREEN}╔══════════════════════════════════════════════════════════════╗${NC}"
    echo -e "${GREEN}║                                                              ║${NC}"
    echo -e "${GREEN}║              Installation Complete!                          ║${NC}"
    echo -e "${GREEN}║                                                              ║${NC}"
    echo -e "${GREEN}╚══════════════════════════════════════════════════════════════╝${NC}"
    echo ""
    local ip_addr
    ip_addr=$(hostname -I 2>/dev/null | awk '{print $1}') || ip_addr="<your-ip>"
    echo -e "  ${BOLD}Access LayerPal:${NC}  ${CYAN}http://localhost:$PORT${NC}"
    echo -e "                    ${CYAN}http://$ip_addr:$PORT${NC} (from other devices)"
    echo ""
    echo -e "  ${BOLD}Manage container:${NC}"
    echo -e "    Status:  cd $INSTALL_PATH && $DOCKER_CMD ps"
    echo -e "    Logs:    cd $INSTALL_PATH && $DOCKER_CMD logs -f layerpal"
    echo -e "    Stop:    cd $INSTALL_PATH && $DOCKER_CMD down"
    echo -e "    Start:   cd $INSTALL_PATH && $DOCKER_CMD up -d"
    echo -e "    Restart: cd $INSTALL_PATH && $DOCKER_CMD restart"
    echo ""
    echo -e "  ${BOLD}Update LayerPal:${NC}"
    if [[ "$BUILD_FROM_SOURCE" == "true" ]]; then
        echo -e "    cd $INSTALL_PATH && git pull && $DOCKER_CMD up -d --build"
    else
        echo -e "    cd $INSTALL_PATH && $DOCKER_CMD pull && $DOCKER_CMD up -d"
    fi
    echo ""
    echo -e "  ${BOLD}Data location:${NC}  Docker volumes (layerpal_data, layerpal_logs)"
    echo ""
    echo -e "  ${BOLD}Documentation:${NC}  ${CYAN}https://github.com/pcamp96/layerpal${NC}"
    echo -e "                   Features inherited from Bambuddy: ${CYAN}https://wiki.bambuddy.cool${NC}"
    echo ""

    # Warn about iptables persistence
    if [[ "$REDIRECT_990" == "true" ]] && [[ "$OS_TYPE" == "linux" ]]; then
        echo -e "  ${YELLOW}Note:${NC} iptables redirect rules do NOT survive reboot."
        echo -e "        Install 'iptables-persistent' if persistence is required."
        echo ""
    fi

    if [[ "$OS_TYPE" == "macos" ]]; then
        echo -e "  ${YELLOW}Note:${NC} Printer discovery may not work with Docker Desktop."
        echo -e "        Add printers manually using their IP address."
        echo ""
    fi
}

main "$@"
