#!/usr/bin/env bash
# KKU Dorm Auto-Login - one-line installer for Linux (systemd) and macOS (launchd)
#
# Install:    curl -fsSL https://raw.githubusercontent.com/JNP101/kku-dorm-autologin/main/install.sh | bash
# Uninstall:  curl -fsSL https://raw.githubusercontent.com/JNP101/kku-dorm-autologin/main/install.sh | bash -s -- --uninstall
#
# Non-interactive install is supported by exporting KKU_USERNAME / KKU_PASSWORD
# (and optionally KKU_GATEWAY_IP, KKU_PORTAL_HOST, KKU_WEBHOOK_URL) before running.

set -euo pipefail

REPO_RAW="https://raw.githubusercontent.com/JNP101/kku-dorm-autologin/main"
SERVICE_NAME="kku-autologin"
LAUNCHD_LABEL="com.kku.autologin"

if [ -t 1 ]; then
    C_CYAN=$'\033[36m'; C_GREEN=$'\033[32m'; C_YELLOW=$'\033[33m'; C_RED=$'\033[31m'; C_BOLD=$'\033[1m'; C_RESET=$'\033[0m'
else
    C_CYAN=""; C_GREEN=""; C_YELLOW=""; C_RED=""; C_BOLD=""; C_RESET=""
fi

info()  { printf '%s==>%s %s\n' "$C_CYAN" "$C_RESET" "$*"; }
ok()    { printf '%s[OK]%s %s\n' "$C_GREEN" "$C_RESET" "$*"; }
warn()  { printf '%s[!]%s %s\n' "$C_YELLOW" "$C_RESET" "$*"; }
die()   { printf '%s[x]%s %s\n' "$C_RED" "$C_RESET" "$*" >&2; exit 1; }

# Read from the terminal even when this script is piped into bash
ask() {
    local prompt="$1" default="${2:-}" reply=""
    if [ -n "$default" ]; then prompt="$prompt [$default]"; fi
    if [ "${NONINTERACTIVE:-0}" != "1" ] && [ -r /dev/tty ]; then
        read -r -p "$prompt: " reply < /dev/tty || true
    fi
    printf '%s' "${reply:-$default}"
}

ask_secret() {
    local prompt="$1" reply=""
    if [ -r /dev/tty ]; then
        read -r -s -p "$prompt: " reply < /dev/tty || true
        printf '\n' > /dev/tty
    fi
    printf '%s' "$reply"
}

OS="$(uname -s)"
case "$OS" in
    Linux)  PLATFORM="linux" ;;
    Darwin) PLATFORM="macos" ;;
    *) die "Unsupported OS: $OS. On Windows, download KKU-AutoLogin.exe from https://github.com/JNP101/kku-dorm-autologin/releases/latest" ;;
esac

SUDO=""
if [ "$PLATFORM" = "linux" ]; then
    INSTALL_DIR="/opt/kku-dorm-autologin"
    if [ "$(id -u)" -ne 0 ]; then
        command -v sudo >/dev/null 2>&1 || die "Root privileges are required. Re-run as root or install sudo."
        SUDO="sudo"
    fi
else
    INSTALL_DIR="$HOME/.kku-dorm-autologin"
    PLIST_PATH="$HOME/Library/LaunchAgents/${LAUNCHD_LABEL}.plist"
fi

uninstall() {
    info "Uninstalling KKU Dorm Auto-Login..."
    if [ "$PLATFORM" = "linux" ]; then
        $SUDO systemctl disable --now "$SERVICE_NAME" 2>/dev/null || true
        $SUDO rm -f "/etc/systemd/system/${SERVICE_NAME}.service" /usr/local/bin/kku-watchdog.sh
        $SUDO systemctl daemon-reload || true
        if $SUDO crontab -l 2>/dev/null | grep -q kku-watchdog.sh; then
            $SUDO crontab -l 2>/dev/null | grep -v kku-watchdog.sh | $SUDO crontab - || true
        fi
        $SUDO rm -rf "$INSTALL_DIR"
    else
        launchctl unload "$PLIST_PATH" 2>/dev/null || true
        rm -f "$PLIST_PATH"
        rm -rf "$INSTALL_DIR"
    fi
    ok "KKU Dorm Auto-Login has been removed."
    exit 0
}

