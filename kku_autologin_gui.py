#!/usr/bin/env python3
"""
KKU Dorm Auto-Login Desktop App (GUI + System Tray)
LifeOS-inspired monochrome Swiss / editorial technical UI built with pure
Python stdlib tkinter + Canvas (plus optional pystray + Pillow for system tray).
"""

import json
import os
import queue
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

try:
    import tkinter as tk
    from tkinter import font as tkfont
    from tkinter import messagebox

    HAS_TK = True
    _TK_IMPORT_ERROR: Optional[Exception] = None
except ImportError as exc:
    tk = None  # type: ignore[assignment]
    tkfont = None  # type: ignore[assignment]
    messagebox = None  # type: ignore[assignment]
    HAS_TK = False
    _TK_IMPORT_ERROR = exc

from kku_autologin import (
    COOLDOWN_SCHEDULE,
    PROACTIVE_REFRESH_MARGIN_SEC,
    STATUS_CHECK_INTERVAL_SEC,
    AutologinEngine,
    detect_dorm_gateway,
    load_dotenv,
    send_webhook,
)

try:
    from PIL import Image, ImageDraw

    HAS_PIL = True
except ImportError:
    Image = None  # type: ignore[assignment]
    ImageDraw = None  # type: ignore[assignment]
    HAS_PIL = False

try:
    import pystray

    HAS_TRAY = HAS_PIL
except ImportError:
    pystray = None  # type: ignore[assignment]
    HAS_TRAY = False


APP_NAME = "KKU Dorm Auto-Login"
BRAND_NAME = "KKU Net"
APP_VERSION = "V1.3.1"
REG_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
REG_VALUE_NAME = "KKUDormAutoLogin"
SESSION_MAX_SEC = 86400
LATENCY_REF_MAX_MS = 500.0
MIN_CHART_RANGE_MS = 20.0

# ---------------------------------------------------------------------------
# Design Tokens (LifeOS Monochrome Swiss / Editorial Technical)
# ---------------------------------------------------------------------------
TOKENS: Dict[str, Any] = {
    "bg": "#FFFFFF",
    "surface": "#FFFFFF",
    "surface_subtle": "#FAFAFA",
    "surface_flow": "#F4F5F6",
    "track": "#E5E7EB",
    "area_fill": "#F4F5F6",
    "grid": "#F3F4F6",
    "border": "#E5E7EB",
    "border_strong": "#D1D5DB",
    "ink": "#0A0A0A",
    "ink_hover": "#262626",
    "ink_secondary": "#374151",
    "muted": "#6B7280",
    "subtle": "#9CA3AF",
    "nav_num_active": "#D1D5DB",
    "dot_online": "#10B981",
    "dot_warn": "#F59E0B",
    "dot_stopped": "#9CA3AF",
    "radius_card": 10,
    "radius_inner": 9,
    "radius_btn": 8,
    "radius_nav": 8,
    "radius_badge": 6,
    "sidebar_w": 210,
    "win_w": 1040,
    "win_h": 700,
    "win_min_w": 920,
    "win_min_h": 620,
}

SANS_CANDIDATES = (
    "Google Sans",
    "Inter",
    "Segoe UI",
    "SF Pro Text",
    "Noto Sans",
    "Helvetica",
    "DejaVu Sans",
)
MONO_CANDIDATES = (
    "JetBrainsMono Nerd Font Mono",
    "JetBrains Mono",
    "Cascadia Mono",
    "Consolas",
    "SF Mono",
    "DejaVu Sans Mono",
    "Courier",
)


def _exit_missing_tk(err: Optional[Exception]) -> None:
    print(
        f"❌ Cannot start GUI because tkinter is missing ({err}).\n"
        "   On Arch/CachyOS: sudo pacman -S tk\n"
        "   On Ubuntu/Debian: sudo apt install python3-tk",
        file=sys.stderr,
    )
    sys.exit(1)


# ---------------------------------------------------------------------------
# Config & OS Integration (Preserves exact existing schema and behavior)
# ---------------------------------------------------------------------------
def get_config_path() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home())) / "KKU-AutoLogin"
    else:
        base = Path.home() / ".config" / "kku-autologin"
    base.mkdir(parents=True, exist_ok=True)
    return base / "config.json"


def load_config() -> Dict[str, Any]:
    cfg_path = get_config_path()
    defaults: Dict[str, Any] = {
        "username": "",
        "password": "",
        "gateway_ip": "10.9.11.2",
        "portal_host": "nac11.kku.ac.th",
        "central_url": "https://login.kku.ac.th",
        "webhook_url": "",
        "auto_connect": True,
    }
    if cfg_path.is_file():
        try:
            saved = json.loads(cfg_path.read_text(encoding="utf-8"))
            defaults.update({k: v for k, v in saved.items() if k in defaults})
            return defaults
        except Exception:
            pass

    # Fallback: read adjacent .env if present
    load_dotenv(Path(__file__).resolve().parent / ".env")
    defaults["username"] = os.environ.get("KKU_USERNAME", defaults["username"])
    defaults["password"] = os.environ.get("KKU_PASSWORD", defaults["password"])
    defaults["gateway_ip"] = os.environ.get("KKU_GATEWAY_IP", defaults["gateway_ip"])
    defaults["portal_host"] = os.environ.get("KKU_PORTAL_HOST", defaults["portal_host"])
    defaults["central_url"] = os.environ.get("KKU_CENTRAL_URL", defaults["central_url"])
    defaults["webhook_url"] = os.environ.get("KKU_WEBHOOK_URL", defaults["webhook_url"])
    return defaults


def save_config(data: Dict[str, Any]) -> None:
    cfg_path = get_config_path()
    cfg_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    if sys.platform != "win32":
        try:
            os.chmod(cfg_path, 0o600)
        except OSError:
            pass


def is_windows_autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, REG_RUN_KEY, 0, winreg.KEY_READ
        ) as key:
            winreg.QueryValueEx(key, REG_VALUE_NAME)
            return True
    except OSError:
        return False


