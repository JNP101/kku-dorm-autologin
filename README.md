# KKU Dorm Auto-Login (Self-Healing Edition)

> 🌐 **Language:** **English** | [ภาษาไทย](README.th.md)

An automated **24/7** captive-portal auto-relogin service for Khon Kaen University (KKU) dormitories using MikroTik Hotspot + Central RADIUS (`login.kku.ac.th`) — no browser required.

> **Zero external dependencies:** Runs on standard Python 3 out of the box (no `pip install` needed).

---

## Why Use This?

KKU dormitory internet automatically disconnects every 24 hours (and during power/fiber interruptions), which commonly causes three headaches:
1. **Manual re-login every day** whenever your session expires at midnight or while you are away.
2. **Stuck Ghost Sessions (`Incorrect Username or Password`)** — even with the right password, `login.kku.ac.th` still holds an old session until you manually clear it in the web portal.
3. **Brief network hiccups** — naive health checks can misread a 3-second blip as a disconnect and log you out unnecessarily.

This script solves all three with a **Self-Healing** loop:
- **Dual Health Check**: Probes both Google (`gstatic.com/generate_204`) and Cloudflare (`cp.cloudflare.com/generate_204`) and requires **3 consecutive failures** before declaring a real disconnect.
- **3-Step MikroTik + RADIUS Handshake**: Replays the exact browser login flow (`Gateway -> login.kku.ac.th -> Gateway Callback`).
- **Auto-Purge Ghost Sessions**: If login fails, automatically clears stale sessions via `login.kku.ac.th/session` and retries immediately.
- **Progressive Backoff**: During prolonged fiber/ISP outages, backs off gracefully (`30s -> 60s -> 120s -> 300s`) to avoid server rate limits.

---

## How It Works

### 1. Recommended Dorm Network Setup

Plug your Wi-Fi router (in normal Router/NAT mode) into the dorm wall port, then run this script on any always-on device connected to your router (e.g., Raspberry Pi, Mini PC, VM/LXC, or your PC). Because the dorm gateway sees your router as a single WAN IP, once that one device logs in, **every phone and laptop on your Wi-Fi stays online 24/7**.

![Network Setup](assets/network-setup.png)

### 2. Self-Healing Workflow

![Workflow Diagram](assets/workflow-diagram.png)

<details>
<summary>View detailed Mermaid flowchart</summary>

```mermaid
flowchart TD
    A[Check internet every 5s] -->|Google or Cloudflare 204 OK| A
    A -->|Failed 3 times in a row| B[Wait 10s for network to stabilize]
    B --> C[Run 3-Step Login Handshake]
    C --> D{Online?}
    D -->|Yes| A
    D -->|No / Ghost Session| E[Purge stale sessions on login.kku.ac.th]
    E -->|Purged| F[Retry login immediately]
    F --> G{Online?}
    G -->|Yes| A
    G -->|Still blocked| H["Progressive backoff: 30s -> 60s -> 120s -> 300s"]
    H --> A
```

</details>

---

## Prerequisites

- **Any OS:** Windows, macOS, or Linux (Ubuntu / Debian / Raspberry Pi OS / Arch / Proxmox LXC) connected to the KKU dorm network
- **Python 3.8+** (`python` on Windows, `python3` on Linux/macOS)
- `git` (or download the repo as a ZIP from GitHub)
- Your KKU student ID and KKU Net password

> **Tip:** To keep your whole room's Wi-Fi online 24/7, run it on an always-on device (Raspberry Pi / Mini PC / VM). If you run it on a personal Windows/macOS laptop, it keeps that laptop logged in automatically whenever it is awake.

---

## Desktop App (GUI + System Tray)

If you prefer a graphical window instead of editing `.env` and running commands in a terminal, use `kku_autologin_gui.py` or download a prebuilt binary from **Releases**:

- **Prebuilt Downloads (Releases):**
  - **Windows:** `KKU-AutoLogin.exe`
  - **Linux:** `kku-autologin-linux`
  - **macOS:** Run from source via `python3 kku_autologin_gui.py`
