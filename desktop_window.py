"""Native app window for the frozen Windows build.

Shows the app in its own window (Edge WebView2 through pywebview) instead of
a browser tab. Closing the window quits the app, so neither the tray icon nor
idle_watchdog is needed in this mode.

WebView2 ships with Windows 10 and 11. Where it's missing, pywebview would
fall back to the old Internet Explorer engine, which can't render the app, so
run() refuses that and the caller falls back to the browser and tray icon.
"""

from __future__ import annotations

import logging
import socket
import time

import paths

logger = logging.getLogger(__name__)

_TITLE = "Frostgrave Warband Keeper"


def _wait_for_server(host: str, port: int, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def _storage_dir() -> str:
    # localStorage (theme, layout) must survive restarts, so the WebView
    # profile lives next to config.json rather than in pywebview's private
    # throwaway profile. Not in the user data dir: that can be a synced or
    # shared folder, and a browser profile doesn't belong there.
    path = paths.config_dir() / "webview"
    path.mkdir(parents=True, exist_ok=True)
    return str(path)


def run(host: str, port: int) -> bool:
    """Blocks until the window is closed and returns True. Returns False
    without showing anything if no WebView2 window can be opened. Call from
    the main thread."""
    import webview
    from webview.platforms import winforms

    if winforms.renderer != "edgechromium":
        logger.info("WebView2 unavailable (renderer %s), using the browser", winforms.renderer)
        return False
    if not _wait_for_server(host, port):
        logger.warning("Server on %s:%s did not come up, using the browser", host, port)
        return False

    webview.settings["ALLOW_DOWNLOADS"] = True  # roster PDF and warband export
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    webview.create_window(
        _TITLE,
        f"http://{host}:{port}/",
        width=1280,
        height=860,
        min_size=(800, 600),
        text_select=True,
    )
    webview.start(gui="edgechromium", private_mode=False, storage_path=_storage_dir())
    return True
