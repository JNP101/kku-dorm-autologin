<div align="center">

<img src="assets/logo.png" alt="KKU Dorm Auto-Login Logo" width="128" />

<h1>KKU Dorm Auto-Login</h1>

<p><strong>Self-healing 24/7 captive-portal auto-relogin for Khon Kaen University dormitories</strong><br />
Sub-second proactive refresh · Zero dependencies · Desktop GUI &amp; Headless Linux service</p>

<p>
  <a href="https://github.com/JNP101/kku-dorm-autologin/releases/latest">
    <img src="https://img.shields.io/github/v/release/JNP101/kku-dorm-autologin?style=for-the-badge&color=0ea5e9" alt="Latest Release" />
  </a>
  <a href="https://github.com/JNP101/kku-dorm-autologin/actions/workflows/build-release.yml">
    <img src="https://img.shields.io/github/actions/workflow/status/JNP101/kku-dorm-autologin/build-release.yml?style=for-the-badge" alt="Build Status" />
  </a>
  <img src="https://img.shields.io/badge/Python-3.8%2B%20(Stdlib%20Only)-3776ab?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.8+" />
  <img src="https://img.shields.io/badge/Platform-Windows%20%7C%20Linux%20%7C%20macOS-10b981?style=for-the-badge" alt="Platforms" />
  <a href="LICENSE">
    <img src="https://img.shields.io/github/license/JNP101/kku-dorm-autologin?style=for-the-badge" alt="MIT License" />
  </a>
</p>

<p>
  <a href="#features">Features</a> •
  <a href="#previews">Previews</a> •
  <a href="#how-it-works">How It Works</a> •
  <a href="#quick-start">Quick Start</a> •
  <a href="#configuration">Configuration</a> •
  <a href="#faq">FAQ</a>
</p>

<br />

<img src="assets/app-preview.png" alt="KKU Dorm Auto-Login Desktop App Preview" width="840" />

</div>

---

## Why KKU Dorm Auto-Login?

KKU dormitory internet (MikroTik Hotspot + Central RADIUS at `login.kku.ac.th`) automatically terminates sessions every 24 hours. **KKU Dorm Auto-Login** eliminates daily disconnects and ghost-session lockouts without needing a browser or third-party packages.

| | Manual Login | KKU Dorm Auto-Login (`v1.2`) |
| :--- | :---: | :---: |
| **Daily 24h session cutoff** | Disconnects until you open a browser | **Proactively refreshed** (`<=300s` left, `~0.16s` downtime) |
| **Stuck Ghost Session** | Manually clear at `login.kku.ac.th/session` | **Auto-purged** and re-authenticated immediately |
| **Brief network hiccups** | Often drops or forces re-login | **Dual-endpoint probe** (Google + Cloudflare `204`) |
| **Fiber / ISP outages** | Manual retry guessing | **Smart progressive backoff** (`5s -> 300s`) |
| **Dependencies** | Browser | **Zero** (Python 3 stdlib only; prebuilt binaries available) |

> **Field-tested reliability:** Verified running continuously for **12+ days** (`NRestarts=0`) with **12/12** daily proactive refreshes succeeding automatically — 11 in `<1s`, and 1 self-healing recovery in `~10s` after a transient gateway rejection.

---

## Features

- **Proactive Pre-Expiry Refresh** — Polls MikroTik `/status` every `60s` and silently renews the session when `<= 300s` remain, cutting daily downtime to **~0.16 seconds**.
- **Dual-Endpoint Health Check** — Probes both Google (`connectivitycheck.gstatic.com/generate_204`) and Cloudflare (`cp.cloudflare.com/generate_204`) every `3s` with `2` retries so brief blips never trigger a false logout.
- **3-Step MikroTik + RADIUS Handshake** — Replays the exact authentication flow (`Gateway -> login.kku.ac.th -> Gateway Callback`).
- **Automatic Ghost Session Purge** — Detects stuck sessions and clears them via `login.kku.ac.th/session`, then retries login immediately.
- **Smart Progressive Backoff** — Backs off gracefully during fiber/ISP outages (`5s -> 15s -> 30s -> 60s -> 120s -> 300s`) to avoid rate limits.
- **Desktop App & System Tray** — Clean GUI with live logs, color-coded tray icon (Green = Online, Amber = Reconnecting, Gray = Stopped), and optional **Start with Windows**.
- **One-Click Auto-Detect** — Automatically discovers your dorm's gateway IP and `nacXX.kku.ac.th` portal hostname from inside the app.
- **Optional Webhook Alerts** — Sends Discord or Slack notifications on real outages and recoveries (stays silent during routine refreshes).

---

## Previews