if [ "${1:-}" = "--uninstall" ]; then
    uninstall
fi

printf '\n%s  KKU Dorm Auto-Login Installer (%s)%s\n\n' "$C_BOLD" "$PLATFORM" "$C_RESET"

# 1. Requirements
command -v curl >/dev/null 2>&1 || die "curl is required."
PYTHON_BIN="$(command -v python3 || true)"
[ -n "$PYTHON_BIN" ] || die "python3 is required. Install Python 3.8+ and re-run."
"$PYTHON_BIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' \
    || die "Python 3.8+ is required (found $("$PYTHON_BIN" -V 2>&1))."
if [ "$PLATFORM" = "linux" ]; then
    command -v systemctl >/dev/null 2>&1 || die "systemd is required on Linux."
fi
ok "Found $("$PYTHON_BIN" -V 2>&1) at $PYTHON_BIN"

# 2. Download the engine
info "Downloading kku_autologin.py to $INSTALL_DIR ..."
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT
curl -fsSL "$REPO_RAW/kku_autologin.py" -o "$TMP_DIR/kku_autologin.py"
"$PYTHON_BIN" -m py_compile "$TMP_DIR/kku_autologin.py" || die "Downloaded script failed to compile."
$SUDO install -d -m 755 "$INSTALL_DIR"
$SUDO install -m 644 "$TMP_DIR/kku_autologin.py" "$INSTALL_DIR/kku_autologin.py"
ok "Engine installed."

# 3. Credentials and gateway settings
USERNAME="${KKU_USERNAME:-}"
PASSWORD="${KKU_PASSWORD:-}"
# Credentials supplied via environment => fully non-interactive install
if [ -n "$USERNAME" ] && [ -n "$PASSWORD" ]; then NONINTERACTIVE=1; fi
[ -n "$USERNAME" ] || USERNAME="$(ask 'KKU Username (student ID)')"
[ -n "$PASSWORD" ] || PASSWORD="$(ask_secret 'KKU Password (hidden)')"
[ -n "$USERNAME" ] && [ -n "$PASSWORD" ] || die "Username and password are required."

info "Auto-detecting dorm gateway and portal host..."
DETECTED="$(cd "$TMP_DIR" && "$PYTHON_BIN" -c '
from kku_autologin import detect_dorm_gateway
res = detect_dorm_gateway()
print(" ".join(res) if res else "")
' 2>/dev/null || true)"
DEF_GW="10.9.11.2"; DEF_HOST="nac11.kku.ac.th"
if [ -n "$DETECTED" ]; then
    DEF_GW="${DETECTED%% *}"; DEF_HOST="${DETECTED##* }"
    ok "Detected gateway=$DEF_GW host=$DEF_HOST"
else
    warn "Could not auto-detect; using defaults."
fi
GATEWAY_IP="${KKU_GATEWAY_IP:-$(ask 'Gateway IP' "$DEF_GW")}"
PORTAL_HOST="${KKU_PORTAL_HOST:-$(ask 'Portal Host' "$DEF_HOST")}"
WEBHOOK_URL="${KKU_WEBHOOK_URL-$(ask 'Discord/Slack Webhook URL (optional, Enter to skip)')}"

