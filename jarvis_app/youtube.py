import ctypes
import json
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request
import webbrowser

import pyautogui
import pyperclip
import win32con
import win32gui

from .logger import get_logger

log = get_logger("jarvis.youtube")


def find_chrome_exe():
    for var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        path = os.path.join(os.environ.get(var, ""), "Google", "Chrome", "Application", "chrome.exe")
        if os.path.exists(path):
            return path
    return None


def _get_window_title(hwnd) -> str:
    try:
        return win32gui.GetWindowText(hwnd) or ""
    except Exception:
        return ""


def _bring_front(hwnd) -> bool:
    try:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        # Reliable Windows focus helper without leaving Alt menu open
        fg_tid = ctypes.windll.user32.GetWindowThreadProcessId(win32gui.GetForegroundWindow(), None)
        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(ctypes.windll.user32.AttachThreadInput(fg_tid, cur_tid, True))
        try:
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
        finally:
            if attached:
                ctypes.windll.user32.AttachThreadInput(fg_tid, cur_tid, False)
        time.sleep(0.3)
        return win32gui.GetForegroundWindow() == hwnd
    except Exception as exc:
        log.debug("bring_front error: %s", exc)
        return False


def _iter_visible_windows():
    results = []

    def enum_cb(hwnd, _):
        if win32gui.IsWindowVisible(hwnd):
            title = _get_window_title(hwnd).strip()
            if title:
                results.append((hwnd, title))
        return True

    win32gui.EnumWindows(enum_cb, None)
    return results


def _is_youtube_pwa_title(title: str) -> bool:
    low = title.lower()
    if low.endswith("- google chrome") or low.endswith("- microsoft edge"):
        return False
    return low == "youtube" or low.endswith("- youtube") or "youtube music" in low


def _extract_first_video_from_html(html: str):
    """Parse ytInitialData JSON from YouTube search HTML for the first real video."""
    m = re.search(r"var\s+ytInitialData\s*=\s*(\{.*?\});\s*</script>", html, re.DOTALL)
    if m:
        try:
            data = json.loads(m.group(1))
            sections = (
                data.get("contents", {})
                .get("twoColumnSearchResultsRenderer", {})
                .get("primaryContents", {})
                .get("sectionListRenderer", {})
                .get("contents", [])
            )
            for section in sections:
                items = section.get("itemSectionRenderer", {}).get("contents", [])
                for item in items:
                    vr = item.get("videoRenderer")
                    if not vr:
                        continue
                    vid = vr.get("videoId")
                    if not vid:
                        continue
                    # Skip upcoming livestreams if possible
                    badges = vr.get("badges", [])
                    is_upcoming = any(
                        "UPCOMING" in str(b.get("metadataBadgeRenderer", {}).get("style", "")).upper()
                        for b in badges
                    )
                    if is_upcoming:
                        continue
                    title_runs = vr.get("title", {}).get("runs", [])
                    title = title_runs[0].get("text", "") if title_runs else ""
                    return vid, title
        except Exception as exc:
            log.debug("ytInitialData parse error: %s", exc)

    # Lightweight regex fallback
    match = re.search(r'"videoRenderer":\{"videoId":"([\w-]{11})"', html)
    if match:
        return match.group(1), ""
    return None, ""