### Desktop App (Windows / Linux / macOS)
Shown above in the hero banner — configure credentials, auto-detect your gateway, test webhook alerts, monitor live logs, and minimize cleanly to the system tray.

### Headless Linux Service (`systemd`)
Real anonymized production logs from a 24/7 dorm server showing silent sub-second proactive refreshes and an automatic recovery on Dec 14:

<div align="center">
  <img src="assets/cli-preview.png" alt="Headless systemd CLI logs preview" width="820" />
</div>

---

## How It Works

### Recommended Dorm Network Setup

Plug your Wi-Fi router (normal Router/NAT mode) into the dorm wall port, then run **KKU Dorm Auto-Login** on any device behind your router (PC, Mini PC, Raspberry Pi, or VM/LXC). Because the dorm gateway sees your router as a single WAN IP, once that one device authenticates, **every phone and laptop on your Wi-Fi stays online 24/7**.

<div align="center">
  <img src="assets/network-setup.png" alt="Recommended Dorm Network Topology" width="820" />
</div>

### Self-Healing Workflow

<div align="center">
  <img src="assets/workflow-diagram.png" alt="Self-Healing Workflow Diagram" width="820" />
</div>

<details>
<summary><b>View detailed Mermaid flowchart</b></summary>

```mermaid
flowchart TD
    A[Check internet every 3s] -->|Google or Cloudflare 204 OK| B{Session <= 300s left?}
    B -->|No| A
    B -->|Yes: Proactive Refresh| D[3-Step Login Handshake]
    A -->|Failed 2 retries in a row| C[Wait 1s to stabilize]
    C --> D
    D --> E{Online?}
    E -->|Yes| A
    E -->|No / Ghost Session| F[Auto-Purge login.kku.ac.th/session]
    F -->|Purged| G[Retry login after 1s]
    G --> H{Online?}
    H -->|Yes| A
    H -->|Still blocked| I["Smart backoff: 5s -> 15s -> 30s -> 60s -> 120s -> 300s"]
    I --> A
```

</details>

---

## Quick Start

### Linux & macOS: One-Line Install

```bash
curl -fsSL https://raw.githubusercontent.com/JNP101/kku-dorm-autologin/main/install.sh | bash
```

The installer will:
1. Check for `python3` (3.8+) and `systemd` (Linux) or `launchd` (macOS)
2. Download the engine to `/opt/kku-dorm-autologin` (Linux) or `~/.kku-dorm-autologin` (macOS)
3. Prompt for your KKU username and password (hidden input) and **auto-detect** your dorm gateway and `nacXX` host
4. Save credentials to `.env` with owner-only permissions (`chmod 600`)
5. Register a background service that starts on boot: `systemd` on Linux, a `launchd` agent on macOS
6. Optionally install the 15-minute cron watchdog (Linux)

| Task | Linux | macOS |
| :--- | :--- | :--- |
| **View live logs** | `sudo journalctl -u kku-autologin -f` | `tail -f ~/.kku-dorm-autologin/kku-autologin.log` |
| **Edit config** | `sudo nano /opt/kku-dorm-autologin/.env` then `sudo systemctl restart kku-autologin` | `nano ~/.kku-dorm-autologin/.env` then `launchctl kickstart -k gui/$(id -u)/com.kku.autologin` |
| **Uninstall** | `curl -fsSL https://raw.githubusercontent.com/JNP101/kku-dorm-autologin/main/install.sh \| bash -s -- --uninstall` | Same command |

> [!TIP]
> If you would rather read the script before running it:
> ```bash
> curl -fsSL https://raw.githubusercontent.com/JNP101/kku-dorm-autologin/main/install.sh -o install.sh
> less install.sh
> bash install.sh
> ```

### Windows: Desktop App

