"""Finds an email address, a contact name and software clues on a company's website."""
import re
from typing import Any, Dict, List
from urllib.parse import unquote, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
JUNK_DOMAINS = ("example.", "sentry", "wixpress.com", "domain.com", "yourdomain", "email.com", "schema.org", "w3.org", "godaddy.com")
FILE_ENDINGS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js")
FREE_MAIL = ("gmail.com", "yahoo.com", "yahoo.in", "yahoo.co.in", "hotmail.com", "outlook.com", "live.com", "rediffmail.com")
# Whole words only: "whatSAPp" is not SAP, and "we are busy" is not Busy.
SOFTWARE = {
    "Tally": re.compile(r"\btally(?:\.?erp|prime)?\b", re.I),
    "SAP": re.compile(r"\bSAP\b"),
    "Busy": re.compile(r"\bbusy (?:software|accounting|erp|infotech)\b", re.I),
    "Zoho": re.compile(r"\bzoho\b", re.I),
}
NAME_RE = re.compile(r"\b(?i:contact person|proprietor|founder|director|managing partner|owner)\s*[:\-–]\s*"
                     r"((?:(?:Mr|Mrs|Ms|Dr|CA)\.?\s+)?[A-Z][a-z]+(?:\s+[A-Z]\.?)?\s+[A-Z][a-z]+)\b")
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"}
MAX_BYTES = 2_000_000


def pick_email(found: List[str], host: str) -> str:
    """The best address: on the company's own domain first, then other business domains, then free mail."""
    site = host.lower().removeprefix("www.")
    clean = []
    for address in found:
        address = unquote(address).strip().strip(".").lower()
        domain = address.rpartition("@")[2]
        if (EMAIL_RE.fullmatch(address) and address not in clean and not address.endswith(FILE_ENDINGS)
                and not any(j in domain for j in JUNK_DOMAINS)
                and not re.match(r"no-?reply|donotreply|postmaster|abuse", address)):
            clean.append(address)
    clean.sort(key=lambda a: (not (site and a.endswith("@" + site)), a.endswith(FREE_MAIL)))
    return clean[0] if clean else ""


def _get(client: httpx.Client, url: str):
    """(final url, html), or None if the page is no readable HTML."""
    with client.stream("GET", url) as resp:
        if resp.status_code != 200 or "html" not in resp.headers.get("content-type", "html"):
            return None
        data = b""
        for chunk in resp.iter_bytes():
            data += chunk
            if len(data) > MAX_BYTES:
                break
        return str(resp.url), data.decode(resp.encoding or "utf-8", errors="replace")


def crawl_website(url: str, max_pages: int = 3, timeout: float = 8) -> Dict[str, Any]:
    """{"email", "contact_name", "tech_stack"}; empty values when the site gives nothing."""
    result = {"email": "", "contact_name": "", "tech_stack": ""}
    if not url:
        return result
    if "://" not in url:
        url = "https://" + url
    emails: List[str] = []
    software: List[str] = []
    todo, seen, host = [url], set(), urlparse(url).netloc
    with httpx.Client(timeout=timeout, follow_redirects=True, headers=HEADERS) as client:
        while todo and len(seen) < max_pages:
            current = todo.pop(0)
            if current in seen:
                continue
            seen.add(current)
            try:
                page = _get(client, current)
            except Exception:
                continue
            if not page:
                continue
            base, html = page
            host = urlparse(base).netloc if len(seen) == 1 else host
            soup = BeautifulSoup(html, "html.parser")
            for link in soup.find_all("a", href=True):
                href = link["href"].strip()
                if href.lower().startswith("mailto:"):
                    emails.append(href[7:].split("?")[0])
                elif re.search(r"contact|about|team", href, re.I):
                    full = urljoin(base, href).split("#")[0]
                    if urlparse(full).netloc == host and full not in todo:
                        todo.insert(0, full) if "contact" in href.lower() else todo.append(full)
            for tag in soup(["script", "style", "noscript"]):
                tag.decompose()
            text = " ".join(soup.get_text(" ").split())
            emails += EMAIL_RE.findall(text)
            software += [name for name, pattern in SOFTWARE.items() if pattern.search(text) and name not in software]
            person = NAME_RE.search(text)
            if person and not result["contact_name"]:
                result["contact_name"] = person.group(1)
    result["email"] = pick_email(emails, host)
    result["tech_stack"] = ", ".join(software)
    return result
