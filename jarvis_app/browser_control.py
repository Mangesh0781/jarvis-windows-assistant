"""Lightweight Chrome web search & browser automation helpers."""

import base64
import re
import subprocess
import time
import urllib.parse
import webbrowser

import pyautogui
import pyperclip
import requests
from bs4 import BeautifulSoup

from .logger import get_logger
from .youtube import find_chrome_exe

log = get_logger("jarvis.browser")

SKIP_HOSTS = (
    "duckduckgo.com",
    "google.com/search",
    "google.com/url",
    "bing.com/ck/",
    "bing.com/search",
    "microsoft.com/en-us/bing",
)


def _decode_bing_href(href: str) -> str:
    if not href:
        return ""
    parsed = urllib.parse.urlparse(href)
    if "bing.com" in parsed.netloc and parsed.path.startswith("/ck/a"):
        u = urllib.parse.parse_qs(parsed.query).get("u", [""])[0]
        if u.startswith("a1"):
            b64 = u[2:]
            b64 += "=" * (-len(b64) % 4)
            try:
                return base64.urlsafe_b64decode(b64).decode("utf-8", errors="ignore")
            except Exception:
                return ""
    return href


def _clean_ddg_href(href: str) -> str:
    if not href:
        return ""
    if href.startswith("//"):
        href = "https:" + href
    parsed = urllib.parse.urlparse(href)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        qs = urllib.parse.parse_qs(parsed.query)
        real = qs.get("uddg", [""])[0]
        return urllib.parse.unquote(real) if real else ""
    if href.startswith("http://") or href.startswith("https://"):
        return href
    return ""


def _is_valid_result_url(url: str) -> bool:
    if not url or not (url.startswith("http://") or url.startswith("https://")):
        return False
    low = url.lower()
    if any(skip in low for skip in SKIP_HOSTS):
        return False
    if "ad_domain" in low or "ad_provider" in low or "/aclick" in low:
        return False
    return True


