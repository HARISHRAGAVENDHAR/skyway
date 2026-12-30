"""One way in for every new lead: clean, check for duplicates, score, store."""
import re
import threading
from typing import Any, Dict, Optional

from app.database import add_lead, find_duplicate
from app.qualification import LeadQualifier

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}$")
_lock = threading.Lock()  # searches save from several threads


def save_lead(data: Dict[str, Any]) -> Optional[int]:
    """Store a lead and return its id, or None if it is a duplicate or has no name and no email."""
    lead = {k: str(data.get(k) or "").strip() for k in (
        "company_name", "industry_profession", "city", "email", "phone", "website", "contact_name", "tech_stack")}
    if not EMAIL_RE.match(lead["email"]):
        lead["email"] = ""
    if lead["website"] and not lead["website"].lower().startswith(("http://", "https://")):
        lead["website"] = "https://" + lead["website"]
    if not lead["company_name"]:
        if not lead["email"]:
            return None
        lead["company_name"] = lead["email"].split("@")[1]
    with _lock:
        if find_duplicate(lead["company_name"], lead["city"], lead["email"]):
            return None
        score = LeadQualifier.from_lead_dict(lead)["score"]
        return add_lead(**lead, source=data.get("source") or "scraper", qualification_score=score)