- **Features:** One-click **Auto-Detect** for your dorm gateway/`nacXX`, optional Discord/Slack **Webhook** alerts, **System Tray** minimization, and **Start with Windows**.
- **Run from source:**
  ```bash
  pip install -r requirements-gui.txt   # optional: adds System Tray icon support
  python kku_autologin_gui.py
  ```

---

## Step-by-Step Beginner Setup

### Step 1: Clone the repository

```bash
git clone https://github.com/JNP101/kku-dorm-autologin.git
cd kku-dorm-autologin
```

### Step 2: Find your dorm's Gateway IP and Portal Hostname

Different KKU dormitories may use different `nacXX` hostnames and gateway IPs (the defaults in `.env.example` are `10.9.11.2` and `nac11.kku.ac.th`).

> **Note:** In a normal browser, the dorm gateway immediately redirects you to `https://login.kku.ac.th`, so you usually won't see `nacXX.kku.ac.th` in the URL bar.

You can check your dorm's actual gateway and `nacXX` hostname like this:

- **Method 1 (Terminal, before logging in):**
  ```bash
  curl -I http://neverssl.com
  ```
  Look at the `Location:` header for the first redirect from your dorm gateway, or check your default gateway IP with `ip route | grep default`.
- **Method 2 (Browser DevTools / Status page):**
  Open `F12` -> **Network** tab before logging in to see the first redirect before `login.kku.ac.th`, or after logging in open `https://<GATEWAY_IP>/status` (e.g. `https://10.9.11.2/status`) and view page source to see your `nacXX.kku.ac.th` hostname.
- **Method 3 (Start with the defaults):**
  Try `KKU_GATEWAY_IP=10.9.11.2` and `KKU_PORTAL_HOST=nac11.kku.ac.th` first — if Step 4 logs in cleanly, you don't need to change them.

### Step 3: Create your `.env` file

Copy `.env.example` to `.env` and edit it:

- **Linux / macOS:**
  ```bash
  cp .env.example .env
  nano .env
  ```
- **Windows (PowerShell):**
  ```powershell
  Copy-Item .env.example .env
  notepad .env
  ```

Update the values with your credentials and dorm settings:

```env
KKU_USERNAME=69xxxxxxxx
KKU_PASSWORD=your_password_here
KKU_GATEWAY_IP=10.9.11.2
KKU_PORTAL_HOST=nac11.kku.ac.th
KKU_CENTRAL_URL=https://login.kku.ac.th
```

> **Saving in `nano`:** Press `Ctrl + O` -> `Enter` -> `Ctrl + X` to exit.  
> **Security:** `.env` is already listed in `.gitignore` so your password is never committed to Git.

### Step 4: Test run manually

Run the script directly to verify everything works:

```bash
# Linux / macOS
python3 kku_autologin.py

# Windows (PowerShell / CMD)
python kku_autologin.py
```

Expected startup output:
```text
🚀 KKU Autonomous Auto-Relogin (Self-Healing Edition) [gateway=10.9.11.2, host=nac11.kku.ac.th]
```
If your connection is currently unauthenticated, it will automatically log in within ~15 seconds:
```text
[22:23:02] ⚡ Connection lost! Waiting 10s for network to stabilize...
-> ✅ Success! Internet is reachable.
```
Press `Ctrl + C` to stop the manual test, then continue to Step 5 to run it 24/7 in the background.

### Step 5: Run automatically in the background

Choose the method for your operating system:

#### Option A: Linux (`systemd` — Recommended for 24/7)

This ensures the script starts automatically on boot and restarts if it ever exits:

1. Copy the script and `.env` to `/opt/kku-dorm-autologin` and lock down file permissions:
   ```bash
   sudo mkdir -p /opt/kku-dorm-autologin
   sudo cp kku_autologin.py .env /opt/kku-dorm-autologin/
   sudo chmod 600 /opt/kku-dorm-autologin/.env
   ```

