import os
import sys
import threading
from pathlib import Path

try:
    import pystray
    from PIL import Image, ImageDraw
    TRAY_AVAILABLE = True
except ImportError:
    pystray = None
    TRAY_AVAILABLE = False

try:
    import winreg
    WINREG_AVAILABLE = True
except ImportError:
    winreg = None
    WINREG_AVAILABLE = False

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_REG_NAME = "AutoDevLocal"


def startup_command(script_path: Path) -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --minimized'
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    launcher = pythonw if pythonw.exists() else exe
    return f'"{launcher}" "{script_path.resolve()}" --minimized'


def is_startup_enabled() -> bool:
    if not (os.name == "nt" and WINREG_AVAILABLE):
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, APP_REG_NAME)
            return bool(val)
    except FileNotFoundError:
        return False


def set_startup(enabled: bool, script_path: Path) -> tuple[bool, str]:
    if not (os.name == "nt" and WINREG_AVAILABLE):
        return False, "Windows Registry startup toggle is only supported on Windows."
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, APP_REG_NAME, 0, winreg.REG_SZ, startup_command(script_path))
            else:
                try:
                    winreg.DeleteValue(key, APP_REG_NAME)
                except FileNotFoundError:
                    pass
        return True, "Updated Windows Startup setting."
    except OSError as exc:
        return False, str(exc)


def _make_icon_image(color: str) -> "Image.Image":
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((4, 4, 60, 60), fill="#1f2937")
    draw.ellipse((14, 14, 50, 50), fill=color)
    draw.ellipse((22, 22, 34, 34), fill="#ffffff66")
    return img


class TrayController:
    def __init__(self, on_show, on_check_now, on_quit):
        self.on_show = on_show
        self.on_check_now = on_check_now
        self.on_quit = on_quit
        self._icon = None
        self._state = "offline"

    def start(self) -> None:
        if not TRAY_AVAILABLE or self._icon is not None:
            return
        menu = pystray.Menu(
            pystray.MenuItem("Open AutoDev Local", lambda icon, item: self.on_show(), default=True),
            pystray.MenuItem("Check & Retry Pending Now", lambda icon, item: self.on_check_now()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", lambda icon, item: self.on_quit()),
        )
        self._icon = pystray.Icon(
            APP_REG_NAME,
            _make_icon_image("#cc7a00"),
            "AutoDev Local — Starting...",
            menu=menu,
        )
        threading.Thread(target=self._icon.run, daemon=True).start()

    def update_status(self, online: bool, pending: int, running: int) -> None:
        if not self._icon:
            return
        if running > 0:
            state, color, label = "running", "#2f81f7", f"Running ({running}) • Pending ({pending})"
        elif online and pending == 0:
            state, color, label = "online", "#198754", "Online • Idle"
        elif online:
            state, color, label = "online_pending", "#0dcaf0", f"Online • Draining {pending} pending"
        else:
            state, color, label = "offline", "#cc7a00", f"Offline • {pending} pending"

        if state != self._state:
            self._state = state
            self._icon.icon = _make_icon_image(color)
        self._icon.title = f"AutoDev Local — {label}"

    def notify(self, title: str, message: str) -> None:
        if self._icon and getattr(self._icon, "HAS_NOTIFICATION", False):
            try:
                self._icon.notify(message, title)
            except Exception:
                pass

    def stop(self) -> None:
        if self._icon:
            try:
                self._icon.stop()
            finally:
                self._icon = None