class BrowserController:
    def __init__(self, cfg: dict):
        yt = cfg.get("youtube", {})
        self.chrome_profile = yt.get("chrome_profile", "Default")
        self.last_results: list[tuple[str, str]] = []
        self._http = requests.Session()
        self._http.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
                ),
                "Accept-Language": "en-IN,en;q=0.9,hi;q=0.8",
            }
        )

    def open_url(self, url: str, incognito: bool = False):
        chrome = find_chrome_exe()
        if chrome:
            args = [chrome, f"--profile-directory={self.chrome_profile}"]
            if incognito:
                args.append("--incognito")
            args.append(url)
            subprocess.Popen(args)
        else:
            webbrowser.open_new_tab(url)

    def search_web_results(self, query: str, limit: int = 5) -> list[tuple[str, str]]:
        """Fetch real organic search results via Bing HTML (decoded direct URLs, DDG backup)."""
        results: list[tuple[str, str]] = []
        try:
            resp = self._http.get(
                "https://www.bing.com/search",
                params={"q": query, "setlang": "en-IN"},
                timeout=8,
            )
            if resp.status_code == 200:
                soup = BeautifulSoup(resp.text, "html.parser")
                for a in soup.select("li.b_algo h2 a"):
                    url = _decode_bing_href(a.get("href", ""))
                    title = a.get_text(" ", strip=True)
                    if _is_valid_result_url(url):
                        results.append((url, title))
                        if len(results) >= limit:
                            break
        except Exception as exc:
            log.warning("Bing search failed for %r: %s", query, exc)

        if not results:
            try:
                resp = self._http.post(
                    "https://html.duckduckgo.com/html/",
                    data={"q": query, "kl": "in-en"},
                    timeout=8,
                )
                if resp.status_code == 200:
                    soup = BeautifulSoup(resp.text, "html.parser")
                    for a in soup.select("a.result__a"):
                        url = _clean_ddg_href(a.get("href", ""))
                        title = a.get_text(" ", strip=True)
                        if _is_valid_result_url(url):
                            results.append((url, title))
                            if len(results) >= limit:
                                break
            except Exception as exc:
                log.warning("DuckDuckGo fallback search failed for %r: %s", query, exc)

        if results:
            self.last_results = results
        return results

    def search_and_open_first(self, query: str) -> tuple[bool, str, str]:
        """Search web and directly open the #1 organic website (fallback: Google search)."""
        results = self.search_web_results(query, limit=5)
        if results:
            url, title = results[0]
            self.open_url(url)
            log.info("Opened #1 result: %s (%s)", title, url)
            return True, url, title
        google_url = "https://www.google.com/search?q=" + urllib.parse.quote(query)
        self.open_url(google_url)
        return False, google_url, ""

    def open_cached_result(self, index: int = 0) -> tuple[bool, str]:
        if 0 <= index < len(self.last_results):
            url, title = self.last_results[index]
            self.open_url(url)
            return True, title
        return False, ""

    def open_google_search(self, query: str):
        # Cache organic results in background? Quick synchronous fetch isn't needed for instant open,
        # so open Google immediately and warm first result for follow-up "open first website"!
        url = "https://www.google.com/search?q=" + urllib.parse.quote(query)
        self.open_url(url)
        import threading
        threading.Thread(
            target=self.search_web_results, args=(query, 5), daemon=True, name="web-prefetch"
        ).start()

    # Common keyboard browser actions (work on active Chrome / Edge window)
    def new_tab(self):
        pyautogui.hotkey("ctrl", "t")

    def close_tab(self):
        pyautogui.hotkey("ctrl", "w")

    def reopen_tab(self):
        pyautogui.hotkey("ctrl", "shift", "t")

    def next_tab(self):
        pyautogui.hotkey("ctrl", "tab")

    def prev_tab(self):
        pyautogui.hotkey("ctrl", "shift", "tab")

    def refresh(self):
        pyautogui.hotkey("ctrl", "r")

    def go_back(self):
        pyautogui.hotkey("alt", "left")

    def go_forward(self):
        pyautogui.hotkey("alt", "right")

    def scroll(self, amount: int):
        pyautogui.scroll(amount)

    def scroll_top(self):
        pyautogui.press("home")

    def scroll_bottom(self):
        pyautogui.press("end")

    def zoom_in(self):
        pyautogui.hotkey("ctrl", "=")

    def zoom_out(self):
        pyautogui.hotkey("ctrl", "-")

    def zoom_reset(self):
        pyautogui.hotkey("ctrl", "0")

    def bookmark(self):
        pyautogui.hotkey("ctrl", "d")

    def downloads(self):
        pyautogui.hotkey("ctrl", "j")

    def history(self):
        pyautogui.hotkey("ctrl", "h")

    def open_website_shortcut(self, raw_site: str) -> tuple[bool, str]:
        """Open well-known sites or domain names directly (e.g. 'github', 'chatgpt.com')."""
        known = {
            "google": "https://www.google.com",
            "gmail": "https://mail.google.com",
            "mail": "https://mail.google.com",
            "github": "https://github.com",
            "linkedin": "https://www.linkedin.com",
            "instagram": "https://www.instagram.com",
            "twitter": "https://x.com",
            "x": "https://x.com",
            "chatgpt": "https://chatgpt.com",
            "whatsapp": "https://web.whatsapp.com",
            "spotify": "https://open.spotify.com",
            "stackoverflow": "https://stackoverflow.com",
            "stack overflow": "https://stackoverflow.com",
            "maps": "https://maps.google.com",
            "google maps": "https://maps.google.com",
            "drive": "https://drive.google.com",
            "google drive": "https://drive.google.com",
            "netflix": "https://www.netflix.com",
            "amazon": "https://www.amazon.in",
            "flipkart": "https://www.flipkart.com",
            "wikipedia": "https://www.wikipedia.org",
        }
        s = raw_site.lower().strip()
        if s in known:
            self.open_url(known[s])
            return True, s
        if re.match(r"^[a-z0-9-]+(\.[a-z0-9-]+)+(/.*)?$", s):
            self.open_url("https://" + s)
            return True, s
        return False, s


def type_text_clipboard(text: str):
    """Safely type any text/Hinglish into the focused window via clipboard paste."""
    if not text:
        return
    pyperclip.copy(text)
    time.sleep(0.08)
    pyautogui.hotkey("ctrl", "v")
