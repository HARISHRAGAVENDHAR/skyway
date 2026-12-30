"""Reads companies from a Google Maps search."""
import re
from typing import Callable, Dict
from urllib.parse import quote_plus

from app.browser import launch

ROBOT_RE = re.compile(r"unusual traffic|not a robot|recaptcha", re.I)
PLACE = 'a[href*="/maps/place/"]'


class MapsUnavailable(Exception):
    """Google Maps gave no list. The message says why."""


def _text(page, selector: str) -> str:
    found = page.locator(selector)
    # Icons are private-use characters in front of the text.
    return re.sub(r"[\ue000-\uf8ff\n]", " ", found.first.inner_text()).strip() if found.count() else ""


def _read_panel(page, name: str) -> Dict[str, str]:
    site = page.locator('a[data-item-id="authority"]')
    return {
        "company_name": name,
        "industry_profession": _text(page, 'button[jsaction*="category"]'),
        "phone": _text(page, 'button[data-item-id^="phone:"]'),
        "website": (site.first.get_attribute("href") or "") if site.count() else "",
        "address": _text(page, 'button[data-item-id="address"]'),
    }


def _panel_shows(page, name: str) -> bool:
    """Wait until the details belong to this company, so that no phone number lands on the wrong one."""
    try:
        page.wait_for_function(
            "n => [...document.querySelectorAll('h1')].some(h => h.innerText.trim().toLowerCase() === n)",
            arg=name.strip().lower(), timeout=5000)
        page.wait_for_timeout(250)
        return True
    except Exception:
        return False


def search_google_maps(query: str, max_results: int, on_place: Callable[[Dict[str, str]], None],
                       should_stop: Callable[[], bool] = lambda: False) -> int:
    """Call on_place for every company found. Returns how many there were."""
    from playwright.sync_api import sync_playwright

    count = 0
    with sync_playwright() as p:
        browser = launch(p)
        try:
            page = browser.new_context(locale="en-IN", viewport={"width": 1280, "height": 900}).new_page()
            page.route("**/*", lambda r: r.abort() if r.request.resource_type in ("image", "font", "media") else r.continue_())
            try:
                page.goto(f"https://www.google.com/maps/search/{quote_plus(query)}?hl=en",
                          wait_until="domcontentloaded", timeout=30000)
            except Exception as exc:
                raise MapsUnavailable("Google Maps did not open") from exc
            if "consent." in page.url:
                page.locator('button[aria-label*="Reject"], button[aria-label*="Accept"]').first.click(timeout=5000)
            try:
                page.wait_for_selector(f'div[role="feed"], {PLACE}, h1', timeout=15000)
            except Exception as exc:
                robot = ROBOT_RE.search(page.inner_text("body"))
                raise MapsUnavailable("Google asked for a robot check" if robot else "Google Maps showed no results") from exc

            feed = page.locator('div[role="feed"]')
            seen, idle = 0, 0
            while feed.count() and seen < max_results and idle < 3 and not should_stop():
                feed.first.evaluate("el => el.scrollBy(0, 2500)")
                page.wait_for_timeout(700)
                now = page.locator(PLACE).count()
                idle = idle + 1 if now == seen else 0
                seen = now

            places = page.eval_on_selector_all(
                PLACE, "els => els.map(e => [e.getAttribute('aria-label') || '', e.href])")
            if not places and "/maps/place/" in page.url:  # one exact hit opens directly
                places = [[_text(page, "h1"), page.url]]
            done = set()
            for name, href in places:
                if count >= max_results or should_stop():
                    break
                name, key = name.strip(), href.split("?")[0]
                if not name or key in done:
                    continue
                done.add(key)
                try:
                    link = page.locator(PLACE).and_(page.get_by_label(name, exact=True))
                    if link.count():
                        link.first.click(timeout=4000)
                    if not _panel_shows(page, name):
                        page.goto(href, wait_until="domcontentloaded", timeout=20000)
                        if not _panel_shows(page, name):
                            continue
                    place = _read_panel(page, name)
                except Exception:
                    continue  # one unreadable entry must not end the search
                count += 1
                on_place(place)
        finally:
            browser.close()
    if not count and not should_stop():
        raise MapsUnavailable("Google Maps showed no results")
    return count
