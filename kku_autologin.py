#!/usr/bin/env python3
"""
KKU Dormitory Captive Portal Auto-Relogin (Self-Healing Edition)
- Dual-endpoint connectivity probe (Google + Cloudflare 204) with retry guard
- 3-step MikroTik + KKU Central RADIUS login handshake
- Automatic central ghost-session purge (login.kku.ac.th/session)
- Progressive cooldown backoff to prevent rate limiting during long outages
"""

import base64
from collections import deque
import http.cookiejar
import json
import os
import re
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Deque, Dict, Optional, Tuple


CHECK_URLS = (
    "http://connectivitycheck.gstatic.com/generate_204",
    "http://cp.cloudflare.com/generate_204",
)

COOLDOWN_SCHEDULE = (5, 15, 30, 60, 120, 300)
PROACTIVE_REFRESH_MARGIN_SEC = 300
STATUS_CHECK_INTERVAL_SEC = 60
PROBE_HISTORY_MAXLEN = 48
SESSION_HISTORY_MAXLEN = 48


def _parse_mikrotik_duration(text: str) -> Optional[int]:
    """Parse MikroTik duration strings like '23h5m16s' or '4m30s' into seconds."""
    matches = re.findall(r"(\d+)\s*([wdhms])", text.lower())
    if not matches:
        return None
    multipliers = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}
    return sum(int(val) * multipliers[unit] for val, unit in matches)