def set_windows_autostart(enabled: bool) -> None:
    if sys.platform != "win32":
        return
    import winreg

    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, REG_RUN_KEY, 0, winreg.KEY_SET_VALUE
    ) as key:
        if enabled:
            if getattr(sys, "frozen", False):
                cmd = f'"{sys.executable}" --minimized'
            else:
                cmd = f'"{sys.executable}" "{Path(__file__).resolve()}" --minimized'
            winreg.SetValueEx(key, REG_VALUE_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(key, REG_VALUE_NAME)
            except FileNotFoundError:
                pass


# ---------------------------------------------------------------------------
# Pure Formatting, Analytics & Geometry Helpers (Testable without tkinter)
# ---------------------------------------------------------------------------
def pick_font_family(
    available: Sequence[str], candidates: Sequence[str], fallback: str
) -> str:
    """Return the first available font family matching candidates (case-insensitive)."""
    lookup = {name.lower(): name for name in available}
    for cand in candidates:
        if cand.lower() in lookup:
            return lookup[cand.lower()]
    return fallback


def status_dot_color(state: str) -> str:
    """Return subtle semantic dot color for tray icon / live indicator."""
    if state == "Online":
        return TOKENS["dot_online"]
    if state == "Stopped" or not state:
        return TOKENS["dot_stopped"]
    return TOKENS["dot_warn"]


def format_headline(state: str) -> str:
    """Return editorial dashboard headline reflecting real engine state."""
    if state == "Online":
        return "All systems online"
    if state == "Stopped" or not state:
        return "Monitoring paused"
    if state.startswith("Cooldown"):
        return "Cooldown active"
    if state == "Reconnecting...":
        return "Reconnecting..."
    if state == "Stabilizing...":
        return "Stabilizing link"
    if state == "Checking...":
        return "Checking connection"
    return state


def format_version_tag(state: str) -> str:
    """Return sidebar mono status badge like 'V1.3.1 // ACTIVE'."""
    if state == "Online":
        label = "ACTIVE"
    elif state == "Stopped" or not state:
        label = "PAUSED"
    elif state.startswith("Cooldown"):
        label = "COOLDOWN"
    elif state == "Reconnecting...":
        label = "SYNCING"
    else:
        label = "CHECKING"
    return f"{APP_VERSION} // {label}"


def format_session_left(seconds: Optional[int]) -> str:
    if seconds is None:
        return "—"
    sec = max(0, int(seconds))
    hours, rem = divmod(sec, 3600)
    mins, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {mins:02d}m"
    if mins > 0:
        return f"{mins}m {secs:02d}s"
    return f"{secs}s"


def format_uptime(uptime_start: Optional[float], now_ts: Optional[float] = None) -> str:
    if uptime_start is None:
        return "—"
    now = time.time() if now_ts is None else now_ts
    elapsed = max(0, int(now - uptime_start))
    hours, rem = divmod(elapsed, 3600)
    mins, secs = divmod(rem, 60)
    return f"{hours:02d}:{mins:02d}:{secs:02d}"


def format_endpoint_label(ep: Optional[str]) -> str:
    """Return exact CHECK_URLS path label for Analytics/Gateway readback."""
    if ep == "gstatic":
        return "connectivitycheck.gstatic.com/generate_204"
    if ep == "cloudflare":
        return "cp.cloudflare.com/generate_204"
    return ep or "—"


def format_latency(ms: Optional[float]) -> str:
    if ms is None:
        return "—"
    return f"{round(ms):.0f} ms" if ms >= 10 else f"{ms:.1f} ms"


def truncate_text(text: str, max_len: int = 56) -> str:
    clean = " ".join((text or "").split())
    if len(clean) <= max_len:
        return clean
    return clean[: max(0, max_len - 1)].rstrip() + "…"


def empty_telemetry() -> Dict[str, Any]:
    return {
        "state": "Stopped",
        "session_left_sec": None,
        "last_probe_ms": None,
        "probe_history": [],
        "session_history": [],
        "refresh_count": 0,
        "last_refresh_dt": None,
        "fail_count": 0,
        "total_fail_count": 0,
        "purge_count": 0,
        "uptime_start": None,
        "last_event_msg": "",
        "last_event_ts": None,
        "last_endpoint": None,
        "gateway_ok": None,
        "purge_ok": None,
        "next_status_check_ts": None,
        "cooldown_until_ts": None,
    }


def compute_health_checks(
    telemetry: Dict[str, Any], cfg: Dict[str, Any], engine_alive: bool
) -> List[Tuple[str, str, Optional[bool]]]:
    """Return 4 real health check rows: (title, code, status)."""
    state = telemetry.get("state", "Stopped")
    p01 = bool(engine_alive and state != "Stopped")

    probe_history = telemetry.get("probe_history") or []
    p02: Optional[bool] = bool(probe_history[-1][2]) if probe_history else None

    gw_ok = telemetry.get("gateway_ok")
    p03: Optional[bool] = None if gw_ok is None else bool(gw_ok)

    creds_ready = bool(
        (cfg.get("username") or "").strip()
        and (cfg.get("password") or "").strip()
        and (cfg.get("central_url") or "").strip()
    )
    purge_ok = telemetry.get("purge_ok")
    if purge_ok is False:
        p04: Optional[bool] = False
    elif purge_ok is True or creds_ready:
        p04 = True
    else:
        p04 = None

    return [
        ("Engine Running", "P01", p01),
        ("Dual 204 Probe", "P02", p02),
        ("Gateway /status", "P03", p03),
        ("Ghost Purge Ready", "P04", p04),
    ]


def compute_probe_stats(
    probe_history: Sequence[Tuple[float, float, bool]]
) -> Dict[str, Optional[float]]:
    """Compute real latency stats exclusively from observed probe_history."""
    if not probe_history:
        return {
            "avg_ms": None,
            "min_ms": None,
            "max_ms": None,
            "success_rate": None,
            "count": 0.0,
        }
    ok_samples = [float(ms) for _ts, ms, ok in probe_history if ok]
    all_samples = [float(ms) for _ts, ms, _ok in probe_history]
    pool = ok_samples if ok_samples else all_samples
    success_rate = (len(ok_samples) / len(probe_history)) * 100.0
    return {
        "avg_ms": round(sum(pool) / len(pool), 1),
        "min_ms": round(min(pool), 1),
        "max_ms": round(max(pool), 1),
        "success_rate": round(success_rate, 1),
        "count": float(len(probe_history)),
    }


def filter_log_entries(entries: Sequence[str], mode: str) -> List[str]:
    """Filter activity log lines by 'All', 'Refreshes', or 'Errors'."""
    if mode == "All":
        return list(entries)
    if mode == "Refreshes":
        keywords = (
            "refresh",
            "re-login",
            "login",
            "purge",
            "recovered",
            "success",
            "proactively",
            "detected gateway",
        )
    elif mode == "Errors":
        keywords = (
            "error",
            "fail",
            "blocked",
            "lost",
            "cooldown",
            "warning",
            "could not",
            "⚠️",
            "❌",
        )
    else:
        return list(entries)
    return [line for line in entries if any(kw in line.lower() for kw in keywords)]


def _round_rect_coords(
    x1: float, y1: float, x2: float, y2: float, r: float
) -> List[float]:
    r = max(0.0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    return [
        x1 + r, y1,
        x1 + r, y1,
        x2 - r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1 + r,
        x1, y1,
    ]


def compute_smooth_curve(
    pts: Sequence[Tuple[float, float]],
    min_y: float,
    max_y: float,
    steps: int = 8,
) -> List[Tuple[float, float]]:
    """
    Generate clamped Catmull-Rom spline samples through pts.
    Clamps Y strictly within [min_y, max_y] so curves never overshoot below 0.
    """
    n = len(pts)
    if n <= 2 or steps <= 1:
        return list(pts)
    lo = min(min_y, max_y)
    hi = max(min_y, max_y)
    out: List[Tuple[float, float]] = []
    for i in range(n - 1):
        p0 = pts[i - 1] if i > 0 else pts[i]
        p1 = pts[i]
        p2 = pts[i + 1]
        p3 = pts[i + 2] if i + 2 < n else pts[i + 1]
        for s in range(steps):
            t = s / float(steps)
            t2 = t * t
            t3 = t2 * t
            x = 0.5 * (
                (2 * p1[0])
                + (-p0[0] + p2[0]) * t
                + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2
                + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3
            )
            y = 0.5 * (
                (2 * p1[1])
                + (-p0[1] + p2[1]) * t
                + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2
                + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3
            )
            y = max(lo, min(hi, y))
            out.append((x, y))
    out.append(pts[-1])
    return out


def make_tray_image(color: str) -> "Image.Image":
    """Crisp monochrome LifeOS tray badge with small semantic status dot."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # Monochrome rounded tile
    draw.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(10, 10, 10, 255))
    # Minimal geometric inner ring (Wi-Fi / node motif)
    draw.ellipse((18, 18, 46, 46), outline=(255, 255, 255, 240), width=4)
    draw.ellipse((28, 28, 36, 36), fill=(255, 255, 255, 240))
    # Tiny status dot bottom-right with dark halo
    draw.ellipse((42, 42, 62, 62), fill=(255, 255, 255, 255))
    draw.ellipse((45, 45, 59, 59), fill=color)
    return img


# ---------------------------------------------------------------------------
# Pure-Tkinter Vector Primitives (Crisp flat 1px Swiss UI on Win & Linux)
# ---------------------------------------------------------------------------
if HAS_TK:

    class RoundedCard(tk.Canvas):
        """Flat white card with 1px rounded hairline border and inner Frame."""

        def __init__(
            self,
            master: Any,
            *,
            bg: str = TOKENS["bg"],
            fill: str = TOKENS["surface"],
            border: str = TOKENS["border"],
            radius: int = TOKENS["radius_card"],
            pad_x: int = 16,
            pad_y: int = 14,
            **kwargs: Any,
        ) -> None:
            super().__init__(
                master, bg=bg, bd=0, highlightthickness=0, **kwargs
            )
            self._fill = fill
            self._border = border
            self._radius = radius
            self._pad_x = pad_x
            self._pad_y = pad_y
            self.body = tk.Frame(self, bg=fill, bd=0, highlightthickness=0)
            self._rect_id: Optional[int] = None
            self._win_id = self.create_window(
                pad_x, pad_y, anchor="nw", window=self.body
            )
            self.bind("<Configure>", self._on_configure)
            self.body.bind("<Configure>", self._on_body_configure)

        def _draw_bg(self, w: int, h: int) -> None:
            if w < 4 or h < 4:
                return
            pts = _round_rect_coords(0.5, 0.5, w - 1.5, h - 1.5, self._radius)
            if self._rect_id is None:
                self._rect_id = self.create_polygon(
                    pts,
                    smooth=True,
                    fill=self._fill,
                    outline=self._border,
                    width=1,
                )
                self.tag_lower(self._rect_id)
            else:
                self.coords(self._rect_id, *pts)

        def _on_configure(self, event: Any) -> None:
            w = max(1, event.width)
            h = max(1, event.height)
            self._draw_bg(w, h)
            inner_w = max(1, w - self._pad_x * 2)
            inner_h = max(1, h - self._pad_y * 2)
            self.itemconfigure(self._win_id, width=inner_w, height=inner_h)

        def _on_body_configure(self, _event: Any) -> None:
            req_h = self.body.winfo_reqheight() + self._pad_y * 2
            if int(float(self.cget("height") or 0)) == 0 and req_h > 0:
                self.configure(height=req_h)

        def sync_min_height(self) -> None:
            self.body.update_idletasks()
            req_h = self.body.winfo_reqheight() + self._pad_y * 2
            self.configure(height=max(req_h, 24))

    class PillButton(tk.Canvas):
        """Flat rounded Swiss button supporting 'solid', 'outline', and 'subtle'."""

        def __init__(
            self,
            master: Any,
            text: str,
            command: Callable[[], None],
            font: Tuple[Any, ...],
            *,
            variant: str = "outline",
            bg: str = TOKENS["bg"],
            height: int = 32,
            pad_x: int = 16,
            radius: int = TOKENS["radius_btn"],
        ) -> None:
            self._text = text
            self._command = command
            self._font = font
            self._variant = variant
            self._height = height
            self._pad_x = pad_x
            self._radius = radius
            self._hover = False
            self._disabled = False
            self._active = False
            fobj = tkfont.Font(font=font)
            width = max(56, fobj.measure(text) + pad_x * 2)
            super().__init__(
                master,
                width=width,
                height=height,
                bg=bg,
                bd=0,
                highlightthickness=0,
                cursor="hand2",
                takefocus=1,
            )
            self.bind("<Enter>", self._on_enter)
            self.bind("<Leave>", self._on_leave)
            self.bind("<ButtonRelease-1>", self._on_click)
            self.bind("<Return>", lambda _e: self._on_click(None))
            self.bind("<space>", lambda _e: self._on_click(None))
            self._render()

        def configure_text(self, text: str) -> None:
            self._text = text
            fobj = tkfont.Font(font=self._font)
            width = max(56, fobj.measure(text) + self._pad_x * 2)
            self.configure(width=width)
            self._render()

        def set_variant(self, variant: str) -> None:
            self._variant = variant
            self._render()

        def set_disabled(self, disabled: bool) -> None:
            self._disabled = disabled
            self.configure(cursor="" if disabled else "hand2")
            self._render()

        def _palette(self) -> Tuple[str, str, str]:
            if self._variant == "solid":
                fill = TOKENS["ink_hover"] if self._hover and not self._disabled else TOKENS["ink"]
                if self._disabled:
                    fill = TOKENS["subtle"]
                return fill, fill, "#FFFFFF"
            if self._variant == "subtle":
                fill = TOKENS["border"] if self._hover and not self._disabled else TOKENS["track"]
                return fill, fill, TOKENS["ink"] if not self._disabled else TOKENS["subtle"]
            # outline
            fill = TOKENS["surface_subtle"] if self._hover and not self._disabled else "#FFFFFF"
            border = TOKENS["border_strong"] if not self._disabled else TOKENS["border"]
            fg = TOKENS["ink"] if not self._disabled else TOKENS["subtle"]
            return fill, border, fg

        def _render(self) -> None:
            self.delete("all")
            w = int(float(self.cget("width")))
            h = int(float(self.cget("height")))
            fill, border, fg = self._palette()
            pts = _round_rect_coords(0.5, 0.5, w - 1.5, h - 1.5, self._radius)
            self.create_polygon(pts, smooth=True, fill=fill, outline=border, width=1)
            self.create_text(w / 2.0, h / 2.0, text=self._text, fill=fg, font=self._font)

        def _on_enter(self, _e: Any) -> None:
            self._hover = True
            self._render()

        def _on_leave(self, _e: Any) -> None:
            self._hover = False
            self._render()

        def _on_click(self, _e: Any) -> None:
            if not self._disabled and self._command:
                self._command()

    class NavPill(tk.Canvas):
        """Sidebar navigation pill: '01  Dashboard'."""

        def __init__(
            self,
            master: Any,
            index_str: str,
            label: str,
            command: Callable[[], None],
            font_num: Tuple[Any, ...],
            font_label: Tuple[Any, ...],
            *,
            width: int = 186,
            height: int = 34,
        ) -> None:
            super().__init__(
                master,
                width=width,
                height=height,
                bg=TOKENS["bg"],
                bd=0,
                highlightthickness=0,
                cursor="hand2",
                takefocus=1,
            )
            self._index_str = index_str
            self._label = label
            self._command = command
            self._font_num = font_num
            self._font_label = font_label
            self._height = height
            self._active = False
            self._hover = False
            self.bind("<Configure>", lambda _e: self._render())
            self.bind("<Enter>", self._on_enter)
            self.bind("<Leave>", self._on_leave)
            self.bind("<ButtonRelease-1>", lambda _e: self._command())
            self.bind("<Return>", lambda _e: self._command())

        def set_active(self, active: bool) -> None:
            self._active = active
            self._render()

        def _on_enter(self, _e: Any) -> None:
            self._hover = True
            self._render()

        def _on_leave(self, _e: Any) -> None:
            self._hover = False
            self._render()

        def _render(self) -> None:
            self.delete("all")
            w = max(self.winfo_width(), 120)
            h = self._height
            if self._active:
                pts = _round_rect_coords(0, 1, w - 1, h - 1, TOKENS["radius_nav"])
                self.create_polygon(
                    pts, smooth=True, fill=TOKENS["ink"], outline=TOKENS["ink"], width=1
                )
                num_fg = TOKENS["nav_num_active"]
                lbl_fg = "#FFFFFF"
            else:
                if self._hover:
                    pts = _round_rect_coords(0, 1, w - 1, h - 1, TOKENS["radius_nav"])
                    self.create_polygon(
                        pts,
                        smooth=True,
                        fill=TOKENS["track"],
                        outline=TOKENS["track"],
                        width=1,
                    )
                num_fg = TOKENS["subtle"]
                lbl_fg = TOKENS["ink_secondary"]
            self.create_text(
                12, h / 2.0, text=self._index_str, anchor="w", fill=num_fg, font=self._font_num
            )
            self.create_text(
                34, h / 2.0, text=self._label, anchor="w", fill=lbl_fg, font=self._font_label
            )

    class ProgressBar(tk.Canvas):
        """Thin LifeOS-style rounded horizontal progress bar."""

        def __init__(self, master: Any, *, height: int = 6, bg: str = "#FFFFFF") -> None:
            super().__init__(
                master, height=height, bg=bg, bd=0, highlightthickness=0
            )
            self._ratio = 0.0
            self.bind("<Configure>", lambda _e: self._render())

        def set_ratio(self, ratio: float) -> None:
            self._ratio = max(0.0, min(1.0, float(ratio)))
            self._render()

        def _render(self) -> None:
            self.delete("all")
            w = max(self.winfo_width(), 40)
            h = max(self.winfo_height(), 4)
            r = h / 2.0
            tpts = _round_rect_coords(0, 0, w - 1, h - 1, r)
            self.create_polygon(
                tpts, smooth=True, fill=TOKENS["track"], outline=TOKENS["track"], width=1
            )
            if self._ratio > 0.0:
                fw = max(h, (w - 1) * self._ratio)
                fpts = _round_rect_coords(0, 0, min(w - 1, fw), h - 1, r)
                self.create_polygon(
                    fpts, smooth=True, fill=TOKENS["ink"], outline=TOKENS["ink"], width=1
                )

    class CheckBadge(tk.Canvas):
        """Crisp 18x18 rounded square checkbox matching LifeOS Today's Focus."""

        def __init__(self, master: Any, bg: str = "#FFFFFF") -> None:
            super().__init__(
                master, width=17, height=17, bg=bg, bd=0, highlightthickness=0
            )
            self._state: Optional[bool] = None
            self._render()

        def set_state(self, state: Optional[bool]) -> None:
            self._state = state
            self._render()

        def _render(self) -> None:
            self.delete("all")
            pts = _round_rect_coords(1, 1, 15.5, 15.5, 5)
            if self._state is True:
                self.create_polygon(
                    pts, smooth=True, fill=TOKENS["ink"], outline=TOKENS["ink"], width=1
                )
                self.create_line(
                    4.5, 8.8, 7.2, 11.4, 12.2, 5.8,
                    fill="#FFFFFF", width=1.8, capstyle="round", joinstyle="round"
                )
            elif self._state is False:
                self.create_polygon(
                    pts, smooth=True, fill="#FFFFFF", outline=TOKENS["ink"], width=1.4
                )
                self.create_line(5.5, 5.5, 11.5, 11.5, fill=TOKENS["ink"], width=1.4)
                self.create_line(11.5, 5.5, 5.5, 11.5, fill=TOKENS["ink"], width=1.4)
            else:
                self.create_polygon(
                    pts, smooth=True, fill="#FFFFFF", outline=TOKENS["border_strong"], width=1.2
                )

    class PlayPauseCircle(tk.Canvas):
        """Solid black circular play/pause button inspired by LifeOS Audio Briefing."""

        def __init__(
            self, master: Any, command: Callable[[], None], bg: str = "#FFFFFF"
        ) -> None:
            super().__init__(
                master,
                width=32,
                height=32,
                bg=bg,
                bd=0,
                highlightthickness=0,
                cursor="hand2",
                takefocus=1,
            )
            self._command = command
            self._playing = False
            self._hover = False
            self.bind("<Enter>", lambda _e: self._set_hover(True))
            self.bind("<Leave>", lambda _e: self._set_hover(False))
            self.bind("<ButtonRelease-1>", lambda _e: self._command())
            self.bind("<Return>", lambda _e: self._command())
            self._render()

        def set_playing(self, playing: bool) -> None:
            self._playing = playing
            self._render()

        def _set_hover(self, hover: bool) -> None:
            self._hover = hover
            self._render()

        def _render(self) -> None:
            self.delete("all")
            fill = TOKENS["ink_hover"] if self._hover else TOKENS["ink"]
            self.create_oval(1, 1, 31, 31, fill=fill, outline=fill)
            if self._playing:
                self.create_rectangle(11.5, 10.5, 14.5, 21.5, fill="#FFFFFF", outline="#FFFFFF")
                self.create_rectangle(17.5, 10.5, 20.5, 21.5, fill="#FFFFFF", outline="#FFFFFF")
            else:
                self.create_polygon(
                    12.5, 10.0, 12.5, 22.0, 22.5, 16.0, fill="#FFFFFF", outline="#FFFFFF"
                )

    class StatusTag(tk.Canvas):
        """Tiny pill badge (outlined mono tag or solid black '4 OF 4' badge)."""

        def __init__(
            self,
            master: Any,
            text: str,
            font: Tuple[Any, ...],
            *,
            solid: bool = False,
            bg: str = "#FFFFFF",
        ) -> None:
            self._text = text
            self._font = font
            self._solid = solid
            fobj = tkfont.Font(font=font)
            w = max(36, fobj.measure(text) + 16)
            super().__init__(
                master, width=w, height=22, bg=bg, bd=0, highlightthickness=0
            )
            self._render()

        def set_text(self, text: str) -> None:
            if text == self._text:
                return
            self._text = text
            fobj = tkfont.Font(font=self._font)
            self.configure(width=max(36, fobj.measure(text) + 16))
            self._render()

        def _render(self) -> None:
            self.delete("all")
            w = int(float(self.cget("width")))
            h = 22
            pts = _round_rect_coords(0.5, 0.5, w - 1.5, h - 1.5, TOKENS["radius_badge"])
            if self._solid:
                self.create_polygon(
                    pts, smooth=True, fill=TOKENS["ink"], outline=TOKENS["ink"], width=1
                )
                fg = "#FFFFFF"
            else:
                self.create_polygon(
                    pts,
                    smooth=True,
                    fill="#FFFFFF",
                    outline=TOKENS["border"],
                    width=1,
                )
                fg = TOKENS["muted"]
            self.create_text(w / 2.0, h / 2.0, text=self._text, fill=fg, font=self._font)

    class LineChartCanvas(tk.Canvas):
        """Editorial monochrome line chart with faint grid, dashed baseline & area fill."""

        def __init__(
            self,
            master: Any,
            font_axis: Tuple[Any, ...],
            font_empty: Tuple[Any, ...],
            *,
            empty_text: str = "Awaiting first sample",
            y_unit: str = "",
            fixed_y_max: Optional[float] = None,
            show_area: bool = True,
            show_baseline: bool = True,
            corner_note: Optional[str] = None,
            bg: str = "#FFFFFF",
        ) -> None:
            super().__init__(master, bg=bg, bd=0, highlightthickness=0)
            self._font_axis = font_axis
            self._font_empty = font_empty
            self._empty_text = empty_text
            self._y_unit = y_unit
            self._fixed_y_max = fixed_y_max
            self._show_area = show_area
            self._show_baseline = show_baseline
            self._corner_note = corner_note
            self._series: List[Tuple[str, float, bool]] = []
            self._baseline_val: Optional[float] = None
            self.bind("<Configure>", lambda _e: self._render())

        def set_data(
            self,
            series: Sequence[Tuple[str, float, bool]],
            *,
            baseline: Optional[float] = None,
        ) -> None:
            self._series = list(series)
            self._baseline_val = baseline
            self._render()

        def _render(self) -> None:
            self.delete("all")
            w = self.winfo_width()
            h = self.winfo_height()
            if w < 60 or h < 60:
                return

            pad_l = 42
            pad_r = 28
            pad_t = 14
            pad_b = 26
            plot_w = max(10, w - pad_l - pad_r)
            plot_h = max(10, h - pad_t - pad_b)

            # Determine y-scale
            if self._fixed_y_max is not None:
                y_max = self._fixed_y_max
            elif self._series:
                raw_max = max(v for _lbl, v, _ok in self._series)
                if self._baseline_val is not None:
                    raw_max = max(raw_max, self._baseline_val)
                y_max = max(MIN_CHART_RANGE_MS, raw_max * 1.25)
                # Round up to neat tick multiple
                step = 10.0 if y_max <= 100 else (25.0 if y_max <= 250 else 50.0)
                y_max = ((int(y_max) + int(step) - 1) // int(step)) * step
            else:
                y_max = 100.0

            # Faint horizontal gridlines & Y ticks
            y_steps = 4
            for i in range(y_steps + 1):
                frac = i / float(y_steps)
                y = pad_t + plot_h * (1.0 - frac)
                val = y_max * frac
                self.create_line(
                    pad_l, y, pad_l + plot_w, y, fill=TOKENS["grid"], width=1
                )
                tick = f"{val:.0f}{self._y_unit}" if self._y_unit != "h" else f"{val:.0f}h"
                self.create_text(
                    pad_l - 8,
                    y,
                    text=tick,
                    anchor="e",
                    fill=TOKENS["muted"],
                    font=self._font_axis,
                )

            if not self._series:
                # Subtle empty grid verticals + calm mono empty message
                for i in range(1, 5):
                    x = pad_l + plot_w * (i / 5.0)
                    self.create_line(
                        x, pad_t, x, pad_t + plot_h, fill=TOKENS["grid"], width=1
                    )
                self.create_text(
                    pad_l + plot_w / 2.0,
                    pad_t + plot_h / 2.0,
                    text=self._empty_text,
                    fill=TOKENS["muted"],
                    font=self._font_empty,
                )
                if self._corner_note:
                    self.create_text(
                        pad_l + plot_w - 4,
                        pad_t + plot_h - 6,
                        text=self._corner_note,
                        anchor="se",
                        fill=TOKENS["muted"],
                        font=self._font_axis,
                    )
                return

            n = len(self._series)
            pts: List[Tuple[float, float]] = []
            for idx, (_lbl, val, _ok) in enumerate(self._series):
                if n == 1:
                    x = pad_l + plot_w / 2.0
                else:
                    x = pad_l + plot_w * (idx / float(n - 1))
                clamped = max(0.0, min(y_max, val))
                y = pad_t + plot_h * (1.0 - clamped / y_max)
                pts.append((x, y))

            # Vertical faint gridlines aligned to sparse ticks
            v_indices = (
                [0]
                if n == 1
                else sorted(set(round(i * (n - 1) / min(5, n - 1)) for i in range(min(6, n))))
            )
            for pos, idx in enumerate(v_indices):
                x = pts[idx][0]
                self.create_line(
                    x, pad_t, x, pad_t + plot_h, fill=TOKENS["grid"], width=1
                )
                if len(v_indices) > 1 and pos == 0:
                    x_anchor = "w"
                elif len(v_indices) > 1 and pos == len(v_indices) - 1:
                    x_anchor = "e"
                else:
                    x_anchor = "center"
                self.create_text(
                    x,
                    pad_t + plot_h + 13,
                    text=self._series[idx][0],
                    anchor=x_anchor,
                    fill=TOKENS["muted"],
                    font=self._font_axis,
                )

            # Smooth clamped curve + optional light gray area under curve
            smooth = compute_smooth_curve(pts, pad_t, pad_t + plot_h, steps=8)
            if self._show_area and len(smooth) >= 2:
                area_pts: List[float] = [smooth[0][0], pad_t + plot_h]
                for sx, sy in smooth:
                    area_pts.extend([sx, sy])
                area_pts.extend([smooth[-1][0], pad_t + plot_h])
                self.create_polygon(area_pts, fill=TOKENS["area_fill"], outline="")

            # Optional dashed reference baseline (drawn ABOVE area fill, BELOW curve)
            if self._show_baseline and self._baseline_val is not None:
                bval = max(0.0, min(y_max, self._baseline_val))
                by = pad_t + plot_h * (1.0 - bval / y_max)
                self.create_line(
                    pad_l,
                    by,
                    pad_l + plot_w,
                    by,
                    fill=TOKENS["subtle"],
                    width=1,
                    dash=(4, 3),
                )

            if len(smooth) >= 2:
                flat: List[float] = []
                for sx, sy in smooth:
                    flat.extend([sx, sy])
                self.create_line(
                    flat,
                    fill=TOKENS["ink"],
                    width=2,
                    capstyle="round",
                    joinstyle="round",
                )

            # Data point markers (crisp black dots; hollow marker for failed probes)
            dot_indices = (
                list(range(n))
                if n <= 16
                else sorted(set(list(v_indices) + [n - 1]))
            )
            for idx in dot_indices:
                x, y = pts[idx]
                ok = self._series[idx][2]
                r = 3.2 if idx == n - 1 else 2.6
                if ok:
                    self.create_oval(
                        x - r - 1, y - r - 1, x + r + 1, y + r + 1,
                        fill="#FFFFFF", outline="#FFFFFF"
                    )
                    self.create_oval(
                        x - r, y - r, x + r, y + r,
                        fill=TOKENS["ink"], outline=TOKENS["ink"]
                    )
                else:
                    self.create_oval(
                        x - r - 0.5, y - r - 0.5, x + r + 0.5, y + r + 0.5,
                        fill="#FFFFFF", outline=TOKENS["ink"], width=1.6
                    )

            if self._corner_note:
                self.create_text(
                    pad_l + plot_w - 4,
                    pad_t + plot_h - 6,
                    text=self._corner_note,
                    anchor="se",
                    fill=TOKENS["muted"],
                    font=self._font_axis,
                )

    class BorderedEntry(tk.Frame):
        """Flat white single-line text entry with crisp 1px rounded-look border."""

        def __init__(
            self,
            master: Any,
            textvariable: tk.StringVar,
            font: Tuple[Any, ...],
            *,
            show: str = "",
        ) -> None:
            super().__init__(
                master,
                bg=TOKENS["border"],
                bd=0,
                highlightthickness=0,
                padx=1,
                pady=1,
            )
            inner = tk.Frame(self, bg="#FFFFFF", bd=0, padx=10, pady=7)
            inner.pack(fill=tk.BOTH, expand=True)
            self.entry = tk.Entry(
                inner,
                textvariable=textvariable,
                show=show,
                font=font,
                bg="#FFFFFF",
                fg=TOKENS["ink"],
                insertbackground=TOKENS["ink"],
                relief=tk.FLAT,
                bd=0,
                highlightthickness=0,
            )
            self.entry.pack(fill=tk.X, expand=True)
            self.entry.bind(
                "<FocusIn>", lambda _e: self.configure(bg=TOKENS["ink"])
            )
            self.entry.bind(
                "<FocusOut>", lambda _e: self.configure(bg=TOKENS["border"])
            )


# ---------------------------------------------------------------------------
# Main Desktop Application
# ---------------------------------------------------------------------------
class KKUAutoLoginApp:
    def __init__(self, start_minimized: bool = False) -> None:
        if not HAS_TK:
            _exit_missing_tk(_TK_IMPORT_ERROR)

        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.geometry(f"{TOKENS['win_w']}x{TOKENS['win_h']}")
        self.root.minsize(TOKENS["win_min_w"], TOKENS["win_min_h"])
        self.root.configure(bg=TOKENS["bg"])
        self._apply_window_icon()
        self._init_fonts()

        self.events: "queue.Queue[Tuple[str, Any]]" = queue.Queue()
        self.worker_thread: Optional[threading.Thread] = None
        self.engine: Optional[AutologinEngine] = None
        self.stop_event: Optional[threading.Event] = None
        self.tray_icon: Any = None
        self.current_status = "Stopped"
        self.active_page = "dashboard"
        self.log_entries: List[str] = []
        self.log_filter = "All"
        self.telemetry: Dict[str, Any] = empty_telemetry()
        self._manual_run_seq: int = 0
        self._manual_run_refs: Dict[int, int] = {}
        self._manual_run_purges: Dict[int, int] = {}
        self._manual_seen_probes: Dict[int, set] = {}

        self.cfg = load_config()
        self._init_vars()
        self._build_shell()
        self._load_form_values()
        self._show_page("dashboard")
        self._refresh_all_views()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(150, self._poll_events)
        self.root.after(1000, self._tick_clock)

        if HAS_TRAY:
            self._start_tray()

        if (
            self.cfg.get("auto_connect")
            and self.cfg.get("username")
            and self.cfg.get("password")
        ):
            self.root.after(300, self.start_engine)

        if start_minimized and HAS_TRAY:
            self.root.after(200, self.hide_to_tray)

    def _init_fonts(self) -> None:
        available = list(tkfont.families(self.root))
        self.font_sans = pick_font_family(available, SANS_CANDIDATES, "TkDefaultFont")
        self.font_mono = pick_font_family(available, MONO_CANDIDATES, "TkFixedFont")

        self.f_brand = (self.font_sans, 14, "bold")
        self.f_tag = (self.font_mono, 8)
        self.f_section = (self.font_mono, 8)
        self.f_nav_num = (self.font_mono, 9)
        self.f_nav_lbl = (self.font_sans, 10)
        self.f_headline = (self.font_sans, 19)
        self.f_subtitle = (self.font_mono, 8)
        self.f_card_title = (self.font_mono, 8)
        self.f_kpi_val = (self.font_mono, 18)
        self.f_kpi_unit = (self.font_mono, 8)
        self.f_kpi_foot = (self.font_mono, 8)
        self.f_body = (self.font_sans, 10)
        self.f_body_sm = (self.font_sans, 9)
        self.f_mono_sm = (self.font_mono, 8)
        self.f_mono_body = (self.font_mono, 9)
        self.f_btn = (self.font_sans, 9, "bold")
        self.f_btn_outline = (self.font_sans, 9)

    def _init_vars(self) -> None:
        self.username_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.gateway_var = tk.StringVar()
        self.portal_var = tk.StringVar()
        self.central_var = tk.StringVar()
        self.webhook_var = tk.StringVar()
        self.show_pw_var = tk.BooleanVar(value=False)
        self.auto_connect_var = tk.BooleanVar(value=True)
        self.win_autostart_var = tk.BooleanVar(value=is_windows_autostart_enabled())

    def _build_shell(self) -> None:
        container = tk.Frame(self.root, bg=TOKENS["bg"])
        container.pack(fill=tk.BOTH, expand=True)
        container.columnconfigure(1, weight=1)
        container.rowconfigure(0, weight=1)

        # Left sidebar
        sidebar = tk.Frame(
            container,
            bg=TOKENS["bg"],
            width=TOKENS["sidebar_w"],
        )
        sidebar.grid(row=0, column=0, sticky="ns")
        sidebar.pack_propagate(False)
        sidebar.grid_propagate(False)

        # 1px vertical divider
        tk.Frame(container, bg=TOKENS["border"], width=1).grid(
            row=0, column=0, sticky="nse"
        )

        brand_box = tk.Frame(sidebar, bg=TOKENS["bg"], padx=20, pady=20)
        brand_box.pack(fill=tk.X)
        tk.Label(
            brand_box,
            text=BRAND_NAME,
            bg=TOKENS["bg"],
            fg=TOKENS["ink"],
            font=self.f_brand,
            anchor="w",
        ).pack(fill=tk.X)
        self.sidebar_ver_lbl = tk.Label(
            brand_box,
            text=format_version_tag("Stopped"),
            bg=TOKENS["bg"],
            fg=TOKENS["muted"],
            font=self.f_tag,
            anchor="w",
        )
        self.sidebar_ver_lbl.pack(fill=tk.X, pady=(2, 0))

        nav_wrap = tk.Frame(sidebar, bg=TOKENS["bg"], padx=12)
        nav_wrap.pack(fill=tk.BOTH, expand=True)

        self.nav_pills: Dict[str, NavPill] = {}
        self._add_sidebar_section(nav_wrap, "OVERVIEW", top_pad=10)
        self._add_nav_item(nav_wrap, "dashboard", "01", "Dashboard")
        self._add_nav_item(nav_wrap, "logs", "02", "Activity Log")
        self._add_nav_item(nav_wrap, "analytics", "03", "Analytics")

        self._add_sidebar_section(nav_wrap, "SYSTEM", top_pad=22)
        self._add_nav_item(nav_wrap, "gateway", "04", "Gateway")
        self._add_nav_item(nav_wrap, "settings", "05", "Settings")

        # Subtle bottom sidebar footer
        sb_foot = tk.Frame(sidebar, bg=TOKENS["bg"], padx=20, pady=14)
        sb_foot.pack(side=tk.BOTTOM, fill=tk.X)
        self.sb_status_dot = tk.Canvas(
            sb_foot, width=8, height=8, bg=TOKENS["bg"], bd=0, highlightthickness=0
        )
        self.sb_status_dot.pack(side=tk.LEFT, padx=(0, 6))
        self.sb_status_text = tk.Label(
            sb_foot,
            text="STOPPED",
            bg=TOKENS["bg"],
            fg=TOKENS["subtle"],
            font=self.f_tag,
        )
        self.sb_status_text.pack(side=tk.LEFT)

        # Right main workspace
        self.workspace = tk.Frame(container, bg=TOKENS["bg"], padx=26, pady=18)
        self.workspace.grid(row=0, column=1, sticky="nsew")
        self.workspace.columnconfigure(0, weight=1)
        self.workspace.rowconfigure(0, weight=1)

        self.pages: Dict[str, tk.Frame] = {
            "dashboard": self._build_dashboard_page(self.workspace),
            "logs": self._build_logs_page(self.workspace),
            "analytics": self._build_analytics_page(self.workspace),
            "gateway": self._build_gateway_page(self.workspace),
            "settings": self._build_settings_page(self.workspace),
        }

    def _add_sidebar_section(self, parent: tk.Frame, title: str, top_pad: int) -> None:
        tk.Label(
            parent,
            text=title,
            bg=TOKENS["bg"],
            fg=TOKENS["subtle"],
            font=self.f_section,
            anchor="w",
            padx=10,
        ).pack(fill=tk.X, pady=(top_pad, 6))

    def _add_nav_item(
        self, parent: tk.Frame, key: str, idx: str, label: str
    ) -> None:
        pill = NavPill(
            parent,
            idx,
            label,
            lambda k=key: self._show_page(k),
            self.f_nav_num,
            self.f_nav_lbl,
            width=TOKENS["sidebar_w"] - 24,
        )
        pill.pack(fill=tk.X, pady=2)
        self.nav_pills[key] = pill

    def _show_page(self, key: str) -> None:
        self.active_page = key
        for name, frame in self.pages.items():
            if name == key:
                frame.grid(row=0, column=0, sticky="nsew")
            else:
                frame.grid_forget()
        for name, pill in self.nav_pills.items():
            pill.set_active(name == key)
        if key == "logs":
            self._render_log_view()
        elif key == "analytics":
            self._refresh_analytics_view()

    def _build_page_header(
        self,
        parent: tk.Frame,
        title: str,
        subtitle: str,
    ) -> Tuple[tk.Frame, tk.Label, tk.Label]:
        hdr = tk.Frame(parent, bg=TOKENS["bg"])
        hdr.pack(fill=tk.X, pady=(0, 14))
        left = tk.Frame(hdr, bg=TOKENS["bg"])
        left.pack(side=tk.LEFT, fill=tk.X, expand=True)
        title_lbl = tk.Label(
            left,
            text=title,
            bg=TOKENS["bg"],
            fg=TOKENS["ink"],
            font=self.f_headline,
            anchor="w",
        )
        title_lbl.pack(fill=tk.X)
        sub_lbl = tk.Label(
            left,
            text=subtitle,
            bg=TOKENS["bg"],
            fg=TOKENS["subtle"],
            font=self.f_subtitle,
            anchor="w",
        )
        sub_lbl.pack(fill=tk.X, pady=(3, 0))
        right = tk.Frame(hdr, bg=TOKENS["bg"])
        right.pack(side=tk.RIGHT, anchor="center")
        return right, title_lbl, sub_lbl

    # ------------------------------------------------------------------
    # Page 01: Dashboard
    # ------------------------------------------------------------------
    def _build_dashboard_page(self, parent: tk.Frame) -> tk.Frame:
        page = tk.Frame(parent, bg=TOKENS["bg"])
        right, self.dash_headline_lbl, self.dash_subtitle_lbl = self._build_page_header(
            page,
            format_headline("Stopped"),
            self._portal_subtitle(),
        )
        self.relogin_btn = PillButton(
            right,
            "Re-login",
            self.trigger_relogin,
            self.f_btn_outline,
            variant="outline",
            height=34,
            pad_x=16,
        )
        self.relogin_btn.pack(side=tk.LEFT, padx=(0, 8))

        self.start_btn = PillButton(
            right,
            "Start",
            self.toggle_engine,
            self.f_btn,
            variant="solid",
            height=34,
            pad_x=18,
        )
        self.start_btn.pack(side=tk.LEFT)

        # Row 1: 4-column KPI strip
        kpi_grid = tk.Frame(page, bg=TOKENS["bg"])
        kpi_grid.pack(fill=tk.X, pady=(0, 12))
        for col in range(4):
            kpi_grid.columnconfigure(col, weight=1, uniform="kpi")

        self.kpi_widgets: Dict[str, Dict[str, Any]] = {}
        specs = [
            ("session", "SESSION LEFT", "/ 24h"),
            ("latency", "LATENCY", "/ 500 ms"),
            ("refreshes", "REFRESHES", "SESSION"),
            ("recoveries", "RECOVERIES", "ERRORS"),
        ]
        for col, (k, title, unit) in enumerate(specs):
            card = RoundedCard(kpi_grid, pad_x=14, pad_y=10, height=144)
            card.grid(
                row=0,
                column=col,
                sticky="nsew",
                padx=(0 if col == 0 else 6, 0 if col == 3 else 6),
            )
            tk.Label(
                card.body,
                text=title,
                bg="#FFFFFF",
                fg=TOKENS["muted"],
                font=self.f_card_title,
                anchor="w",
            ).pack(fill=tk.X)
            val_lbl = tk.Label(
                card.body,
                text="—",
                bg="#FFFFFF",
                fg=TOKENS["ink"],
                font=self.f_kpi_val,
                anchor="w",
            )
            val_lbl.pack(fill=tk.X, pady=(4, 0))
            unit_lbl = tk.Label(
                card.body,
                text=unit,
                bg="#FFFFFF",
                fg=TOKENS["subtle"],
                font=self.f_kpi_unit,
                anchor="w",
            )
            unit_lbl.pack(fill=tk.X, pady=(1, 6))
            bar = ProgressBar(card.body, height=5, bg="#FFFFFF")
            bar.pack(fill=tk.X, pady=(0, 6))
            foot_lbl = tk.Label(
                card.body,
                text="—",
                bg="#FFFFFF",
                fg=TOKENS["muted"],
                font=self.f_kpi_foot,
                anchor="w",
            )
            foot_lbl.pack(fill=tk.X)
            self.kpi_widgets[k] = {
                "val": val_lbl,
                "unit": unit_lbl,
                "bar": bar,
                "foot": foot_lbl,
            }

        # Row 2: 2-column chart row (1.85fr : 1fr)
        charts_grid = tk.Frame(page, bg=TOKENS["bg"])
        charts_grid.pack(fill=tk.BOTH, expand=True, pady=(0, 12))
        charts_grid.columnconfigure(0, weight=185, uniform="chart")
        charts_grid.columnconfigure(1, weight=100, uniform="chart")
        charts_grid.rowconfigure(0, weight=1)

        lat_card = RoundedCard(charts_grid, pad_x=17, pad_y=14, height=160)
        lat_card.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        lat_hdr = tk.Frame(lat_card.body, bg="#FFFFFF")
        lat_hdr.pack(fill=tk.X, pady=(0, 2))
        tk.Label(
            lat_hdr,
            text="PROBE LATENCY",
            bg="#FFFFFF",
            fg=TOKENS["muted"],
            font=self.f_card_title,
        ).pack(side=tk.LEFT)
        StatusTag(lat_hdr, "LAST 24 CHECKS", self.f_tag, solid=False).pack(side=tk.RIGHT)
        tk.Label(
            lat_card.body,
            text="□ 204 Probe (ms)   -- Baseline",
            bg="#FFFFFF",
            fg=TOKENS["muted"],
            font=self.f_tag,
            anchor="e",
        ).pack(fill=tk.X, pady=(0, 4))
        self.dash_latency_chart = LineChartCanvas(
            lat_card.body,
            self.f_tag,
            self.f_mono_sm,
            empty_text="Awaiting first probe sample",
            y_unit="",
            show_area=True,
            show_baseline=True,
        )
        self.dash_latency_chart.pack(fill=tk.BOTH, expand=True)

        sess_card = RoundedCard(charts_grid, pad_x=17, pad_y=14, height=160)
        sess_card.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        sess_hdr = tk.Frame(sess_card.body, bg="#FFFFFF")
        sess_hdr.pack(fill=tk.X, pady=(0, 6))
        tk.Label(
            sess_hdr,
            text="SESSION WINDOW",
            bg="#FFFFFF",
            fg=TOKENS["muted"],
            font=self.f_card_title,
        ).pack(side=tk.LEFT)
        StatusTag(sess_hdr, "24H", self.f_tag, solid=False).pack(side=tk.RIGHT)
        self.dash_session_chart = LineChartCanvas(
            sess_card.body,
            self.f_tag,
            self.f_mono_sm,
            empty_text="Awaiting gateway /status",
            y_unit="",
            fixed_y_max=24.0,
            show_area=True,
            show_baseline=False,
            corner_note=f"RENEW <= {PROACTIVE_REFRESH_MARGIN_SEC // 60}m",
        )
        self.dash_session_chart.pack(fill=tk.BOTH, expand=True)

        # Row 3: Health Checks + System Control (1.12fr : 1fr)
        bottom_grid = tk.Frame(page, bg=TOKENS["bg"])
        bottom_grid.pack(fill=tk.X)
        bottom_grid.columnconfigure(0, weight=112, uniform="bot")
        bottom_grid.columnconfigure(1, weight=100, uniform="bot")

        hc_card = RoundedCard(bottom_grid, pad_x=17, pad_y=12, height=188)
        hc_card.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        hc_hdr = tk.Frame(hc_card.body, bg="#FFFFFF")
        hc_hdr.pack(fill=tk.X, pady=(0, 6))
        tk.Label(
            hc_hdr,
            text="HEALTH CHECKS",
            bg="#FFFFFF",
            fg=TOKENS["muted"],
            font=self.f_card_title,
        ).pack(side=tk.LEFT)
        self.hc_count_tag = StatusTag(hc_hdr, "0 OF 4", self.f_tag, solid=True)
        self.hc_count_tag.pack(side=tk.RIGHT)

        self.hc_rows: List[Tuple[CheckBadge, tk.Label, tk.Label]] = []
        for idx, (label, code) in enumerate(
            [
                ("Engine Running", "P01"),
                ("Dual 204 Probe", "P02"),
                ("Gateway /status", "P03"),
                ("Ghost Purge Ready", "P04"),
            ]
        ):
            if idx > 0:
                tk.Frame(hc_card.body, bg=TOKENS["grid"], height=1).pack(fill=tk.X)
            row = tk.Frame(hc_card.body, bg="#FFFFFF", pady=5)
            row.pack(fill=tk.X)
            badge = CheckBadge(row, bg="#FFFFFF")
            badge.pack(side=tk.LEFT, padx=(0, 10))
            lbl = tk.Label(
                row,
                text=label,
                bg="#FFFFFF",
                fg=TOKENS["ink"],
                font=self.f_body_sm,
                anchor="w",
            )
            lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)
            code_lbl = tk.Label(
                row,
                text=code,
                bg="#FFFFFF",
                fg=TOKENS["muted"],
                font=self.f_mono_sm,
            )
            code_lbl.pack(side=tk.RIGHT)
            self.hc_rows.append((badge, lbl, code_lbl))

        ctrl_card = RoundedCard(bottom_grid, pad_x=17, pad_y=12, height=188)
        ctrl_card.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        ctrl_hdr = tk.Frame(ctrl_card.body, bg="#FFFFFF")
        ctrl_hdr.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            ctrl_hdr,
            text="SYSTEM CONTROL",
            bg="#FFFFFF",
            fg=TOKENS["muted"],
            font=self.f_card_title,
        ).pack(side=tk.LEFT)
        self.ctrl_mode_tag = StatusTag(ctrl_hdr, "DAEMON", self.f_tag, solid=False)
        self.ctrl_mode_tag.pack(side=tk.RIGHT)

        inset = RoundedCard(
            ctrl_card.body,
            fill=TOKENS["surface_subtle"],
            border=TOKENS["border"],
            radius=TOKENS["radius_inner"],
            pad_x=12,
            pad_y=10,
            height=78,
        )
        inset.pack(fill=tk.X, pady=(0, 10))
        ev_row = tk.Frame(inset.body, bg=TOKENS["surface_subtle"])
        ev_row.pack(fill=tk.X, pady=(0, 8))
        self.ctrl_event_lbl = tk.Label(
            ev_row,
            text="Ready to monitor portal connection",
            bg=TOKENS["surface_subtle"],
            fg=TOKENS["ink"],
            font=self.f_body_sm,
            anchor="w",
        )
        self.ctrl_event_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.ctrl_timer_lbl = tk.Label(
            ev_row,
            text="—",
            bg=TOKENS["surface_subtle"],
            fg=TOKENS["subtle"],
            font=self.f_mono_sm,
            anchor="e",
        )
        self.ctrl_timer_lbl.pack(side=tk.RIGHT, padx=(8, 0))

        play_row = tk.Frame(inset.body, bg=TOKENS["surface_subtle"])
        play_row.pack(fill=tk.X)
        self.ctrl_play_btn = PlayPauseCircle(
            play_row, self.toggle_engine, bg=TOKENS["surface_subtle"]
        )
        self.ctrl_play_btn.pack(side=tk.LEFT, padx=(0, 12))
        self.ctrl_progress = ProgressBar(
            play_row, height=4, bg=TOKENS["surface_subtle"]
        )
        self.ctrl_progress.pack(side=tk.LEFT, fill=tk.X, expand=True)

        next_hdr = tk.Frame(ctrl_card.body, bg="#FFFFFF")
        next_hdr.pack(fill=tk.X)
        next_left = tk.Frame(next_hdr, bg="#FFFFFF")
        next_left.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(
            next_left,
            text="UP NEXT",
            bg="#FFFFFF",
            fg=TOKENS["ink_secondary"],
            font=self.f_card_title,
            anchor="w",
        ).pack(fill=tk.X)
        self.ctrl_upnext_lbl = tk.Label(
            next_left,
            text="Click Start to begin monitoring",
            bg="#FFFFFF",
            fg=TOKENS["subtle"],
            font=self.f_mono_sm,
            anchor="w",
        )
        self.ctrl_upnext_lbl.pack(fill=tk.X, pady=(2, 0))
        if HAS_TRAY:
            PillButton(
                next_hdr,
                "Minimize to Tray",
                self.hide_to_tray,
                self.f_mono_sm,
                variant="outline",
                height=26,
                pad_x=10,
            ).pack(side=tk.RIGHT, anchor="s")

        return page

    # ------------------------------------------------------------------
    # Page 02: Activity Log
    # ------------------------------------------------------------------
    def _build_logs_page(self, parent: tk.Frame) -> tk.Frame:
        page = tk.Frame(parent, bg=TOKENS["bg"])
        right, _t, _s = self._build_page_header(
            page,
            "Activity Log",
            "LIVE ENGINE STREAM // FILTERABLE DIAGNOSTICS",
        )

        self.filter_btns: Dict[str, PillButton] = {}
        for mode in ("All", "Refreshes", "Errors"):
            btn = PillButton(
                right,
                mode,
                lambda m=mode: self._set_log_filter(m),
                self.f_btn_outline,
                variant="solid" if mode == "All" else "outline",
                height=30,
                pad_x=12,
            )
            btn.pack(side=tk.LEFT, padx=(0, 6))
            self.filter_btns[mode] = btn

        PillButton(
            right,
            "Copy Log",
            self._copy_logs,
            self.f_btn_outline,
            variant="outline",
            height=30,
            pad_x=12,
        ).pack(side=tk.LEFT, padx=(8, 6))
        PillButton(
            right,
            "Clear Log",
            self._clear_logs,
            self.f_btn_outline,
            variant="outline",
            height=30,
            pad_x=12,
        ).pack(side=tk.LEFT)

        card = RoundedCard(
            page,
            fill=TOKENS["surface_subtle"],
            pad_x=14,
            pad_y=12,
        )
        card.pack(fill=tk.BOTH, expand=True)

        text_wrap = tk.Frame(card.body, bg=TOKENS["surface_subtle"])
        text_wrap.pack(fill=tk.BOTH, expand=True)
        self.log_text = tk.Text(
            text_wrap,
            state=tk.DISABLED,
            wrap=tk.WORD,
            bg=TOKENS["surface_subtle"],
            fg=TOKENS["ink"],
            font=self.f_mono_body,
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
            padx=4,
            pady=4,
        )
        sb = tk.Scrollbar(text_wrap, command=self.log_text.yview, width=10)
        self.log_text.configure(yscrollcommand=sb.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        self.log_count_lbl = tk.Label(
            page,
            text="0 entries",
            bg=TOKENS["bg"],
            fg=TOKENS["subtle"],
            font=self.f_mono_sm,
            anchor="w",
        )
        self.log_count_lbl.pack(fill=tk.X, pady=(8, 0))
        return page

    # ------------------------------------------------------------------
    # Page 03: Analytics
    # ------------------------------------------------------------------
    def _build_analytics_page(self, parent: tk.Frame) -> tk.Frame:
        page = tk.Frame(parent, bg=TOKENS["bg"])
        self._build_page_header(
            page,
            "Analytics",
            "PROBE TELEMETRY // REAL-TIME SESSION METRICS",
        )

        chart_card = RoundedCard(page, pad_x=16, pad_y=14, height=220)
        chart_card.pack(fill=tk.BOTH, expand=True, pady=(0, 14))
        ch_hdr = tk.Frame(chart_card.body, bg="#FFFFFF")
        ch_hdr.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            ch_hdr,
            text="LATENCY HISTORY",
            bg="#FFFFFF",
            fg=TOKENS["muted"],
            font=self.f_card_title,
        ).pack(side=tk.LEFT)
        StatusTag(ch_hdr, "LAST 48 CHECKS", self.f_tag, solid=False).pack(side=tk.RIGHT)
        self.analytics_chart = LineChartCanvas(
            chart_card.body,
            self.f_tag,
            self.f_mono_sm,
            empty_text="No probe samples recorded yet — start monitoring to collect live data",
            y_unit="",
            show_area=True,
            show_baseline=True,
        )
        self.analytics_chart.pack(fill=tk.BOTH, expand=True)

        tables = tk.Frame(page, bg=TOKENS["bg"])
        tables.pack(fill=tk.X)
        tables.columnconfigure(0, weight=1, uniform="ana")
        tables.columnconfigure(1, weight=1, uniform="ana")

        left_card = RoundedCard(tables, pad_x=16, pad_y=14, height=244)
        left_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        tk.Label(
            left_card.body,
            text="PROBE STATISTICS",
            bg="#FFFFFF",
            fg=TOKENS["muted"],
            font=self.f_card_title,
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 8))
        self.ana_probe_vals = self._build_kv_rows(
            left_card.body,
            [
                ("avg", "Average Latency"),
                ("min", "Minimum Latency"),
                ("max", "Maximum Latency"),
                ("rate", "Success Rate"),
                ("ep", "Active Endpoint"),
                ("samples", "Total Samples"),
            ],
        )

        right_card = RoundedCard(tables, pad_x=16, pad_y=14, height=244)
        right_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        tk.Label(
            right_card.body,
            text="SESSION & RECOVERY",
            bg="#FFFFFF",
            fg=TOKENS["muted"],
            font=self.f_card_title,
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 8))
        self.ana_session_vals = self._build_kv_rows(
            right_card.body,
            [
                ("left", "Session Remaining"),
                ("refreshes", "Refreshes"),
                ("last_dt", "Last Refresh Duration"),
                ("purges", "Ghost Purges"),
                ("fails", "Consecutive Failures"),
                ("total_fails", "Total Failures"),
            ],
        )
        return page

    # ------------------------------------------------------------------
    # Page 04: Gateway
    # ------------------------------------------------------------------
    def _build_gateway_page(self, parent: tk.Frame) -> tk.Frame:
        page = tk.Frame(parent, bg=TOKENS["bg"])
        right, _t, _s = self._build_page_header(
            page,
            "Dorm gateway",
            "MIKROTIK HOTSPOT & CENTRAL RADIUS",
        )
        PillButton(
            right,
            "Auto-Detect",
            self.trigger_autodetect,
            self.f_btn_outline,
            variant="outline",
            height=34,
            pad_x=16,
        ).pack(side=tk.LEFT, padx=(0, 8))
        PillButton(
            right,
            "Save Config",
            self.save_from_form,
            self.f_btn,
            variant="solid",
            height=34,
            pad_x=16,
        ).pack(side=tk.LEFT)

        # 04 Gateway: compact heights so header + 3 cards fit cleanly at minsize 620px
        form_card = RoundedCard(page, pad_x=18, pad_y=10, height=160)
        form_card.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            form_card.body,
            text="PORTAL CONFIGURATION",
            bg="#FFFFFF",
            fg=TOKENS["muted"],
            font=self.f_card_title,
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 6))

        grid = tk.Frame(form_card.body, bg="#FFFFFF")
        grid.pack(fill=tk.X)
        grid.columnconfigure(1, weight=1)
        for idx, (label, var) in enumerate(
            [
                ("Gateway IP", self.gateway_var),
                ("Portal Host", self.portal_var),
                ("Central URL", self.central_var),
            ]
        ):
            tk.Label(
                grid,
                text=label,
                bg="#FFFFFF",
                fg=TOKENS["ink_secondary"],
                font=self.f_body_sm,
                anchor="w",
                width=16,
            ).grid(row=idx, column=0, sticky="w", pady=3)
            BorderedEntry(grid, var, self.f_mono_body).grid(
                row=idx, column=1, sticky="ew", pady=3
            )

        status_card = RoundedCard(page, pad_x=18, pad_y=10, height=204)
        status_card.pack(fill=tk.X, pady=(0, 8))
        st_hdr = tk.Frame(status_card.body, bg="#FFFFFF")
        st_hdr.pack(fill=tk.X, pady=(0, 6))
        tk.Label(
            st_hdr,
            text="LIVE GATEWAY STATUS",
            bg="#FFFFFF",
            fg=TOKENS["muted"],
            font=self.f_card_title,
        ).pack(side=tk.LEFT)
        PillButton(
            st_hdr,
            "Test / Re-login Now",
            self.trigger_relogin,
            self.f_mono_sm,
            variant="outline",
            height=26,
            pad_x=12,
        ).pack(side=tk.RIGHT)
        PillButton(
            st_hdr,
            "Check /status",
            self.trigger_gateway_check,
            self.f_mono_sm,
            variant="outline",
            height=26,
            pad_x=12,
        ).pack(side=tk.RIGHT, padx=(0, 6))

        self.gw_status_vals = self._build_kv_rows(
            status_card.body,
            [
                ("reach", "/status Reachable"),
                ("left", "Session Remaining"),
                ("endpoint", "Last 204 Endpoint"),
                ("margin", "Proactive Refresh Margin"),
                ("interval", "Status Check Interval"),
                ("cooldown", "Cooldown Schedule"),
            ],
            row_pad_y=3,
        )
        self.gw_status_vals["margin"].configure(text=f"{PROACTIVE_REFRESH_MARGIN_SEC}s (5m)")
        self.gw_status_vals["interval"].configure(text=f"{STATUS_CHECK_INTERVAL_SEC}s")
        self.gw_status_vals["cooldown"].configure(
            text=" → ".join(f"{s}s" for s in COOLDOWN_SCHEDULE)
        )

        # 3-Step Handshake Sequence (borderless #F4F5F6 blocks matching #5/#6)
        flow_card = RoundedCard(page, pad_x=18, pad_y=10, height=126)
        flow_card.pack(fill=tk.X)
        fl_hdr = tk.Frame(flow_card.body, bg="#FFFFFF")
        fl_hdr.pack(fill=tk.X, pady=(0, 6))
        tk.Label(
            fl_hdr,
            text="3-STEP HANDSHAKE SEQUENCE",
            bg="#FFFFFF",
            fg=TOKENS["muted"],
            font=self.f_card_title,
        ).pack(side=tk.LEFT)
        StatusTag(fl_hdr, "DO_LOGIN()", self.f_tag, solid=False).pack(side=tk.RIGHT)

        step_row = tk.Frame(flow_card.body, bg="#FFFFFF")
        step_row.pack(fill=tk.X)
        for col in range(4):
            step_row.columnconfigure(col, weight=1, uniform="step")
        steps = [
            ("STEP 00", "Clear Local", "GET /logout on local\nMikroTik gateway"),
            ("STEP 01", "Gateway Init", "POST /login to collect\nhidden challenge fields"),
            ("STEP 02", "Central RADIUS", "POST login.kku.ac.th\nto obtain signed token"),
            ("STEP 03", "Callback Token", "POST /login callback\n(auto-purge /session\non retry)"),
        ]
        for col, (num, title, desc) in enumerate(steps):
            box = RoundedCard(
                step_row,
                fill=TOKENS["surface_flow"],
                border=TOKENS["surface_flow"],
                radius=TOKENS["radius_inner"],
                pad_x=10,
                pad_y=7,
                height=74,
            )
            box.grid(
                row=0,
                column=col,
                sticky="nsew",
                padx=(0 if col == 0 else 5, 0 if col == 3 else 5),
            )
            tk.Label(
                box.body,
                text=num,
                bg=TOKENS["surface_flow"],
                fg="#52525B",
                font=self.f_tag,
                anchor="w",
            ).pack(fill=tk.X)
            tk.Label(
                box.body,
                text=title,
                bg=TOKENS["surface_flow"],
                fg=TOKENS["ink"],
                font=(self.font_sans, 9, "bold"),
                anchor="w",
            ).pack(fill=tk.X, pady=(2, 3))
            tk.Label(
                box.body,
                text=desc,
                bg=TOKENS["surface_flow"],
                fg="#52525B",
                font=self.f_tag,
                justify=tk.LEFT,
                anchor="nw",
            ).pack(fill=tk.BOTH, expand=True)
        return page

    # ------------------------------------------------------------------
    # Page 05: Settings
    # ------------------------------------------------------------------
    def _build_settings_page(self, parent: tk.Frame) -> tk.Frame:
        page = tk.Frame(parent, bg=TOKENS["bg"])
        right, _t, _s = self._build_page_header(
            page,
            "Settings",
            "LOCAL CREDENTIALS // ALERTS & STARTUP",
        )
        if HAS_TRAY:
            PillButton(
                right,
                "Minimize to Tray",
                self.hide_to_tray,
                self.f_btn_outline,
                variant="outline",
                height=34,
                pad_x=14,
            ).pack(side=tk.LEFT, padx=(0, 8))
        PillButton(
            right,
            "Save Config",
            self.save_from_form,
            self.f_btn,
            variant="solid",
            height=34,
            pad_x=18,
        ).pack(side=tk.LEFT)

        form_card = RoundedCard(page, pad_x=18, pad_y=16, height=286)
        form_card.pack(fill=tk.X, pady=(0, 14))
        tk.Label(
            form_card.body,
            text="ACCOUNT & NOTIFICATIONS",
            bg="#FFFFFF",
            fg=TOKENS["muted"],
            font=self.f_card_title,
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 12))

        grid = tk.Frame(form_card.body, bg="#FFFFFF")
        grid.pack(fill=tk.X)
        grid.columnconfigure(1, weight=1)

        tk.Label(
            grid,
            text="KKU Username",
            bg="#FFFFFF",
            fg=TOKENS["ink_secondary"],
            font=self.f_body_sm,
            anchor="w",
            width=20,
        ).grid(row=0, column=0, sticky="w", pady=6)
        BorderedEntry(grid, self.username_var, self.f_mono_body).grid(
            row=0, column=1, columnspan=2, sticky="ew", pady=6
        )

        tk.Label(
            grid,
            text="KKU Password",
            bg="#FFFFFF",
            fg=TOKENS["ink_secondary"],
            font=self.f_body_sm,
            anchor="w",
        ).grid(row=1, column=0, sticky="w", pady=6)
        pw_box = BorderedEntry(grid, self.password_var, self.f_mono_body, show="•")
        pw_box.grid(row=1, column=1, sticky="ew", pady=6)
        self.pw_entry = pw_box.entry
        tk.Checkbutton(
            grid,
            text="Show",
            variable=self.show_pw_var,
            command=self._toggle_pw,
            bg="#FFFFFF",
            fg=TOKENS["ink_secondary"],
            activebackground="#FFFFFF",
            selectcolor="#FFFFFF",
            font=self.f_body_sm,
            highlightthickness=0,
            bd=0,
        ).grid(row=1, column=2, padx=(10, 0), sticky="w")

        tk.Label(
            grid,
            text="Webhook URL (Optional)",
            bg="#FFFFFF",
            fg=TOKENS["ink_secondary"],
            font=self.f_body_sm,
            anchor="w",
        ).grid(row=2, column=0, sticky="w", pady=6)
        BorderedEntry(grid, self.webhook_var, self.f_mono_body).grid(
            row=2, column=1, sticky="ew", pady=6
        )
        PillButton(
            grid,
            "Test Alert",
            self.trigger_test_webhook,
            self.f_btn_outline,
            variant="outline",
            height=34,
            pad_x=14,
        ).grid(row=2, column=2, padx=(10, 0), sticky="w")

        opts = tk.Frame(form_card.body, bg="#FFFFFF")
        opts.pack(fill=tk.X, pady=(14, 0))
        tk.Checkbutton(
            opts,
            text="Auto-start monitoring on app launch",
            variable=self.auto_connect_var,
            bg="#FFFFFF",
            fg=TOKENS["ink"],
            activebackground="#FFFFFF",
            selectcolor="#FFFFFF",
            font=self.f_body_sm,
            highlightthickness=0,
            bd=0,
        ).pack(side=tk.LEFT, padx=(0, 20))

        if sys.platform == "win32":
            tk.Checkbutton(
                opts,
                text="Start with Windows",
                variable=self.win_autostart_var,
                command=self._on_toggle_win_autostart,
                bg="#FFFFFF",
                fg=TOKENS["ink"],
                activebackground="#FFFFFF",
                selectcolor="#FFFFFF",
                font=self.f_body_sm,
                highlightthickness=0,
                bd=0,
            ).pack(side=tk.LEFT)

        cfg_card = RoundedCard(
            page,
            fill=TOKENS["surface_subtle"],
            pad_x=18,
            pad_y=14,
            height=104,
        )
        cfg_card.pack(fill=tk.X)
        tk.Label(
            cfg_card.body,
            text="LOCAL CONFIGURATION FILE",
            bg=TOKENS["surface_subtle"],
            fg=TOKENS["muted"],
            font=self.f_card_title,
            anchor="w",
        ).pack(fill=tk.X)
        self.cfg_path_lbl = tk.Label(
            cfg_card.body,
            text=str(get_config_path()),
            bg=TOKENS["surface_subtle"],
            fg=TOKENS["ink"],
            font=self.f_mono_body,
            anchor="w",
        )
        self.cfg_path_lbl.pack(fill=tk.X, pady=(6, 2))
        perm_note = (
            "Stored locally in %APPDATA% (no cloud sync)."
            if sys.platform == "win32"
            else "Stored locally with chmod 0600 permissions (no cloud sync)."
        )
        tk.Label(
            cfg_card.body,
            text=perm_note,
            bg=TOKENS["surface_subtle"],
            fg=TOKENS["subtle"],
            font=self.f_mono_sm,
            anchor="w",
        ).pack(fill=tk.X)
        return page

    def _build_kv_rows(
        self, parent: tk.Frame, rows: Sequence[Tuple[str, str]], row_pad_y: int = 5
    ) -> Dict[str, tk.Label]:
        out: Dict[str, tk.Label] = {}
        for idx, (key, label) in enumerate(rows):
            if idx > 0:
                tk.Frame(parent, bg=TOKENS["grid"], height=1).pack(fill=tk.X)
            r = tk.Frame(parent, bg="#FFFFFF", pady=row_pad_y)
            r.pack(fill=tk.X)
            tk.Label(
                r,
                text=label,
                bg="#FFFFFF",
                fg=TOKENS["ink_secondary"],
                font=self.f_body_sm,
                anchor="w",
            ).pack(side=tk.LEFT)
            val = tk.Label(
                r,
                text="—",
                bg="#FFFFFF",
                fg=TOKENS["ink"],
                font=self.f_mono_body,
                anchor="e",
            )
            val.pack(side=tk.RIGHT)
            out[key] = val
        return out

    # ------------------------------------------------------------------
    # State & Config Helpers
    # ------------------------------------------------------------------
    def _portal_subtitle(self) -> str:
        host = (self.cfg.get("portal_host") or "nac11.kku.ac.th").upper()
        gw = self.cfg.get("gateway_ip") or "10.9.11.2"
        return f"{host} // {gw} · AUTO-LOGIN"

    def _load_form_values(self) -> None:
        self.username_var.set(self.cfg.get("username", ""))
        self.password_var.set(self.cfg.get("password", ""))
        self.gateway_var.set(self.cfg.get("gateway_ip", "10.9.11.2"))
        self.portal_var.set(self.cfg.get("portal_host", "nac11.kku.ac.th"))
        self.central_var.set(self.cfg.get("central_url", "https://login.kku.ac.th"))
        self.webhook_var.set(self.cfg.get("webhook_url", ""))
        self.auto_connect_var.set(bool(self.cfg.get("auto_connect", True)))

    def _toggle_pw(self) -> None:
        self.pw_entry.configure(show="" if self.show_pw_var.get() else "•")

    def _on_toggle_win_autostart(self) -> None:
        try:
            set_windows_autostart(self.win_autostart_var.get())
        except Exception as exc:
            messagebox.showerror("Windows Autostart Error", str(exc))
            self.win_autostart_var.set(is_windows_autostart_enabled())

    def _read_form_config(self) -> Dict[str, Any]:
        return {
            "username": self.username_var.get().strip(),
            "password": self.password_var.get().strip(),
            "gateway_ip": self.gateway_var.get().strip() or "10.9.11.2",
            "portal_host": self.portal_var.get().strip() or "nac11.kku.ac.th",
            "central_url": self.central_var.get().strip() or "https://login.kku.ac.th",
            "webhook_url": self.webhook_var.get().strip(),
            "auto_connect": bool(self.auto_connect_var.get()),
        }

    def _apply_window_icon(self) -> None:
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        ico_path = base / "assets" / "icon.ico"
        png_path = base / "assets" / "icon.png"
        try:
            if sys.platform == "win32" and ico_path.is_file():
                self.root.iconbitmap(default=str(ico_path))
            elif png_path.is_file():
                icon_img = tk.PhotoImage(file=str(png_path))
                self.root.iconphoto(True, icon_img)
                self._icon_ref = icon_img
        except Exception:
            pass

    def _engine_alive(self) -> bool:
        return bool(self.worker_thread and self.worker_thread.is_alive())

    # ------------------------------------------------------------------
    # UI Refresh & Telemetry Rendering (Main thread ONLY)
    # ------------------------------------------------------------------
    def _refresh_all_views(self) -> None:
        self._refresh_chrome()
        self._refresh_dashboard_view()
        if self.active_page == "analytics":
            self._refresh_analytics_view()
        self._refresh_gateway_view()

    def _refresh_chrome(self) -> None:
        state = self.current_status
        self.sidebar_ver_lbl.configure(text=format_version_tag(state))
        self.sb_status_text.configure(text=state.upper())
        self.sb_status_dot.delete("all")
        dot = status_dot_color(state)
        self.sb_status_dot.create_oval(1, 1, 7, 7, fill=dot, outline=dot)

        alive = self._engine_alive()
        self.start_btn.configure_text("Stop" if alive else "Start")
        self.ctrl_play_btn.set_playing(alive)
        self.dash_subtitle_lbl.configure(text=self._portal_subtitle())

    def _refresh_dashboard_view(self) -> None:
        t = self.telemetry
        state = self.current_status
        self.dash_headline_lbl.configure(text=format_headline(state))

        # KPI 1: SESSION LEFT
        left_sec = t.get("session_left_sec")
        k1 = self.kpi_widgets["session"]
        k1["val"].configure(text=format_session_left(left_sec))
        if left_sec is not None:
            k1["bar"].set_ratio(left_sec / float(SESSION_MAX_SEC))
            k1["foot"].configure(
                text=(
                    "Refreshing soon"
                    if left_sec <= PROACTIVE_REFRESH_MARGIN_SEC
                    else f"Auto-renews <= {PROACTIVE_REFRESH_MARGIN_SEC // 60}m"
                )
            )
        else:
            k1["bar"].set_ratio(0.0)
            k1["foot"].configure(text="Awaiting /status")

        # KPI 2: LATENCY
        ms = t.get("last_probe_ms")
        ep = t.get("last_endpoint")
        k2 = self.kpi_widgets["latency"]
        k2["val"].configure(text=format_latency(ms))
        if ms is not None:
            k2["bar"].set_ratio(min(1.0, ms / LATENCY_REF_MAX_MS))
            k2["foot"].configure(text=f"{ep} 204" if ep else "Dual 204 probe")
        else:
            k2["bar"].set_ratio(0.0)
            k2["foot"].configure(text="No probe yet")

        # KPI 3: REFRESHES
        refreshes = int(t.get("refresh_count") or 0)
        last_dt = t.get("last_refresh_dt")
        k3 = self.kpi_widgets["refreshes"]
        k3["val"].configure(text=str(refreshes))
        k3["bar"].set_ratio(min(1.0, refreshes / 10.0) if refreshes > 0 else 0.0)
        k3["foot"].configure(
            text=f"Last: {last_dt:.2f}s" if last_dt is not None else "None yet"
        )

        # KPI 4: RECOVERIES / ERRORS
        purges = int(t.get("purge_count") or 0)
        total_fails = int(t.get("total_fail_count") or 0)
        k4 = self.kpi_widgets["recoveries"]
        if purges > 0:
            k4["val"].configure(text=str(purges))
            k4["unit"].configure(text="PURGES")
            k4["bar"].set_ratio(min(1.0, (purges + total_fails) / 5.0))
            k4["foot"].configure(text=f"{total_fails} failed attempt(s)")
        elif total_fails > 0:
            k4["val"].configure(text=str(total_fails))
            k4["unit"].configure(text="ERRORS")
            k4["bar"].set_ratio(min(1.0, total_fails / 5.0))
            k4["foot"].configure(text="0 purges recorded")
        else:
            k4["val"].configure(text="0")
            k4["unit"].configure(text="ERRORS")
            k4["bar"].set_ratio(0.0)
            k4["foot"].configure(
                text="All checks normal" if state == "Online" else "No failures"
            )

        # Chart 1: PROBE LATENCY (last 24)
        probes = (t.get("probe_history") or [])[-24:]
        probe_series = [
            (datetime.fromtimestamp(ts).strftime("%H:%M:%S"), float(val), bool(ok))
            for ts, val, ok in probes
        ]
        stats = compute_probe_stats(probes)
        self.dash_latency_chart.set_data(probe_series, baseline=stats["avg_ms"])

        # Chart 2: SESSION WINDOW (last 24)
        sessions = (t.get("session_history") or [])[-24:]
        sess_series = [
            (datetime.fromtimestamp(ts).strftime("%H:%M"), max(0.0, left / 3600.0), True)
            for ts, left in sessions
        ]
        self.dash_session_chart.set_data(sess_series, baseline=None)

        # Health Checks (P01..P04)
        checks = compute_health_checks(t, self.cfg, self._engine_alive())
        passed = sum(1 for _lbl, _code, ok in checks if ok is True)
        self.hc_count_tag.set_text(f"{passed} OF 4")
        for (badge, _lbl, _code_lbl), (_name, _code, ok) in zip(self.hc_rows, checks):
            badge.set_state(ok)

        # System Control card
        self.ctrl_mode_tag.set_text("DAEMON")
        ev_msg = t.get("last_event_msg") or "Ready to monitor portal connection"
        self.ctrl_event_lbl.configure(text=truncate_text(ev_msg, 46))
        self._refresh_timers()

    def _refresh_timers(self) -> None:
        t = self.telemetry
        state = self.current_status
        alive = self._engine_alive()
        now = time.time()

        if alive and state != "Stopped":
            self.ctrl_timer_lbl.configure(text=format_uptime(t.get("uptime_start"), now))
        else:
            self.ctrl_timer_lbl.configure(text="—")

        cooldown_until = t.get("cooldown_until_ts")
        next_check = t.get("next_status_check_ts")
        if alive and cooldown_until and cooldown_until > now:
            rem = int(cooldown_until - now)
            self.ctrl_upnext_lbl.configure(text=f"Cooldown retry in {rem}s")
            self.ctrl_progress.set_ratio(max(0.05, min(1.0, 1.0 - rem / 300.0)))
        elif alive and next_check and state == "Online":
            rem = max(0, int(next_check - now))
            self.ctrl_upnext_lbl.configure(
                text=f"Next /status poll -- in {rem}s ({STATUS_CHECK_INTERVAL_SEC}s interval)"
            )
            ratio = 1.0 - (rem / float(STATUS_CHECK_INTERVAL_SEC))
            self.ctrl_progress.set_ratio(max(0.0, min(1.0, ratio)))
        elif alive and state != "Stopped":
            self.ctrl_upnext_lbl.configure(text=f"State: {state}")
            self.ctrl_progress.set_ratio(0.25)
        else:
            self.ctrl_upnext_lbl.configure(text="Click Start to begin monitoring")
            self.ctrl_progress.set_ratio(0.0)

    def _refresh_analytics_view(self) -> None:
        t = self.telemetry
        probes = t.get("probe_history") or []
        probe_series = [
            (datetime.fromtimestamp(ts).strftime("%H:%M:%S"), float(val), bool(ok))
            for ts, val, ok in probes
        ]
        stats = compute_probe_stats(probes)
        self.analytics_chart.set_data(probe_series, baseline=stats["avg_ms"])

        self.ana_probe_vals["avg"].configure(text=format_latency(stats["avg_ms"]))
        self.ana_probe_vals["min"].configure(text=format_latency(stats["min_ms"]))
        self.ana_probe_vals["max"].configure(text=format_latency(stats["max_ms"]))
        self.ana_probe_vals["rate"].configure(
            text=f"{stats['success_rate']:.1f}%" if stats["success_rate"] is not None else "—"
        )
        self.ana_probe_vals["ep"].configure(text=format_endpoint_label(t.get("last_endpoint")))
        self.ana_probe_vals["samples"].configure(text=str(len(probes)))

        self.ana_session_vals["left"].configure(
            text=format_session_left(t.get("session_left_sec"))
        )
        self.ana_session_vals["refreshes"].configure(
            text=str(int(t.get("refresh_count") or 0))
        )
        last_dt = t.get("last_refresh_dt")
        self.ana_session_vals["last_dt"].configure(
            text=f"{last_dt:.2f}s" if last_dt is not None else "—"
        )
        self.ana_session_vals["purges"].configure(
            text=str(int(t.get("purge_count") or 0))
        )
        self.ana_session_vals["fails"].configure(
            text=str(int(t.get("fail_count") or 0))
        )
        self.ana_session_vals["total_fails"].configure(
            text=str(int(t.get("total_fail_count") or 0))
        )

    def _refresh_gateway_view(self) -> None:
        t = self.telemetry
        gw_ok = t.get("gateway_ok")
        if gw_ok is True:
            reach = "OK"
        elif gw_ok is False:
            reach = "Unreachable"
        else:
            reach = "—"
        self.gw_status_vals["reach"].configure(text=reach)
        self.gw_status_vals["left"].configure(
            text=format_session_left(t.get("session_left_sec"))
        )
        self.gw_status_vals["endpoint"].configure(text=format_endpoint_label(t.get("last_endpoint")))

    # ------------------------------------------------------------------
    # Activity Log Actions
    # ------------------------------------------------------------------
    def _append_log(self, msg: str) -> None:
        self.log_entries.append(msg)
        if len(self.log_entries) > 2000:
            self.log_entries = self.log_entries[-2000:]
        if self.active_page == "logs":
            self._render_log_view()

    def _set_log_filter(self, mode: str) -> None:
        self.log_filter = mode
        for name, btn in self.filter_btns.items():
            btn.set_variant("solid" if name == mode else "outline")
        self._render_log_view(force_bottom=True)

    def _render_log_view(self, force_bottom: bool = False) -> None:
        shown = filter_log_entries(self.log_entries, self.log_filter)
        y_top, y_bot = self.log_text.yview()
        at_bottom = force_bottom or (y_bot >= 0.99) or (y_top == 0.0 and y_bot == 0.0)
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        if shown:
            self.log_text.insert(tk.END, "\n".join(shown) + "\n")
            if at_bottom:
                self.log_text.see(tk.END)
            else:
                self.log_text.yview_moveto(y_top)
        self.log_text.configure(state=tk.DISABLED)
        total = len(self.log_entries)
        if self.log_filter == "All":
            self.log_count_lbl.configure(text=f"{total} entries")
        else:
            self.log_count_lbl.configure(
                text=f"{len(shown)} shown / {total} total ({self.log_filter})"
            )

    def _clear_logs(self) -> None:
        self.log_entries.clear()
        self._render_log_view()

    def _copy_logs(self) -> None:
        shown = filter_log_entries(self.log_entries, self.log_filter)
        content = "\n".join(shown)
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(content)
            self._append_log("📋 Copied visible activity log to clipboard.")
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Engine & Background Actions (Queue-isolated for thread safety)
    # ------------------------------------------------------------------
    def _update_status_ui(self, state: str) -> None:
        self.current_status = state
        if HAS_TRAY and self.tray_icon is not None:
            color = status_dot_color(state)
            try:
                self.tray_icon.icon = make_tray_image(color)
                self.tray_icon.title = f"{APP_NAME} ({state})"
            except Exception:
                pass

    def _merge_manual_telemetry(
        self, run_id: int, snap: Dict[str, Any]
    ) -> None:
        """Merge one-shot manual re-login metrics without overwriting daemon state."""
        if snap.get("last_probe_ms") is not None:
            self.telemetry["last_probe_ms"] = snap["last_probe_ms"]
        if snap.get("last_endpoint"):
            self.telemetry["last_endpoint"] = snap["last_endpoint"]
        if snap.get("purge_ok") is not None:
            self.telemetry["purge_ok"] = snap["purge_ok"]
        if snap.get("last_refresh_dt") is not None:
            self.telemetry["last_refresh_dt"] = snap["last_refresh_dt"]
        if not self._engine_alive():
            ref = int(snap.get("refresh_count") or 0)
            prev_ref = self._manual_run_refs.get(run_id, 0)
            if ref > prev_ref:
                self.telemetry["refresh_count"] = int(
                    self.telemetry.get("refresh_count") or 0
                ) + (ref - prev_ref)
                self._manual_run_refs[run_id] = ref
            purges = int(snap.get("purge_count") or 0)
            prev_purge = self._manual_run_purges.get(run_id, 0)
            if purges > prev_purge:
                self.telemetry["purge_count"] = int(
                    self.telemetry.get("purge_count") or 0
                ) + (purges - prev_purge)
                self._manual_run_purges[run_id] = purges
        if snap.get("last_event_msg"):
            self.telemetry["last_event_msg"] = snap["last_event_msg"]
            self.telemetry["last_event_ts"] = snap.get("last_event_ts")
        seen = self._manual_seen_probes.setdefault(run_id, set())
        for item in snap.get("probe_history") or []:
            key = (item[0], item[1], item[2])
            if key not in seen:
                seen.add(key)
                hist = list(self.telemetry.get("probe_history") or [])
                hist.append(item)
                self.telemetry["probe_history"] = hist[-48:]

    def _poll_events(self) -> None:
        dirty = False
        while True:
            try:
                kind, payload = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                self._append_log(payload)
                self.telemetry["last_event_msg"] = payload
                self.telemetry["last_event_ts"] = time.time()
                dirty = True
            elif kind == "status":
                self._update_status_ui(payload)
                dirty = True
            elif kind == "manual_status":
                # Keep daemon status authoritative when stopped; never leave stuck on Reconnecting...
                if self._engine_alive():
                    self._update_status_ui(payload)
                else:
                    self._update_status_ui("Stopped")
                dirty = True
            elif kind == "detected":
                gw, host = payload.split("|", 1)
                self.gateway_var.set(gw)
                self.portal_var.set(host)
                dirty = True
            elif kind == "telemetry":
                self.telemetry = dict(payload)
                dirty = True
            elif kind == "manual_telemetry":
                run_id, snap = payload
                self._merge_manual_telemetry(run_id, snap)
                dirty = True
            elif kind == "manual_done":
                run_id = payload
                self._manual_run_refs.pop(run_id, None)
                self._manual_run_purges.pop(run_id, None)
                self._manual_seen_probes.pop(run_id, None)
                if not self._engine_alive():
                    self._update_status_ui("Stopped")
                dirty = True
            elif kind == "ui_action":
                if payload == "show":
                    self.show_window()
                elif payload == "toggle":
                    self.toggle_engine()
                elif payload == "quit":
                    self.quit_app()
                    return
            elif kind == "gateway_check":
                left_sec = payload
                self.telemetry["session_left_sec"] = left_sec
                self.telemetry["gateway_ok"] = left_sec is not None
                if left_sec is not None:
                    hist = list(self.telemetry.get("session_history") or [])
                    hist.append((time.time(), left_sec))
                    self.telemetry["session_history"] = hist[-48:]
                dirty = True
        if dirty:
            self._refresh_all_views()
        self.root.after(150, self._poll_events)

    def _tick_clock(self) -> None:
        self._refresh_timers()
        self.root.after(1000, self._tick_clock)

    def trigger_autodetect(self) -> None:
        self._append_log("🔍 Auto-detecting KKU dorm gateway & portal host...")

        def _detect() -> None:
            res = detect_dorm_gateway()
            if res:
                gw, host = res
                self.events.put(("detected", f"{gw}|{host}"))
                self.events.put(("log", f"✅ Detected Gateway={gw}, Portal Host={host}"))
            else:
                self.events.put(
                    (
                        "log",
                        "⚠️ Could not auto-detect KKU dorm portal. Check your dorm connection or keep defaults.",
                    )
                )

        threading.Thread(target=_detect, daemon=True).start()

    def trigger_gateway_check(self) -> None:
        cfg = self._read_form_config()
        self._append_log(f"🔎 Checking https://{cfg['gateway_ip']}/status ...")

        def _check() -> None:
            eng = AutologinEngine(
                username=cfg["username"],
                password=cfg["password"],
                gateway_ip=cfg["gateway_ip"],
                portal_host=cfg["portal_host"],
                central_url=cfg["central_url"],
                log_fn=lambda msg: self.events.put(("log", msg)),
                status_fn=lambda _s: None,
            )
            left_sec = eng.get_session_left_seconds()
            self.events.put(("gateway_check", left_sec))
            if left_sec is not None:
                self.events.put(
                    ("log", f"✅ Gateway /status reachable — session left: {format_session_left(left_sec)}")
                )
            else:
                self.events.put(("log", "⚠️ Gateway /status did not return session time."))

        threading.Thread(target=_check, daemon=True).start()

    def trigger_test_webhook(self) -> None:
        url = self.webhook_var.get().strip()
        if not url:
            messagebox.showinfo(
                "Webhook URL", "Please enter a Discord/Slack webhook URL first."
            )
            return

        def _send() -> None:
            ok = send_webhook(url, "🔔 [KKU Auto-Login] Test notification successful!")
            self.events.put(
                (
                    "log",
                    "✅ Webhook test sent!" if ok else "❌ Webhook test failed. Check URL.",
                )
            )

        threading.Thread(target=_send, daemon=True).start()

    def save_from_form(self, silent: bool = False) -> bool:
        cfg = self._read_form_config()
        if not cfg["username"] or not cfg["password"]:
            if not silent:
                messagebox.showwarning(
                    "Missing Credentials",
                    "Please enter both KKU Username and Password.",
                )
            return False
        save_config(cfg)
        self.cfg = cfg
        if not silent:
            self._append_log("💾 Settings saved.")
        self._refresh_all_views()
        return True

    def start_engine(self) -> None:
        if self._engine_alive():
            return
        if not self.save_from_form(silent=False):
            return

        self.stop_event = threading.Event()
        self.engine = AutologinEngine(
            username=self.cfg["username"],
            password=self.cfg["password"],
            gateway_ip=self.cfg["gateway_ip"],
            portal_host=self.cfg["portal_host"],
            central_url=self.cfg["central_url"],
            webhook_url=self.cfg.get("webhook_url", ""),
            log_fn=lambda msg: self.events.put(("log", msg)),
            status_fn=lambda state: self.events.put(("status", state)),
            stop_event=self.stop_event,
            telemetry_fn=lambda snap: self.events.put(("telemetry", snap)),
        )
        self.worker_thread = threading.Thread(
            target=self.engine.run_forever, daemon=True
        )
        self.worker_thread.start()
        self._refresh_all_views()

    def stop_engine(self) -> None:
        if self.stop_event:
            self.stop_event.set()
        self.telemetry["next_status_check_ts"] = None
        self.telemetry["cooldown_until_ts"] = None
        self._update_status_ui("Stopped")
        self._append_log("⏹️ Monitoring stopped.")
        self._refresh_all_views()

    def toggle_engine(self) -> None:
        if self._engine_alive():
            self.stop_engine()
        else:
            self.start_engine()

    def trigger_relogin(self) -> None:
        if not self.save_from_form(silent=False):
            return
        cfg = self.cfg
        self._manual_run_seq += 1
        run_id = self._manual_run_seq

        def _run_once() -> None:
            try:
                eng = AutologinEngine(
                    username=cfg["username"],
                    password=cfg["password"],
                    gateway_ip=cfg["gateway_ip"],
                    portal_host=cfg["portal_host"],
                    central_url=cfg["central_url"],
                    log_fn=lambda msg: self.events.put(("log", msg)),
                    status_fn=lambda state: self.events.put(("manual_status", state)),
                    telemetry_fn=lambda snap, rid=run_id: self.events.put(
                        ("manual_telemetry", (rid, snap))
                    ),
                )
                self.events.put(("log", "🔄 Manual test/re-login triggered..."))
                ok = eng.attempt_recover_once()
                if not ok:
                    self.events.put(("log", "⚠️ Manual re-login did not reach internet."))
            finally:
                self.events.put(("manual_done", run_id))

        threading.Thread(target=_run_once, daemon=True).start()

    # ------------------------------------------------------------------
    # System Tray & Lifecycle
    # ------------------------------------------------------------------
    def _start_tray(self) -> None:
        menu = pystray.Menu(
            pystray.MenuItem(
                "Open Window",
                lambda _icon, _item: self.events.put(("ui_action", "show")),
                default=True,
            ),
            pystray.MenuItem(
                "Start / Stop",
                lambda _icon, _item: self.events.put(("ui_action", "toggle")),
            ),
            pystray.MenuItem(
                "Quit",
                lambda _icon, _item: self.events.put(("ui_action", "quit")),
            ),
        )
        self.tray_icon = pystray.Icon(
            "kku-autologin",
            make_tray_image(TOKENS["dot_stopped"]),
            APP_NAME,
            menu,
        )
        threading.Thread(target=self.tray_icon.run, daemon=True).start()

    def hide_to_tray(self) -> None:
        self.root.withdraw()

    def show_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _on_close(self) -> None:
        if HAS_TRAY and self.tray_icon is not None:
            self.hide_to_tray()
        else:
            self.quit_app()

    def quit_app(self) -> None:
        if self.stop_event:
            self.stop_event.set()
        if HAS_TRAY and self.tray_icon is not None:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    if not HAS_TK:
        _exit_missing_tk(_TK_IMPORT_ERROR)
    start_minimized = "--minimized" in sys.argv[1:]
    app = KKUAutoLoginApp(start_minimized=start_minimized)
    app.run()


if __name__ == "__main__":
    main()