2. Install and enable the `systemd` service:
   ```bash
   sudo cp systemd/kku-autologin.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now kku-autologin
   ```

3. Verify the service is running:
   ```bash
   sudo systemctl status kku-autologin
   ```
   You should see `Active: active (running)`.

#### Option B: Windows (Task Scheduler)

1. Open **Task Scheduler** (search `Task Scheduler` in Start Menu) -> click **Create Task...**
2. **General** tab: Name it `KKU Auto-Login`, select **Run whether user is logged on or not** (or **Run only when user is logged on**).
3. **Triggers** tab: Click **New...** -> Begin the task **At startup** (or **At log on**).
4. **Actions** tab: Click **New...** -> Action: **Start a program**:
   - **Program/script:** `pythonw.exe` (runs silently without a black console window; or use `python.exe` if you want to see logs)
   - **Add arguments:** `kku_autologin.py`
   - **Start in:** `C:\path\to\kku-dorm-autologin` (the folder containing `kku_autologin.py` and `.env`)
5. **Settings** tab: Uncheck *Stop the task if it runs longer than 3 days* -> click **OK**.

#### Option C: macOS (`launchd`)

Create `~/Library/LaunchAgents/com.kku.autologin.plist` pointing `ProgramArguments` to `/usr/bin/python3` and `/path/to/kku-dorm-autologin/kku_autologin.py` with `KeepAlive` set to `true`, then run:
```bash
launchctl load ~/Library/LaunchAgents/com.kku.autologin.plist
```

### Step 6: (Optional) Install the Cron Watchdog

As an extra safety net, you can install a cron job that checks connectivity every 15 minutes and restarts `kku-autologin` if it ever stopped:

```bash
sudo cp scripts/kku-watchdog.sh /usr/local/bin/kku-watchdog.sh
sudo chmod +x /usr/local/bin/kku-watchdog.sh
```
Then add this line via `sudo crontab -e`:
```cron
*/15 * * * * /usr/local/bin/kku-watchdog.sh
```

---

## Daily Monitoring Commands

- **Follow live logs:**
  ```bash
  sudo journalctl -u kku-autologin -f
  ```
- **View the last 50 log lines:**
  ```bash
  sudo journalctl -u kku-autologin -n 50 --no-pager
  ```
- **Restart after editing `/opt/kku-dorm-autologin/.env`:**
  ```bash
  sudo systemctl restart kku-autologin
  ```

---

## Troubleshooting (FAQ)

<details>
<summary><b>Seeing <code>Incorrect Username or Password</code> even though my password is correct</b></summary>

1. Double-check `KKU_USERNAME` and `KKU_PASSWORD` in `.env` (ensure there are no extra spaces).
2. If it worked previously, it is usually a **Ghost Session** stuck on the central server — the script will automatically purge it via `login.kku.ac.th/session` and retry within 3 seconds.
3. If it happens right after a dorm fiber/power restoration, the central RADIUS backend may still be syncing; the script will back off (`30s -> 60s -> 120s -> 300s`) and recover automatically.

</details>

<details>
<summary><b>Seeing <code>Missing KKU_USERNAME or KKU_PASSWORD</code></b></summary>

`.env` has not been created yet or is not in the same directory as `kku_autologin.py`. Re-check Steps 3 and 5.

</details>

<details>
<summary><b>How do I know which <code>nacXX.kku.ac.th</code> my dorm uses?</b></summary>

Because the browser redirects straight to `https://login.kku.ac.th`, check with `curl -I http://neverssl.com` before logging in, inspect the first redirect in Browser DevTools (`F12` -> Network), or view the source of `https://<GATEWAY_IP>/status` after logging in.

</details>

---

## Disclaimer & License

- This tool is intended solely to automate normal captive-portal login for your own KKU user account on the dormitory network.
- **Never commit your `.env` file or personal credentials to GitHub.**
- Licensed under the [MIT License](LICENSE).