class YouTubeController:
    def __init__(self, cfg: dict):
        yt = cfg.get("youtube", {})
        self.default_target = str(yt.get("default_target", "app")).lower()
        self.chrome_profile = yt.get("chrome_profile", "Default")
        self.app_id = yt.get("app_id", "agimnkijcaahngcdmfeangaknmldooml")
        self.chrome_proxy_path = yt.get(
            "chrome_proxy_path",
            r"C:\Program Files\Google\Chrome\Application\chrome_proxy.exe",
        )
        self.last_target = self.default_target

    def find_pwa_window(self):
        for hwnd, title in _iter_visible_windows():
            if _is_youtube_pwa_title(title):
                return hwnd
        return None

    def find_chrome_youtube_window(self, max_tab_switches: int = 10):
        windows = [
            (hwnd, title)
            for hwnd, title in _iter_visible_windows()
            if title.endswith("- Google Chrome")
        ]
        # Prefer Chrome window already showing YouTube
        windows.sort(key=lambda item: "youtube" not in item[1].lower())
        for hwnd, _ in windows:
            if not _bring_front(hwnd):
                continue
            for _ in range(max_tab_switches):
                if "youtube" in _get_window_title(hwnd).lower():
                    return hwnd
                pyautogui.hotkey("ctrl", "tab")
                time.sleep(0.18)
        return None

    def _navigate_focused_window(self, url: str):
        pyperclip.copy(url)
        time.sleep(0.1)
        pyautogui.hotkey("ctrl", "l")
        time.sleep(0.15)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.08)
        pyautogui.press("enter")

    def open_url(self, url: str, target: str = None):
        chosen = (target or self.default_target).lower()
        if chosen not in ("app", "chrome"):
            chosen = self.default_target
        self.last_target = chosen

        chrome_exe = find_chrome_exe()
        if chosen == "app":
            existing = self.find_pwa_window()
            if existing and _bring_front(existing):
                if url != "https://www.youtube.com":
                    self._navigate_focused_window(url)
                return "app"

            if url == "https://www.youtube.com" and os.path.exists(self.chrome_proxy_path):
                subprocess.Popen(
                    [
                        self.chrome_proxy_path,
                        f"--profile-directory={self.chrome_profile}",
                        f"--app-id={self.app_id}",
                    ]
                )
                return "app"

            if chrome_exe:
                subprocess.Popen(
                    [
                        chrome_exe,
                        f"--profile-directory={self.chrome_profile}",
                        f"--app={url}",
                    ]
                )
                return "app"

        # Chrome tab target (or fallback if chrome_proxy unavailable)
        existing_chrome = self.find_chrome_youtube_window()
        if existing_chrome:
            if url != "https://www.youtube.com":
                self._navigate_focused_window(url)
            return "chrome"

        if chrome_exe:
            subprocess.Popen(
                [chrome_exe, f"--profile-directory={self.chrome_profile}", url]
            )
        else:
            webbrowser.open_new_tab(url)
        return "chrome"

    def search_video(self, query: str):
        search_url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
        try:
            req = urllib.request.Request(
                search_url,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
                    ),
                    "Accept-Language": "en-IN,en;q=0.9,hi;q=0.8",
                },
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                html = resp.read().decode("utf-8", errors="ignore")
            vid, title = _extract_first_video_from_html(html)
            if vid:
                return f"https://www.youtube.com/watch?v={vid}", title, True
        except Exception as exc:
            log.warning("YouTube search failed for %r: %s", query, exc)
        return search_url, "", False

    def play(self, query: str, target: str = None):
        url, title, direct = self.search_video(query)
        used_target = self.open_url(url, target=target)
        return used_target, title, direct

    def focus_any(self, prefer: str = None) -> bool:
        order = []
        first = (prefer or self.last_target or self.default_target).lower()
        order.append(first)
        other = "chrome" if first == "app" else "app"
        order.append(other)

        for target in order:
            if target == "app":
                hwnd = self.find_pwa_window()
                if hwnd and _bring_front(hwnd):
                    self.last_target = "app"
                    return True
            else:
                hwnd = self.find_chrome_youtube_window()
                if hwnd:
                    self.last_target = "chrome"
                    return True
        return False

    def send_hotkey(self, *keys, target: str = None) -> bool:
        if not self.focus_any(prefer=target):
            return False
        pyautogui.hotkey(*keys)
        return True

    def toggle_play_pause(self):
        pyautogui.press("playpause")

    def close(self, target: str = None) -> tuple[bool, str]:
        chosen = (target or "auto").lower()
        if chosen in ("auto", "app"):
            hwnd = self.find_pwa_window()
            if hwnd:
                win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
                return True, "app"
            if chosen == "app":
                return False, "app"

        if chosen in ("auto", "chrome"):
            hwnd = self.find_chrome_youtube_window()
            if hwnd:
                pyautogui.hotkey("ctrl", "w")
                return True, "chrome"
        return False, chosen