Download **`KKU-AutoLogin.exe`** from the **[latest release](https://github.com/JNP101/kku-dorm-autologin/releases/latest)**, then:

1. Double-click `KKU-AutoLogin.exe` and enter your KKU username and password.
2. Click **Auto-Detect** to fill in your gateway and portal host.
3. Tick **Start with Windows**, click **Start Monitoring**, and minimize to the system tray.

> [!NOTE]
> Windows SmartScreen may warn you because the executable is not code-signed. Click **More info** -> **Run anyway**, or build it yourself from source (below).

### Build from Source (All Platforms)

<details>
<summary><b>Run the Desktop GUI from source</b></summary>

```bash
git clone https://github.com/JNP101/kku-dorm-autologin.git
cd kku-dorm-autologin
pip install -r requirements-gui.txt   # optional: system tray icon + PyInstaller
python3 kku_autologin_gui.py          # use "python" on Windows
```

</details>

<details>
<summary><b>Build your own executable with PyInstaller</b></summary>

```bash
pip install -r requirements-gui.txt

# Windows
pyinstaller --noconfirm --onefile --windowed --name KKU-AutoLogin --icon assets/icon.ico --add-data "assets;assets" kku_autologin_gui.py

# Linux / macOS
pyinstaller --noconfirm --onefile --windowed --name kku-autologin --add-data "assets:assets" kku_autologin_gui.py
```

The binary is written to `dist/`.

</details>

<details>
<summary><b>Manual headless install (<code>systemd</code>)</b></summary>

```bash
git clone https://github.com/JNP101/kku-dorm-autologin.git
cd kku-dorm-autologin
cp .env.example .env && nano .env

sudo mkdir -p /opt/kku-dorm-autologin
sudo cp kku_autologin.py .env /opt/kku-dorm-autologin/
sudo chmod 600 /opt/kku-dorm-autologin/.env
sudo cp systemd/kku-autologin.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now kku-autologin

# Optional watchdog
sudo install -m 755 scripts/kku-watchdog.sh /usr/local/bin/kku-watchdog.sh
(sudo crontab -l 2>/dev/null; echo "*/15 * * * * /usr/local/bin/kku-watchdog.sh") | sudo crontab -
```

</details>

<details>
<summary><b>Windows CLI background mode (Task Scheduler)</b></summary>

1. Open **Task Scheduler** -> **Create Task...**
2. **Triggers:** **At startup** (or **At log on**).
3. **Actions:** Start a program:
   - **Program/script:** `pythonw.exe`
   - **Add arguments:** `kku_autologin.py`
   - **Start in:** `C:\path\to\kku-dorm-autologin`
4. **Settings:** Uncheck *Stop the task if it runs longer than 3 days*.

</details>

---

## Configuration

Edit `.env` (for CLI / `systemd`) or use the GUI form (saved to `~/.config/kku-autologin/config.json` on Linux/macOS or `%APPDATA%\KKU-AutoLogin\config.json` on Windows):

| Variable | Default | Description |
| :--- | :--- | :--- |
| `KKU_USERNAME` | *(required)* | Your KKU student ID / username |
| `KKU_PASSWORD` | *(required)* | Your KKU Net password |
| `KKU_GATEWAY_IP` | `10.9.11.2` | Dormitory MikroTik gateway IP |
| `KKU_PORTAL_HOST` | `nac11.kku.ac.th` | Dormitory captive portal hostname |
| `KKU_CENTRAL_URL` | `https://login.kku.ac.th` | KKU central RADIUS auth URL |
| `KKU_WEBHOOK_URL` | *(empty)* | Optional Discord/Slack webhook URL for outage & recovery alerts |

<details>
<summary><b>How to find your dorm's Gateway IP &amp; <code>nacXX</code> hostname manually</b></summary>

In a normal browser, the gateway redirects straight to `https://login.kku.ac.th`, so you usually won't see `nacXX.kku.ac.th` in the URL bar.

- **Easiest:** Click **Auto-Detect** inside the Desktop App.
- **Terminal (before logging in):** Run `curl -I http://neverssl.com` and inspect the first `Location:` header, or check `ip route | grep default`.
- **Browser DevTools:** Open `F12` -> **Network** before logging in, or inspect `https://<GATEWAY_IP>/status` after logging in.

</details>

---

## FAQ

<details>
<summary><b>Why does it say <code>Incorrect Username or Password</code> when my password is right?</b></summary>

Usually a **Ghost Session** is stuck on the central server or the RADIUS backend is briefly syncing after a cutoff/outage. The script automatically checks `login.kku.ac.th/session`, purges stale sessions if found, and retries using smart backoff (`5s -> 15s -> 30s -> 60s -> 120s -> 300s`).

</details>

<details>
<summary><b>Seeing <code>Missing KKU_USERNAME or KKU_PASSWORD</code></b></summary>

Create `.env` from `.env.example` in the same folder as `kku_autologin.py` (or `/opt/kku-dorm-autologin/.env` when using `systemd`).

</details>

<details>
<summary><b>Is it safe to store my password?</b></summary>

`.env` is gitignored, and on Linux/macOS both `/opt/kku-dorm-autologin/.env` and `config.json` are restricted to owner-only permissions (`chmod 600`). **Never commit your `.env` file to Git.**

</details>

---

## License & Disclaimer

- This tool automates normal captive-portal login strictly for your own KKU user account.
- Released under the [MIT License](LICENSE).

<div align="center">
  <sub>Documentation also available in <a href="README.th.md">ภาษาไทย (Thai)</a>.</sub>
</div>
