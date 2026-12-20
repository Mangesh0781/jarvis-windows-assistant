import ctypes
import difflib
import os
import subprocess
import time
import urllib.parse
from pathlib import Path

import psutil
import pyautogui
import pywintypes
import win32con
import win32gui
import win32process

from .config import expand_folders
from .logger import get_logger

log = get_logger("jarvis.pc")

SKIP_DIRS = {
    ".git",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    "$recycle.bin",
    "appdata",
    "system volume information",
}


def _score(query: str, candidate: str) -> float:
    q = query.lower().strip()
    c = candidate.lower().strip()
    if not q or not c:
        return 0.0
    if q == c:
        return 1.0
    if q in c:
        # Prefer tighter substring matches
        return 0.85 + 0.14 * (len(q) / max(len(c), 1))
    return difflib.SequenceMatcher(None, q, c).ratio()


def _iter_visible_windows():
    results = []

    def enum_cb(hwnd, _):
        if win32gui.IsWindowVisible(hwnd):
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            if title:
                results.append((hwnd, title))
        return True

    win32gui.EnumWindows(enum_cb, None)
    return results


def _process_name_for_hwnd(hwnd) -> str:
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        return psutil.Process(pid).name().lower()
    except Exception:
        return ""


class PCController:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.app_aliases = {
            k.lower().strip(): v for k, v in cfg.get("app_aliases", {}).items()
        }
        self.search_folders = expand_folders(cfg.get("search_folders", []))
        self._shortcuts_cache = {}
        self._shortcuts_loaded_at = 0.0

    def refresh_shortcuts(self):
        roots = [
            Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
            Path(os.environ.get("PROGRAMDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
            Path(os.environ.get("USERPROFILE", "")) / "Desktop",
            Path(os.environ.get("PUBLIC", "")) / "Desktop",
        ]
        found = {}
        for root in roots:
            if not root.exists():
                continue
            for lnk in root.rglob("*.lnk"):
                name = lnk.stem.lower().strip()
                if name and name not in found:
                    found[name] = str(lnk)
        self._shortcuts_cache = found
        self._shortcuts_loaded_at = time.monotonic()
        log.info("Indexed %d app shortcuts", len(found))

    def _ensure_shortcuts(self):
        if not self._shortcuts_cache or (time.monotonic() - self._shortcuts_loaded_at) > 300:
            self.refresh_shortcuts()

    def open_app(self, query: str) -> tuple[bool, str]:
        self._ensure_shortcuts()
        q = query.lower().strip()
        target = self.app_aliases.get(q, query).strip()

        # Built-in URI / exe command
        if target.endswith(":") or target.lower().endswith(".exe"):
            try:
                os.startfile(target)
                return True, q
            except Exception as exc:
                log.warning("open_app direct failed (%s): %s", target, exc)

        # Match installed Start Menu / Desktop shortcuts
        best_name = None
        best_path = None
        best_score = 0.0
        search_term = target.lower()
        for name, path in self._shortcuts_cache.items():
            s = _score(search_term, name)
            if s > best_score:
                best_score = s
                best_name = name
                best_path = path

        if best_path and best_score >= 0.62:
            try:
                os.startfile(best_path)
                return True, best_name or q
            except Exception as exc:
                log.warning("open_app shortcut failed (%s): %s", best_path, exc)

        # Fallback: ask Windows shell to resolve
        try:
            subprocess.Popen([q], shell=False)
            return True, q
        except Exception:
            return False, q

    def close_app_or_window(self, query: str) -> tuple[bool, str]:
        """Soft-close matching visible window via WM_CLOSE (preserves Save prompts)."""
        q = query.lower().strip()
        if not q:
            return False, ""

        alias_val = self.app_aliases.get(q, q).lower()
        alias_stem = alias_val.replace(".exe", "")

        candidates = []
        q_tokens = [t for t in q.split() if len(t) > 1]
        for hwnd, title in _iter_visible_windows():
            t_low = title.lower()
            if "jarvis" == t_low:
                continue
            proc = _process_name_for_hwnd(hwnd)
            proc_stem = proc.replace(".exe", "")
            s_title = max(_score(q, t_low), _score(alias_stem, t_low))
            s_proc = max(_score(q, proc_stem), _score(alias_stem, proc_stem))
            best = max(s_title, s_proc)
            # Token overlap helps when title has extra project/tab names
            if q_tokens and all(t in t_low or t in proc_stem for t in q_tokens):
                best = max(best, 0.88)
            # Special common alias check for VS Code (process is Code.exe)
            if q in ("vs", "vs code", "vscode", "visual studio code") and (
                proc_stem == "code" or "visual studio code" in t_low
            ):
                best = 0.99
            # Avoid closing normal Chrome when user specifically said "youtube"
            if "youtube" in q and t_low.endswith("- google chrome"):
                continue
            if best >= 0.68:
                candidates.append((best, hwnd, title))

        if not candidates:
            return False, q

        candidates.sort(key=lambda item: item[0], reverse=True)
        _, hwnd, title = candidates[0]
        try:
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            log.info("Sent WM_CLOSE to window: %s", title)
            return True, title
        except pywintypes.error as exc:
            log.warning("WM_CLOSE failed for %s: %s", title, exc)
            return False, title

    def find_files(self, query: str, max_depth: int = 4, limit: int = 5):
        """Lightweight on-demand search inside configured folders only."""
        q = query.lower().strip()
        if not q:
            return []
        tokens = [t for t in q.split() if len(t) > 1]
        matches = []

        for root in self.search_folders:
            root_parts = len(root.parts)
            for dirpath, dirnames, filenames in os.walk(root):
                depth = len(Path(dirpath).parts) - root_parts
                if depth >= max_depth:
                    dirnames[:] = []
                else:
                    dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS]

                for name in filenames + dirnames:
                    stem = Path(name).stem.lower()
                    full_low = name.lower()
                    s = max(_score(q, full_low), _score(q, stem))
                    if tokens and all(t in full_low for t in tokens):
                        s = max(s, 0.90)
                    if s >= 0.68:
                        full_path = os.path.join(dirpath, name)
                        matches.append((s, full_path, name))

        matches.sort(key=lambda x: (x[0], -len(x[2])), reverse=True)
        return matches[:limit]

    def open_file_or_folder(self, query: str):
        matches = self.find_files(query)
        if not matches:
            return "not_found", None, []
        top_score, top_path, top_name = matches[0]
        try:
            os.startfile(top_path)
            return "opened", top_name, matches
        except Exception as exc:
            log.warning("open_file failed (%s): %s", top_path, exc)
            return "error", top_name, matches

    def search_file_explorer(self, query: str) -> bool:
        """Open Windows File Explorer search directly using search-ms URI."""
        q = urllib.parse.quote(query.strip())
        uri = f"search-ms:displayname=Search%20Results&crumb=System.Generic.String%3A{q}"
        try:
            os.startfile(uri)
            return True
        except Exception as exc:
            log.warning("File Explorer search failed: %s", exc)
            return False

    def volume_up(self, presses: int = 5):
        pyautogui.press("volumeup", presses=presses)

    def volume_down(self, presses: int = 5):
        pyautogui.press("volumedown", presses=presses)

    def volume_mute(self):
        pyautogui.press("volumemute")

    def take_screenshot(self) -> str:
        folder = Path(os.path.expandvars(r"%USERPROFILE%\Pictures\Jarvis Screenshots"))
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"screenshot_{time.strftime('%Y%m%d_%H%M%S')}.png"
        img = pyautogui.screenshot()
        img.save(str(path))
        return str(path)

    def lock_screen(self):
        ctypes.windll.user32.LockWorkStation()

    def minimize_active_window(self):
        hwnd = win32gui.GetForegroundWindow()
        if hwnd:
            win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)

    def maximize_active_window(self):
        hwnd = win32gui.GetForegroundWindow()
        if hwnd:
            win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)

    def show_desktop(self):
        pyautogui.hotkey("win", "d")

    def switch_window(self):
        pyautogui.hotkey("alt", "tab")

    def close_active_window(self) -> tuple[bool, str]:
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return False, ""
        title = (win32gui.GetWindowText(hwnd) or "").strip()
        if title.lower() == "jarvis":
            return False, title
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        return True, title

    def battery_status(self) -> str:
        bat = psutil.sensors_battery()
        if not bat:
            return "Battery info available nahi hai sir."
        status = "charge ho rahi hai" if bat.power_plugged else "charging par nahi hai"
        return f"Battery {int(bat.percent)} percent hai aur {status} sir."

    def schedule_shutdown(self, restart: bool = False, delay: int = 10):
        flag = "/r" if restart else "/s"
        subprocess.run(["shutdown", flag, "/t", str(int(delay))], check=False)

    def cancel_shutdown(self):
        subprocess.run(["shutdown", "/a"], check=False)
