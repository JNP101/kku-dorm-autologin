#!/usr/bin/env python3
"""
KKU Dormitory Captive Portal Auto-Relogin (Self-Healing Edition)
- Dual-endpoint connectivity probe (Google + Cloudflare 204) with retry guard
- 3-step MikroTik + KKU Central RADIUS login handshake
- Automatic central ghost-session purge (login.kku.ac.th/session)
- Progressive cooldown backoff to prevent rate limiting during long outages
"""

import base64
import http.cookiejar
import json
import os
import re
import ssl
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path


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


load_dotenv(Path(__file__).resolve().parent / ".env")

USERNAME = os.environ.get("KKU_USERNAME", "").strip()
PASSWORD = os.environ.get("KKU_PASSWORD", "").strip()
GATEWAY_IP = os.environ.get("KKU_GATEWAY_IP", "10.9.11.2").strip()
PORTAL_HOST = os.environ.get("KKU_PORTAL_HOST", "nac11.kku.ac.th").strip()
CENTRAL_URL = os.environ.get("KKU_CENTRAL_URL", "https://login.kku.ac.th").rstrip("/")

if not USERNAME or not PASSWORD:
    print(
        "❌ Missing KKU_USERNAME or KKU_PASSWORD.\n"
        "   Please copy .env.example to .env and fill in your credentials,\n"
        "   or pass them via environment variables.",
        file=sys.stderr,
        flush=True,
    )
    sys.exit(1)

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE

GATEWAY_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64)",
    "Host": PORTAL_HOST,
}

CHECK_URLS = (
    "http://connectivitycheck.gstatic.com/generate_204",
    "http://cp.cloudflare.com/generate_204",
)

COOLDOWN_SCHEDULE = (30, 60, 120, 300)


def _probe_online() -> bool:
    for url in CHECK_URLS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                if resp.status == 204:
                    return True
        except Exception:
            pass
    return False


def is_online(retries: int = 1, delay: int = 2) -> bool:
    for attempt in range(retries):
        if _probe_online():
            return True
        if attempt < retries - 1:
            time.sleep(delay)
    return False


def purge_kku_sessions() -> bool:
    """Clear stale/ghost sessions from KKU Central Session Manager."""
    try:
        cj = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(cj),
            urllib.request.HTTPSHandler(context=ctx),
        )

        # Step A: Authorize into Session Manager
        auth_payload = base64.b64encode(
            json.dumps({"username": USERNAME, "password": PASSWORD}).encode()
        ).decode()
        auth_data = urllib.parse.urlencode({"payload": auth_payload}).encode()
        auth_req = urllib.request.Request(
            f"{CENTRAL_URL}/auth/authorize",
            data=auth_data,
            headers={"User-Agent": "Mozilla/5.0", "X-Requested-With": "XMLHttpRequest"},
        )

        with opener.open(auth_req, timeout=6) as resp:
            auth_res = json.loads(resp.read().decode())
            if auth_res.get("type") != "success":
                print(
                    f"-> [Session Purge]: Authorize failed: {auth_res.get('msg')}",
                    flush=True,
                )
                return False

        # Step B: Fetch active session IDs
        sess_req = urllib.request.Request(
            f"{CENTRAL_URL}/session", headers={"User-Agent": "Mozilla/5.0"}
        )
        with opener.open(sess_req, timeout=6) as resp2:
            html = resp2.read().decode("utf-8", errors="ignore")
            session_values = re.findall(
                r'name=[\'"]selector\[\][\'\"][^>]*value=[\'"]([^\'"]+)[\'"]', html
            )

        if not session_values:
            print(
                "-> [Session Purge]: No active ghost sessions found on central.",
                flush=True,
            )
            return False

        print(
            f"-> [Session Purge]: Found {len(session_values)} ghost session(s). Purging from central...",
            flush=True,
        )

        # Step C: Disconnect all stale sessions
        purge_payload = base64.b64encode(
            json.dumps(
                {
                    "data": session_values,
                    "password": PASSWORD,
                    "username": USERNAME,
                }
            ).encode()
        ).decode()
        purge_data = urllib.parse.urlencode({"payload": purge_payload}).encode()
        purge_req = urllib.request.Request(
            f"{CENTRAL_URL}/session",
            data=purge_data,
            headers={"User-Agent": "Mozilla/5.0", "X-Requested-With": "XMLHttpRequest"},
        )

        with opener.open(purge_req, timeout=6) as resp3:
            purge_res = json.loads(resp3.read().decode())
            print(
                f"-> [Session Purge]: Central response -> {purge_res.get('msg', 'Done')}",
                flush=True,
            )
            return True

    except Exception as exc:
        print(f"-> [Session Purge Error]: {exc}", flush=True)
        return False


