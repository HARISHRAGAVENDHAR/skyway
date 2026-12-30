"""Starts a browser that this computer has: Playwright's own, else Chrome, else Edge."""
import os
from typing import Any

MISSING = "No browser found. Install Google Chrome, or run: python -m playwright install chromium"


def launch(playwright, profile_dir: str = "", headless: bool = True) -> Any:
    """A Browser, or a persistent BrowserContext when a profile folder is given."""
    own = os.environ.get("SKYWAY_BROWSER")
    error = None
    for option in ([{"executable_path": own}] if own else [{}, {"channel": "chrome"}, {"channel": "msedge"}]):
        try:
            if profile_dir:
                return playwright.chromium.launch_persistent_context(profile_dir, headless=headless, **option)
            return playwright.chromium.launch(headless=headless, **option)
        except Exception as exc:
            error = exc
            if not any(s in str(exc) for s in ("Executable doesn't exist", "is not found", "distribution")):
                raise
    raise RuntimeError(MISSING) from error