def load_dotenv(env_path: Path) -> None:
    """Load KEY=VALUE pairs from a local .env file without external dependencies."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _create_unverified_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _safe_print(msg: str) -> None:
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:
        enc = sys.stdout.encoding or "utf-8"
        print(msg.encode(enc, errors="replace").decode(enc, errors="replace"), flush=True)


def _get_default_gateway_ip() -> Optional[str]:
    """Best-effort cross-platform default gateway lookup using stdlib."""
    if sys.platform.startswith("linux"):
        try:
            for line in Path("/proc/net/route").read_text().splitlines()[1:]:
                cols = line.strip().split()
                if len(cols) >= 3 and cols[1] == "00000000":
                    gw_int = int(cols[2], 16)
                    return socket.inet_ntoa(struct.pack("<L", gw_int))
        except Exception:
            pass
    elif sys.platform == "win32":
        try:
            out = subprocess.check_output(
                ["route", "print", "0.0.0.0"], text=True, timeout=3, errors="ignore"
            )
            m = re.search(r"0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)", out)
            if m:
                return m.group(1)
        except Exception:
            pass
    else:
        try:
            out = subprocess.check_output(
                ["route", "-n", "get", "default"], text=True, timeout=3, errors="ignore"
            )
            m = re.search(r"gateway:\s*(\d+\.\d+\.\d+\.\d+)", out)
            if m:
                return m.group(1)
        except Exception:
            pass
    return None


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def detect_dorm_gateway() -> Optional[Tuple[str, str]]:
    """
    Auto-detect KKU dorm gateway IP and nacXX.kku.ac.th portal hostname.
    Works both before login (via HTTP redirect) and after login (via /status).
    Returns (gateway_ip, portal_host) or None if not detected.
    """
    ssl_ctx = _create_unverified_ssl_context()
    detected_gw: Optional[str] = None
    detected_host: Optional[str] = None

    # 1. Check captive portal redirect if currently unauthenticated
    try:
        opener = urllib.request.build_opener(_NoRedirectHandler())
        opener.open(
            urllib.request.Request("http://neverssl.com", headers={"User-Agent": "Mozilla/5.0"}),
            timeout=3,
        )
    except urllib.error.HTTPError as err:
        loc = err.headers.get("Location", "")
        parsed = urllib.parse.urlparse(loc)
        host = parsed.hostname or ""
        if host.endswith(".kku.ac.th") and host != "login.kku.ac.th":
            detected_host = host
        elif re.match(r"^10\.\d+\.\d+\.\d+$", host):
            detected_gw = host
    except Exception:
        pass

    # 2. Probe /status on candidate KKU gateway IPs
    candidates = []
    for ip in (detected_gw, "10.9.11.2", _get_default_gateway_ip()):
        if ip and ip not in candidates:
            candidates.append(ip)

    for ip in candidates:
        try:
            req = urllib.request.Request(
                f"https://{ip}/status",
                headers={"User-Agent": "Mozilla/5.0"},
            )
            with urllib.request.urlopen(req, context=ssl_ctx, timeout=2) as resp:
                html = resp.read().decode("utf-8", errors="ignore")
            if "mikrotik hotspot" in html.lower() or "kku.ac.th" in html.lower():
                detected_gw = detected_gw or ip
                m = re.search(r"(nac\d+\.kku\.ac\.th)", html, re.IGNORECASE)
                if m:
                    detected_host = m.group(1).lower()
                break
        except Exception:
            continue

    if detected_gw or detected_host:
        return (detected_gw or "10.9.11.2", detected_host or "nac11.kku.ac.th")
    return None


def send_webhook(webhook_url: str, message: str) -> bool:
    """Send an alert to Discord/Slack/generic JSON webhook (best-effort)."""
    url = webhook_url.strip()
    if not url:
        return False
    try:
        payload = json.dumps({"content": message, "text": message}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "KKU-Dorm-AutoLogin/1.2",
            },
        )
        with urllib.request.urlopen(req, timeout=4) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


class AutologinEngine:
    """Reusable self-healing captive-portal login engine for CLI and GUI."""

    def __init__(
        self,
        username: str,
        password: str,
        gateway_ip: str = "10.9.11.2",
        portal_host: str = "nac11.kku.ac.th",
        central_url: str = "https://login.kku.ac.th",
        webhook_url: str = "",
        log_fn: Optional[Callable[[str], None]] = None,
        status_fn: Optional[Callable[[str], None]] = None,
        stop_event: Optional[threading.Event] = None,
        telemetry_fn: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self.username = username.strip()
        self.password = password.strip()
        self.gateway_ip = gateway_ip.strip() or "10.9.11.2"
        self.portal_host = portal_host.strip() or "nac11.kku.ac.th"
        self.central_url = (central_url.strip() or "https://login.kku.ac.th").rstrip("/")
        self.webhook_url = webhook_url.strip()
        self.log_fn = log_fn or _safe_print
        self.status_fn = status_fn or (lambda _state: None)
        self.stop_event = stop_event or threading.Event()
        self.telemetry_fn = telemetry_fn
        self.ssl_ctx = _create_unverified_ssl_context()
        self.gateway_headers = {
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64)",
            "Host": self.portal_host,
        }
        self._telemetry_lock = threading.Lock()
        self.state: str = "Stopped"
        self.session_left_sec: Optional[int] = None
        self.last_probe_ms: Optional[float] = None
        self.probe_history: Deque[Tuple[float, float, bool]] = deque(
            maxlen=PROBE_HISTORY_MAXLEN
        )
        self.session_history: Deque[Tuple[float, int]] = deque(
            maxlen=SESSION_HISTORY_MAXLEN
        )
        self.refresh_count: int = 0
        self.last_refresh_dt: Optional[float] = None
        self.fail_count: int = 0
        self.total_fail_count: int = 0
        self.purge_count: int = 0
        self.uptime_start: Optional[float] = None
        self.last_event_msg: str = ""
        self.last_event_ts: Optional[float] = None
        self.last_endpoint: Optional[str] = None
        self.gateway_ok: Optional[bool] = None
        self.purge_ok: Optional[bool] = None
        self.next_status_check_ts: Optional[float] = None
        self.cooldown_until_ts: Optional[float] = None

    def get_telemetry_snapshot(self) -> Dict[str, Any]:
        """Return a thread-safe copy of current live engine telemetry."""
        with self._telemetry_lock:
            return {
                "state": self.state,
                "session_left_sec": self.session_left_sec,
                "last_probe_ms": self.last_probe_ms,
                "probe_history": list(self.probe_history),
                "session_history": list(self.session_history),
                "refresh_count": self.refresh_count,
                "last_refresh_dt": self.last_refresh_dt,
                "fail_count": self.fail_count,
                "total_fail_count": self.total_fail_count,
                "purge_count": self.purge_count,
                "uptime_start": self.uptime_start,
                "last_event_msg": self.last_event_msg,
                "last_event_ts": self.last_event_ts,
                "last_endpoint": self.last_endpoint,
                "gateway_ok": self.gateway_ok,
                "purge_ok": self.purge_ok,
                "next_status_check_ts": self.next_status_check_ts,
                "cooldown_until_ts": self.cooldown_until_ts,
            }

    def _emit_telemetry(self) -> None:
        if self.telemetry_fn is None:
            return
        try:
            self.telemetry_fn(self.get_telemetry_snapshot())
        except Exception:
            pass

    def _record_probe(
        self, elapsed_ms: float, ok: bool, endpoint: Optional[str]
    ) -> None:
        with self._telemetry_lock:
            self.last_probe_ms = elapsed_ms
            if endpoint is not None:
                self.last_endpoint = endpoint
            self.probe_history.append((time.time(), elapsed_ms, ok))
        self._emit_telemetry()

    def _record_session(self, left_sec: Optional[int], ok: bool) -> None:
        with self._telemetry_lock:
            self.gateway_ok = ok
            self.session_left_sec = left_sec
            if left_sec is not None:
                self.session_history.append((time.time(), left_sec))
        self._emit_telemetry()

    def _log(self, msg: str) -> None:
        with self._telemetry_lock:
            self.last_event_msg = msg
            self.last_event_ts = time.time()
        self.log_fn(msg)
        self._emit_telemetry()

    def _set_status(self, state: str) -> None:
        with self._telemetry_lock:
            self.state = state
        self.status_fn(state)
        self._emit_telemetry()

    def _sleep(self, seconds: float) -> bool:
        """Sleep interruptibly; returns True if stop was requested."""
        return self.stop_event.wait(seconds)

    def _probe_online(self) -> bool:
        last_ms: Optional[float] = None
        last_ep: Optional[str] = None
        for url in CHECK_URLS:
            if self.stop_event.is_set():
                return False
            if "gstatic" in url:
                ep = "gstatic"
            elif "cloudflare" in url:
                ep = "cloudflare"
            else:
                ep = url
            t0 = time.monotonic()
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=2) as resp:
                    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
                    last_ms = elapsed_ms
                    last_ep = ep
                    if resp.status == 204:
                        self._record_probe(elapsed_ms, True, ep)
                        return True
            except Exception:
                last_ms = round((time.monotonic() - t0) * 1000.0, 1)
                last_ep = ep
        if last_ms is not None:
            self._record_probe(last_ms, False, last_ep)
        return False

    def is_online(self, retries: int = 1, delay: int = 2) -> bool:
        for attempt in range(retries):
            if self.stop_event.is_set():
                return False
            if self._probe_online():
                return True
            if attempt < retries - 1 and self._sleep(delay):
                return False
        return False

    def purge_kku_sessions(self) -> bool:
        """Clear stale/ghost sessions from KKU Central Session Manager."""
        try:
            cj = http.cookiejar.CookieJar()
            opener = urllib.request.build_opener(
                urllib.request.HTTPCookieProcessor(cj),
                urllib.request.HTTPSHandler(context=self.ssl_ctx),
            )

            auth_payload = base64.b64encode(
                json.dumps(
                    {"username": self.username, "password": self.password}
                ).encode()
            ).decode()
            auth_data = urllib.parse.urlencode({"payload": auth_payload}).encode()
            auth_req = urllib.request.Request(
                f"{self.central_url}/auth/authorize",
                data=auth_data,
                headers={
                    "User-Agent": "Mozilla/5.0",
                    "X-Requested-With": "XMLHttpRequest",
                },
            )

            with opener.open(auth_req, timeout=6) as resp:
                auth_res = json.loads(resp.read().decode())
                if auth_res.get("type") != "success":
                    with self._telemetry_lock:
                        self.purge_ok = False
                    self._log(
                        f"-> [Session Purge]: Authorize failed: {auth_res.get('msg')}"
                    )
                    return False

            sess_req = urllib.request.Request(
                f"{self.central_url}/session",
                headers={"User-Agent": "Mozilla/5.0"},
            )
            with opener.open(sess_req, timeout=6) as resp2:
                html = resp2.read().decode("utf-8", errors="ignore")
                session_values = re.findall(
                    r'name=[\'"]selector\[\][\'\"][^>]*value=[\'"]([^\'"]+)[\'"]',
                    html,
                )

            if not session_values:
                with self._telemetry_lock:
                    self.purge_ok = True
                self._log(
                    "-> [Session Purge]: No active ghost sessions found on central."
                )
                return False

            self._log(
                f"-> [Session Purge]: Found {len(session_values)} ghost session(s). Purging from central..."
            )

            purge_payload = base64.b64encode(
                json.dumps(
                    {
                        "data": session_values,
                        "password": self.password,
                        "username": self.username,
                    }
                ).encode()
            ).decode()
            purge_data = urllib.parse.urlencode({"payload": purge_payload}).encode()
            purge_req = urllib.request.Request(
                f"{self.central_url}/session",
                data=purge_data,
                headers={
                    "User-Agent": "Mozilla/5.0",
                    "X-Requested-With": "XMLHttpRequest",
                },
            )

            with opener.open(purge_req, timeout=6) as resp3:
                purge_res = json.loads(resp3.read().decode())
                with self._telemetry_lock:
                    self.purge_ok = True
                    self.purge_count += 1
                self._log(
                    f"-> [Session Purge]: Central response -> {purge_res.get('msg', 'Done')}"
                )
                return True

        except Exception as exc:
            with self._telemetry_lock:
                self.purge_ok = False
            self._log(f"-> [Session Purge Error]: {exc}")
            return False

    def do_login(self) -> str:
        cookie_jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(cookie_jar),
            urllib.request.HTTPSHandler(context=self.ssl_ctx),
        )

        gateway_error = ""
        try:
            # STEP 0: Clear any local gateway session first
            try:
                opener.open(
                    urllib.request.Request(
                        f"https://{self.gateway_ip}/logout",
                        headers=self.gateway_headers,
                    ),
                    timeout=3,
                )
            except Exception:
                pass

            # STEP 1: Handshake with local MikroTik gateway
            data1 = (
                f"username={urllib.parse.quote(self.username)}"
                f"&password={urllib.parse.quote(self.password)}"
                "&dst=http%3A%2F%2F1.1.1.1&popup=true"
            ).encode("utf-8")
            req1 = urllib.request.Request(
                f"https://{self.gateway_ip}/login",
                data=data1,
                headers=self.gateway_headers,
            )

            with opener.open(req1, timeout=5) as resp1:
                html1 = resp1.read().decode("utf-8", errors="ignore")
                inputs1 = re.findall(
                    r'name=["\']([^"\']+)["\'][^>]*value=["\']([^"\']*)["\']'
                    r'|value=["\']([^"\']*)["\'][^>]*name=["\']([^"\']+)["\']',
                    html1,
                    re.IGNORECASE,
                )
                data_dict1 = {
                    (item[0] or item[3]): (item[1] or item[2]) for item in inputs1
                }
                data_dict1["password"] = self.password
                data_dict1.pop("error", None)

            # STEP 2: Authenticate with KKU Central RADIUS
            data2 = urllib.parse.urlencode(data_dict1).encode("utf-8")
            req2 = urllib.request.Request(
                self.central_url,
                data=data2,
                headers={"User-Agent": "Mozilla/5.0"},
            )

            with opener.open(req2, timeout=5) as resp2:
                html2 = resp2.read().decode("utf-8", errors="ignore")
                inputs2 = re.findall(
                    r'name=["\']([^"\']+)["\'][^>]*value=["\']([^"\']*)["\']'
                    r'|value=["\']([^"\']*)["\'][^>]*name=["\']([^"\']+)["\']',
                    html2,
                    re.IGNORECASE,
                )
                data_dict2 = {
                    (item[0] or item[3]): (item[1] or item[2]) for item in inputs2
                }

            # STEP 3: Callback to local gateway with RADIUS token
            data_dict2["username"] = self.username
            data_dict2["password"] = self.password
            data_dict2["dst"] = "http://1.1.1.1"
            data_dict2["popup"] = "true"

            data3 = urllib.parse.urlencode(data_dict2).encode("utf-8")
            req3 = urllib.request.Request(
                f"https://{self.gateway_ip}/login",
                data=data3,
                headers=self.gateway_headers,
            )

            with opener.open(req3, timeout=5) as resp3:
                html3 = resp3.read().decode("utf-8", errors="ignore")
                err_val_match = re.search(
                    r'name=["\']error["\']\s+value=["\']([^"\']+)["\']',
                    html3,
                    re.IGNORECASE,
                )
                if err_val_match and err_val_match.group(1).strip():
                    gateway_error = err_val_match.group(1).strip()
                    self._log(f"-> [Gateway Message]: {gateway_error}")

        except Exception as exc:
            self._log(f"-> ERROR: {exc}")
            gateway_error = str(exc)

        return gateway_error

    def get_session_left_seconds(self) -> Optional[int]:
        """Query MikroTik /status for remaining session time in seconds."""
        try:
            req = urllib.request.Request(
                f"https://{self.gateway_ip}/status", headers=self.gateway_headers
            )
            with urllib.request.urlopen(req, context=self.ssl_ctx, timeout=3) as resp:
                html = resp.read().decode("utf-8", errors="ignore")
            m = re.search(
                r"connected\s*/\s*left:\s*</td>\s*<td[^>]*>[^/<]+/\s*([^<\r\n]+)<",
                html,
                re.IGNORECASE | re.DOTALL,
            )
            if not m:
                self._record_session(None, False)
                return None
            left_sec = _parse_mikrotik_duration(m.group(1).strip())
            self._record_session(left_sec, left_sec is not None)
            return left_sec
        except Exception:
            self._record_session(None, False)
            return None

    def attempt_recover_once(self) -> bool:
        """Run one login + optional central purge cycle. Returns True if online."""
        t0 = time.monotonic()
        self._set_status("Reconnecting...")
        err = self.do_login()
        if not err and self.is_online(retries=2, delay=1):
            dt = round(time.monotonic() - t0, 2)
            with self._telemetry_lock:
                self.refresh_count += 1
                self.last_refresh_dt = dt
            self._log("-> ✅ Success! Internet is reachable.")
            self._set_status("Online")
            return True

        self._log(
            "-> ⚠️ Login failed or blocked. Initiating Auto-Purge from KKU Central..."
        )
        purged = self.purge_kku_sessions()

        if purged:
            self._log("-> 🔄 Ghost sessions purged! Retrying login immediately...")
            if self._sleep(1):
                return False
            retry_err = self.do_login()
            if not retry_err and self.is_online(retries=2, delay=1):
                dt = round(time.monotonic() - t0, 2)
                with self._telemetry_lock:
                    self.refresh_count += 1
                    self.last_refresh_dt = dt
                self._log(
                    "-> ✅ Success! Recovered automatically after central purge."
                )
                self._set_status("Online")
                return True

        return False

    def run_forever(self) -> None:
        with self._telemetry_lock:
            self.uptime_start = time.time()
            self.fail_count = 0
            self.cooldown_until_ts = None
            self.next_status_check_ts = None
        self._log(
            f"🚀 KKU Autonomous Auto-Relogin (Self-Healing Edition) "
            f"[gateway={self.gateway_ip}, host={self.portal_host}]"
        )
        self._set_status("Checking...")
        fail_count = 0
        last_status_check = 0.0

        while not self.stop_event.is_set():
            if not self.is_online(retries=2, delay=1):
                if self.stop_event.is_set():
                    break
                now_str = datetime.now().strftime("%H:%M:%S")
                self._log(
                    f"[{now_str}] ⚡ Connection lost! Waiting 1s for network to stabilize..."
                )
                self._set_status("Stabilizing...")

                if self._sleep(1):
                    break

                if self.attempt_recover_once():
                    if fail_count > 0 and self.webhook_url:
                        send_webhook(
                            self.webhook_url,
                            f"✅ [KKU Auto-Login] Recovered online after {fail_count} failed attempt(s)!",
                        )
                    fail_count = 0
                    last_status_check = time.monotonic()
                    with self._telemetry_lock:
                        self.fail_count = 0
                        self.cooldown_until_ts = None
                        self.next_status_check_ts = time.time() + STATUS_CHECK_INTERVAL_SEC
                    if self._sleep(3):
                        break
                    continue

                if self.stop_event.is_set():
                    break

                cooldown = COOLDOWN_SCHEDULE[
                    min(fail_count, len(COOLDOWN_SCHEDULE) - 1)
                ]
                fail_count += 1
                with self._telemetry_lock:
                    self.fail_count = fail_count
                    self.total_fail_count += 1
                    self.cooldown_until_ts = time.time() + cooldown
                self._set_status(f"Cooldown ({cooldown}s)")
                self._log(
                    f"-> ❌ Still blocked (attempt #{fail_count}). Applying {cooldown}s cooldown to avoid server rate limit..."
                )
                if fail_count == 1 and self.webhook_url:
                    send_webhook(
                        self.webhook_url,
                        f"⚠️ [KKU Auto-Login] Connection blocked/outage detected (gateway={self.gateway_ip}). Entering progressive cooldown...",
                    )
                if self._sleep(cooldown):
                    break
            else:
                fail_count = 0
                with self._telemetry_lock:
                    self.fail_count = 0
                    self.cooldown_until_ts = None
                self._set_status("Online")

                now_mono = time.monotonic()
                if now_mono - last_status_check >= STATUS_CHECK_INTERVAL_SEC:
                    last_status_check = now_mono
                    with self._telemetry_lock:
                        self.next_status_check_ts = time.time() + STATUS_CHECK_INTERVAL_SEC
                    left_sec = self.get_session_left_seconds()
                    if (
                        left_sec is not None
                        and left_sec <= PROACTIVE_REFRESH_MARGIN_SEC
                    ):
                        now_str = datetime.now().strftime("%H:%M:%S")
                        self._log(
                            f"[{now_str}] 🔁 Session expiring in {left_sec}s. Proactively refreshing..."
                        )
                        if self.attempt_recover_once():
                            last_status_check = time.monotonic()
                            with self._telemetry_lock:
                                self.next_status_check_ts = time.time() + STATUS_CHECK_INTERVAL_SEC
                            if self._sleep(3):
                                break
                            continue

                if self._sleep(3):
                    break

        with self._telemetry_lock:
            self.next_status_check_ts = None
            self.cooldown_until_ts = None
        self._set_status("Stopped")


def main() -> None:
    load_dotenv(Path(__file__).resolve().parent / ".env")

    username = os.environ.get("KKU_USERNAME", "").strip()
    password = os.environ.get("KKU_PASSWORD", "").strip()
    gateway_ip = os.environ.get("KKU_GATEWAY_IP", "10.9.11.2").strip()
    portal_host = os.environ.get("KKU_PORTAL_HOST", "nac11.kku.ac.th").strip()
    central_url = os.environ.get("KKU_CENTRAL_URL", "https://login.kku.ac.th").strip()
    webhook_url = os.environ.get("KKU_WEBHOOK_URL", "").strip()

    if not username or not password:
        print(
            "❌ Missing KKU_USERNAME or KKU_PASSWORD.\n"
            "   Please copy .env.example to .env and fill in your credentials,\n"
            "   or pass them via environment variables.",
            file=sys.stderr,
            flush=True,
        )
        sys.exit(1)

    engine = AutologinEngine(
        username=username,
        password=password,
        gateway_ip=gateway_ip,
        portal_host=portal_host,
        central_url=central_url,
        webhook_url=webhook_url,
    )
    try:
        engine.run_forever()
    except KeyboardInterrupt:
        engine.stop_event.set()
        print("\n👋 Stopped by user.", flush=True)


if __name__ == "__main__":
    main()
