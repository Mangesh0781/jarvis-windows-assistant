"""Windows Startup shortcut and single-instance helpers for Jarvis."""

import ctypes
import os
import subprocess
import sys
from pathlib import Path

from .config import BASE_DIR
from .logger import get_logger

log = get_logger("jarvis.startup")

STARTUP_SHORTCUT = (
    Path(os.environ.get("APPDATA", ""))
    / r"Microsoft\Windows\Start Menu\Programs\Startup\Jarvis.lnk"
)


def _pythonw_path() -> str:
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    return str(candidate if candidate.exists() else exe)


def is_autostart_enabled() -> bool:
    return STARTUP_SHORTCUT.exists()


def enable_autostart() -> bool:
    try:
        STARTUP_SHORTCUT.parent.mkdir(parents=True, exist_ok=True)
        target = _pythonw_path().replace("'", "''")
        script = str((BASE_DIR / "jarvis.py").resolve()).replace("'", "''")
        workdir = str(BASE_DIR.resolve()).replace("'", "''")
        lnk = str(STARTUP_SHORTCUT.resolve()).replace("'", "''")

        ps = (
            "$ws = New-Object -ComObject WScript.Shell; "
            f"$sc = $ws.CreateShortcut('{lnk}'); "
            f"$sc.TargetPath = '{target}'; "
            f"$sc.Arguments = '\"{script}\"'; "
            f"$sc.WorkingDirectory = '{workdir}'; "
            "$sc.WindowStyle = 7; "
            "$sc.Description = 'Jarvis Voice Assistant'; "
            "$sc.Save()"
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
            check=False,
            timeout=10,
        )
        ok = res.returncode == 0 and STARTUP_SHORTCUT.exists()
        log.info("Autostart enabled: %s (%s)", ok, STARTUP_SHORTCUT)
        return ok
    except Exception as exc:
        log.error("Failed to enable autostart: %s", exc)
        return False


def disable_autostart() -> bool:
    try:
        if STARTUP_SHORTCUT.exists():
            STARTUP_SHORTCUT.unlink()
        log.info("Autostart disabled")
        return True
    except Exception as exc:
        log.error("Failed to disable autostart: %s", exc)
        return False


def acquire_single_instance(name: str = "Global\\JarvisV2AssistantMutex"):
    """Return mutex handle if this is the only running instance, else None."""
    if os.name != "nt":
        return True
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, name)
    ERROR_ALREADY_EXISTS = 183
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        if handle:
            kernel32.CloseHandle(handle)
        return None
    return handle