def do_login() -> str:
    cookie_jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(cookie_jar),
        urllib.request.HTTPSHandler(context=ctx),
    )

    gateway_error = ""
    try:
        # STEP 0: Clear any local gateway session first
        try:
            opener.open(
                urllib.request.Request(
                    f"https://{GATEWAY_IP}/logout", headers=GATEWAY_HEADERS
                ),
                timeout=3,
            )
        except Exception:
            pass

        # STEP 1: Handshake with local MikroTik gateway
        data1 = (
            f"username={urllib.parse.quote(USERNAME)}"
            f"&password={urllib.parse.quote(PASSWORD)}"
            "&dst=http%3A%2F%2F1.1.1.1&popup=true"
        ).encode("utf-8")
        req1 = urllib.request.Request(
            f"https://{GATEWAY_IP}/login", data=data1, headers=GATEWAY_HEADERS
        )

        with opener.open(req1, timeout=5) as resp1:
            html1 = resp1.read().decode("utf-8", errors="ignore")
            inputs1 = re.findall(
                r'name=["\']([^"\']+)["\'][^>]*value=["\']([^"\']*)["\']'
                r'|value=["\']([^"\']*)["\'][^>]*name=["\']([^"\']+)["\']',
                html1,
                re.IGNORECASE,
            )
            data_dict1 = {(item[0] or item[3]): (item[1] or item[2]) for item in inputs1}
            data_dict1["password"] = PASSWORD
            data_dict1.pop("error", None)

        # STEP 2: Authenticate with KKU Central RADIUS
        data2 = urllib.parse.urlencode(data_dict1).encode("utf-8")
        req2 = urllib.request.Request(
            CENTRAL_URL, data=data2, headers={"User-Agent": "Mozilla/5.0"}
        )

        with opener.open(req2, timeout=5) as resp2:
            html2 = resp2.read().decode("utf-8", errors="ignore")
            inputs2 = re.findall(
                r'name=["\']([^"\']+)["\'][^>]*value=["\']([^"\']*)["\']'
                r'|value=["\']([^"\']*)["\'][^>]*name=["\']([^"\']+)["\']',
                html2,
                re.IGNORECASE,
            )
            data_dict2 = {(item[0] or item[3]): (item[1] or item[2]) for item in inputs2}

        # STEP 3: Callback to local gateway with RADIUS token
        data_dict2["username"] = USERNAME
        data_dict2["password"] = PASSWORD
        data_dict2["dst"] = "http://1.1.1.1"
        data_dict2["popup"] = "true"

        data3 = urllib.parse.urlencode(data_dict2).encode("utf-8")
        req3 = urllib.request.Request(
            f"https://{GATEWAY_IP}/login", data=data3, headers=GATEWAY_HEADERS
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
                print(f"-> [Gateway Message]: {gateway_error}", flush=True)

    except Exception as exc:
        print(f"-> ERROR: {exc}", flush=True)
        gateway_error = str(exc)

    return gateway_error


def main() -> None:
    print(
        f"🚀 KKU Autonomous Auto-Relogin (Self-Healing Edition) "
        f"[gateway={GATEWAY_IP}, host={PORTAL_HOST}]",
        flush=True,
    )
    fail_count = 0

    while True:
        if not is_online(retries=3, delay=2):
            now_str = datetime.now().strftime("%H:%M:%S")
            print(
                f"[{now_str}] ⚡ Connection lost! Waiting 10s for network to stabilize...",
                flush=True,
            )

            time.sleep(10)

            do_login()
            time.sleep(5)

            if is_online():
                print("-> ✅ Success! Internet is reachable.", flush=True)
                fail_count = 0
                time.sleep(10)
                continue

            print(
                "-> ⚠️ Login failed or blocked. Initiating Auto-Purge from KKU Central...",
                flush=True,
            )
            purged = purge_kku_sessions()

            if purged:
                print(
                    "-> 🔄 Ghost sessions purged! Retrying login immediately...",
                    flush=True,
                )
                time.sleep(3)
                do_login()
                time.sleep(5)

                if is_online():
                    print(
                        "-> ✅ Success! Recovered automatically after central purge.",
                        flush=True,
                    )
                    fail_count = 0
                    time.sleep(10)
                    continue

            cooldown = COOLDOWN_SCHEDULE[min(fail_count, len(COOLDOWN_SCHEDULE) - 1)]
            fail_count += 1
            print(
                f"-> ❌ Still blocked (attempt #{fail_count}). Applying {cooldown}s cooldown to avoid server rate limit...",
                flush=True,
            )
            time.sleep(cooldown)
        else:
            fail_count = 0
            time.sleep(5)


if __name__ == "__main__":
    main()