# 4. Write .env (owner-only)
umask 077
cat > "$TMP_DIR/.env" <<EOF
KKU_USERNAME=$USERNAME
KKU_PASSWORD=$PASSWORD
KKU_GATEWAY_IP=$GATEWAY_IP
KKU_PORTAL_HOST=$PORTAL_HOST
KKU_CENTRAL_URL=https://login.kku.ac.th
KKU_WEBHOOK_URL=$WEBHOOK_URL
EOF
$SUDO cp "$TMP_DIR/.env" "$INSTALL_DIR/.env"
$SUDO chmod 600 "$INSTALL_DIR/.env"
ok "Configuration saved to $INSTALL_DIR/.env (chmod 600)."

# 5. Register background service
if [ "$PLATFORM" = "linux" ]; then
    info "Installing systemd service..."
    $SUDO tee "/etc/systemd/system/${SERVICE_NAME}.service" >/dev/null <<EOF
[Unit]
Description=KKU Dormitory Captive Portal Auto-Relogin Service
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$INSTALL_DIR
EnvironmentFile=$INSTALL_DIR/.env
Environment=PYTHONIOENCODING=utf-8
ExecStart=$PYTHON_BIN $INSTALL_DIR/kku_autologin.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
    $SUDO systemctl daemon-reload
    $SUDO systemctl enable --now "$SERVICE_NAME" >/dev/null 2>&1
    $SUDO systemctl restart "$SERVICE_NAME"

    if command -v crontab >/dev/null 2>&1; then
        INSTALL_WD="$(ask 'Install 15-minute cron watchdog? (Y/n)' 'Y')"
        case "$INSTALL_WD" in
            [Nn]*) ;;
            *)
                curl -fsSL "$REPO_RAW/scripts/kku-watchdog.sh" -o "$TMP_DIR/kku-watchdog.sh"
                $SUDO install -m 755 "$TMP_DIR/kku-watchdog.sh" /usr/local/bin/kku-watchdog.sh
                ( $SUDO crontab -l 2>/dev/null | grep -v kku-watchdog.sh || true
                  echo "*/15 * * * * /usr/local/bin/kku-watchdog.sh" ) | $SUDO crontab -
                ok "Cron watchdog installed."
                ;;
        esac
    fi

    sleep 2
    if $SUDO systemctl is-active --quiet "$SERVICE_NAME"; then
        ok "Service '$SERVICE_NAME' is running."
    else
        warn "Service is not active yet. Check: sudo journalctl -u $SERVICE_NAME -n 50"
    fi
    LOG_CMD="sudo journalctl -u $SERVICE_NAME -f"
else
    info "Installing launchd agent..."
    mkdir -p "$HOME/Library/LaunchAgents"
    cat > "$PLIST_PATH" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>$LAUNCHD_LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>$PYTHON_BIN</string>
        <string>$INSTALL_DIR/kku_autologin.py</string>
    </array>
    <key>WorkingDirectory</key><string>$INSTALL_DIR</string>
    <key>EnvironmentVariables</key>
    <dict><key>PYTHONIOENCODING</key><string>utf-8</string></dict>
    <key>RunAtLoad</key><true/>
    <key>KeepAlive</key><true/>
    <key>StandardOutPath</key><string>$INSTALL_DIR/kku-autologin.log</string>
    <key>StandardErrorPath</key><string>$INSTALL_DIR/kku-autologin.log</string>
</dict>
</plist>
EOF
    launchctl unload "$PLIST_PATH" 2>/dev/null || true
    launchctl load "$PLIST_PATH"
    ok "launchd agent '$LAUNCHD_LABEL' loaded."
    LOG_CMD="tail -f $INSTALL_DIR/kku-autologin.log"
fi

printf '\n%sInstallation complete!%s KKU Dorm Auto-Login now keeps you online 24/7.\n' "$C_GREEN$C_BOLD" "$C_RESET"
printf '  View logs:   %s\n' "$LOG_CMD"
printf '  Edit config: %s/.env\n' "$INSTALL_DIR"
printf '  Uninstall:   curl -fsSL %s/install.sh | bash -s -- --uninstall\n\n' "$REPO_RAW"
