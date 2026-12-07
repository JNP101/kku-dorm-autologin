#!/usr/bin/env python3
"""
KKU Dorm Auto-Login Desktop App (GUI + System Tray)
Works on Windows, macOS, and Linux using Python's built-in tkinter,
with optional pystray + Pillow for system tray support.
"""

import json
import os
import queue
import sys
import threading
from pathlib import Path
from typing import Any, Dict, Optional

try:
    import tkinter as tk
    from tkinter import messagebox, scrolledtext, ttk
except ImportError as exc:
    print(
        f"❌ Cannot start GUI because tkinter is missing ({exc}).\n"
        "   On Arch/CachyOS: sudo pacman -S tk\n"
        "   On Ubuntu/Debian: sudo apt install python3-tk",
        file=sys.stderr,
    )
    sys.exit(1)

from kku_autologin import AutologinEngine, detect_dorm_gateway, load_dotenv, send_webhook

try:
    import pystray
    from PIL import Image, ImageDraw

    HAS_TRAY = True
except ImportError:
    HAS_TRAY = False


APP_NAME = "KKU Dorm Auto-Login"
REG_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
REG_VALUE_NAME = "KKUDormAutoLogin"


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

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_RUN_KEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, REG_VALUE_NAME)
            return True
    except OSError:
        return False


def set_windows_autostart(enabled: bool) -> None:
    if sys.platform != "win32":
        return
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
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


def make_tray_image(color: str) -> "Image.Image":
    img = Image.new("RGBA", (64, 64), (15, 23, 42, 255))
    draw = ImageDraw.Draw(img)
    draw.ellipse((8, 8, 56, 56), fill=color)
    draw.ellipse((22, 22, 42, 42), fill=(255, 255, 255, 230))
    return img


