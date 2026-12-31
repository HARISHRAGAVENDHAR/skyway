"""Demo appointments and their calendar files."""
from datetime import datetime, timedelta, timezone
from typing import Any, Dict


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    """Calendar lines may hold 75 bytes at most."""
    out, size = "", 0
    for char in line:
        width = len(char.encode())
        if size + width > 74:
            out, size = out + "\r\n ", 1
        out, size = out + char, size + width
    return out


def build_ics(demo: Dict[str, Any], settings: Dict[str, str]) -> str:
    """An invite with reminders 24 hours and 2 hours before. Times are stored in this computer's time zone."""
    def stamp(moment: datetime) -> str:
        return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    start = datetime.fromisoformat(demo["starts_at"])
    sender = settings.get("sender_company") or settings.get("sender_name") or "Skyway"
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Skyway//Demos//EN", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
        "BEGIN:VEVENT", f"UID:skyway-demo-{demo['id']}@skyway.local", f"DTSTAMP:{stamp(datetime.now())}",
        f"DTSTART:{stamp(start)}", f"DTEND:{stamp(start + timedelta(minutes=demo['duration_minutes']))}",
        f"SUMMARY:{_escape(f'Demo: {sender} and ' + demo['company_name'])}",
    ]
    for hours in (24, 2):
        lines += ["BEGIN:VALARM", f"TRIGGER:-PT{hours}H", "ACTION:DISPLAY", "DESCRIPTION:Demo reminder", "END:VALARM"]
    lines += ["END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(map(_fold, lines)) + "\r\n"