class KKUAutoLoginApp:
    def __init__(self, start_minimized: bool = False) -> None:
        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.geometry("640x600")
        self.root.minsize(560, 520)
        self._apply_window_icon()

        self.events: "queue.Queue[tuple[str, str]]" = queue.Queue()
        self.worker_thread: Optional[threading.Thread] = None
        self.engine: Optional[AutologinEngine] = None
        self.stop_event: Optional[threading.Event] = None
        self.tray_icon: Any = None
        self.current_status = "Stopped"

        self.cfg = load_config()
        self._build_ui()
        self._load_form_values()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(150, self._poll_events)

        if HAS_TRAY:
            self._start_tray()

        if self.cfg.get("auto_connect") and self.cfg.get("username") and self.cfg.get("password"):
            self.root.after(300, self.start_engine)

        if start_minimized and HAS_TRAY:
            self.root.after(200, self.hide_to_tray)

    def _build_ui(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        main = ttk.Frame(self.root, padding=14)
        main.pack(fill=tk.BOTH, expand=True)

        # Header & status
        header = ttk.Frame(main)
        header.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(header, text=APP_NAME, font=("Segoe UI", 14, "bold")).pack(side=tk.LEFT)

        self.status_var = tk.StringVar(value="● Stopped")
        self.status_label = ttk.Label(
            header, textvariable=self.status_var, font=("Segoe UI", 10, "bold")
        )
        self.status_label.pack(side=tk.RIGHT)

        # Config form
        form = ttk.LabelFrame(main, text="Account & Dorm Gateway Settings", padding=10)
        form.pack(fill=tk.X, pady=(0, 10))
        form.columnconfigure(1, weight=1)

        self.username_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.gateway_var = tk.StringVar()
        self.portal_var = tk.StringVar()
        self.central_var = tk.StringVar()
        self.webhook_var = tk.StringVar()
        self.show_pw_var = tk.BooleanVar(value=False)
        self.auto_connect_var = tk.BooleanVar(value=True)
        self.win_autostart_var = tk.BooleanVar(value=is_windows_autostart_enabled())

        rows = [
            ("KKU Username:", self.username_var, False, None),
            ("KKU Password:", self.password_var, True, "pw"),
            ("Gateway IP:", self.gateway_var, False, "detect"),
            ("Portal Host:", self.portal_var, False, None),
            ("Central URL:", self.central_var, False, None),
            ("Webhook URL (Optional):", self.webhook_var, False, "webhook"),
        ]

        for idx, (label, var, is_pw, action) in enumerate(rows):
            ttk.Label(form, text=label).grid(row=idx, column=0, sticky=tk.W, pady=3, padx=(0, 8))
            entry = ttk.Entry(form, textvariable=var, show="•" if is_pw else "")
            entry.grid(row=idx, column=1, sticky=tk.EW, pady=3)
            if action == "pw":
                self.pw_entry = entry
                ttk.Checkbutton(
                    form,
                    text="Show",
                    variable=self.show_pw_var,
                    command=self._toggle_pw,
                ).grid(row=idx, column=2, padx=(6, 0), sticky=tk.W)
            elif action == "detect":
                ttk.Button(
                    form, text="Auto-Detect", command=self.trigger_autodetect
                ).grid(row=idx, column=2, padx=(6, 0), sticky=tk.EW)
            elif action == "webhook":
                ttk.Button(
                    form, text="Test Alert", command=self.trigger_test_webhook
                ).grid(row=idx, column=2, padx=(6, 0), sticky=tk.EW)

        opts = ttk.Frame(form)
        opts.grid(row=len(rows), column=0, columnspan=3, sticky=tk.W, pady=(6, 0))
        ttk.Checkbutton(
            opts,
            text="Auto-start monitoring on app launch",
            variable=self.auto_connect_var,
        ).pack(side=tk.LEFT, padx=(0, 14))

        if sys.platform == "win32":
            ttk.Checkbutton(
                opts,
                text="Start with Windows",
                variable=self.win_autostart_var,
                command=self._on_toggle_win_autostart,
            ).pack(side=tk.LEFT)

        # Action buttons
        btns = ttk.Frame(main)
        btns.pack(fill=tk.X, pady=(0, 10))

        self.start_btn = ttk.Button(btns, text="Start Monitoring", command=self.toggle_engine)
        self.start_btn.pack(side=tk.LEFT, padx=(0, 6))

        self.relogin_btn = ttk.Button(
            btns, text="Test / Re-Login Now", command=self.trigger_relogin
        )
        self.relogin_btn.pack(side=tk.LEFT, padx=(0, 6))

        ttk.Button(btns, text="Save Config", command=self.save_from_form).pack(
            side=tk.LEFT, padx=(0, 6)
        )

        if HAS_TRAY:
            ttk.Button(btns, text="Minimize to Tray", command=self.hide_to_tray).pack(
                side=tk.RIGHT
            )

        # Live logs
        log_frame = ttk.LabelFrame(main, text="Live Activity Log", padding=6)
        log_frame.pack(fill=tk.BOTH, expand=True)

        self.log_text = scrolledtext.ScrolledText(
            log_frame, height=12, state=tk.DISABLED, wrap=tk.WORD, font=("Consolas", 9)
        )
        self.log_text.pack(fill=tk.BOTH, expand=True)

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

    def trigger_autodetect(self) -> None:
        self._append_log("🔍 Auto-detecting KKU dorm gateway & portal host...")

        def _detect() -> None:
            res = detect_dorm_gateway()
            if res:
                gw, host = res
                self.events.put(("detected", f"{gw}|{host}"))
                self.events.put(("log", f"✅ Detected Gateway={gw}, Portal Host={host}"))
            else:
                self.events.put(("log", "⚠️ Could not auto-detect KKU dorm portal. Check your dorm connection or keep defaults."))

        threading.Thread(target=_detect, daemon=True).start()

    def trigger_test_webhook(self) -> None:
        url = self.webhook_var.get().strip()
        if not url:
            messagebox.showinfo("Webhook URL", "Please enter a Discord/Slack webhook URL first.")
            return

        def _send() -> None:
            ok = send_webhook(url, "🔔 [KKU Auto-Login] Test notification successful!")
            self.events.put(
                ("log", "✅ Webhook test sent!" if ok else "❌ Webhook test failed. Check URL.")
            )

        threading.Thread(target=_send, daemon=True).start()

    def save_from_form(self, silent: bool = False) -> bool:
        cfg = self._read_form_config()
        if not cfg["username"] or not cfg["password"]:
            if not silent:
                messagebox.showwarning(
                    "Missing Credentials", "Please enter both KKU Username and Password."
                )
            return False
        save_config(cfg)
        self.cfg = cfg
        if not silent:
            self._append_log("💾 Settings saved.")
        return True

    def _append_log(self, msg: str) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, msg + "\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _update_status_ui(self, state: str) -> None:
        self.current_status = state
        self.status_var.set(f"● {state}")
        if HAS_TRAY and self.tray_icon is not None:
            color = "#22c55e" if state == "Online" else "#f59e0b"
            if state == "Stopped":
                color = "#64748b"
            try:
                self.tray_icon.icon = make_tray_image(color)
                self.tray_icon.title = f"{APP_NAME} ({state})"
            except Exception:
                pass

    def _poll_events(self) -> None:
        while True:
            try:
                kind, payload = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                self._append_log(payload)
            elif kind == "status":
                self._update_status_ui(payload)
            elif kind == "detected":
                gw, host = payload.split("|", 1)
                self.gateway_var.set(gw)
                self.portal_var.set(host)
        self.root.after(150, self._poll_events)

    def start_engine(self) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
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
        )
        self.worker_thread = threading.Thread(
            target=self.engine.run_forever, daemon=True
        )
        self.worker_thread.start()
        self.start_btn.configure(text="Stop Monitoring")

    def stop_engine(self) -> None:
        if self.stop_event:
            self.stop_event.set()
        self.start_btn.configure(text="Start Monitoring")
        self._update_status_ui("Stopped")
        self._append_log("⏹️ Monitoring stopped.")

    def toggle_engine(self) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
            self.stop_engine()
        else:
            self.start_engine()

    def trigger_relogin(self) -> None:
        if not self.save_from_form(silent=False):
            return
        cfg = self.cfg

        def _run_once() -> None:
            eng = AutologinEngine(
                username=cfg["username"],
                password=cfg["password"],
                gateway_ip=cfg["gateway_ip"],
                portal_host=cfg["portal_host"],
                central_url=cfg["central_url"],
                log_fn=lambda msg: self.events.put(("log", msg)),
                status_fn=lambda state: self.events.put(("status", state)),
            )
            self.events.put(("log", "🔄 Manual test/re-login triggered..."))
            ok = eng.attempt_recover_once()
            if not ok:
                self.events.put(("log", "⚠️ Manual re-login did not reach internet."))

        threading.Thread(target=_run_once, daemon=True).start()

    def _start_tray(self) -> None:
        menu = pystray.Menu(
            pystray.MenuItem("Open Window", lambda _icon, _item: self.root.after(0, self.show_window), default=True),
            pystray.MenuItem("Start / Stop", lambda _icon, _item: self.root.after(0, self.toggle_engine)),
            pystray.MenuItem("Quit", lambda _icon, _item: self.root.after(0, self.quit_app)),
        )
        self.tray_icon = pystray.Icon(
            "kku-autologin",
            make_tray_image("#64748b"),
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
    start_minimized = "--minimized" in sys.argv[1:]
    app = KKUAutoLoginApp(start_minimized=start_minimized)
    app.run()


if __name__ == "__main__":
    main()
