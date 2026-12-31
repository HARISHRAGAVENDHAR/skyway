"""The four emails for a lead: intro, day 3, day 7 and a goodbye on day 12."""
import re
from typing import Any, Dict

from app.database import get_emails, get_lead, save_sequence
from app.ollama_client import OllamaClient

OPT_OUT = "If you would rather not hear from me, reply \"stop\" and I will not write again."
# The sender is filled in when an email is shown or sent, so a change in Settings reaches waiting emails too.
SIGNATURE = "Best regards,\n{{sender_name}}\n{{sender_company}}"


def render(text: str, settings: Dict[str, str]) -> str:
    """Put the sender into an email."""
    for key in ("sender_name", "sender_company"):
        text = text.replace("{{" + key + "}}", settings.get(key) or "")
    return text.rstrip()


def split_body(body: str):
    """(greeting, middle, ending) of an email written by this module."""
    greeting, rest = body.split("\n\n", 1)
    middle, ending = rest.split("\n\n" + OPT_OUT, 1)
    return greeting, middle, OPT_OUT + ending


class EmailSequencer:
    PRODUCT_TRACKS = {
        "erp_cloud": {
            "name": "ERP Cloud",
            "topic": "accounting and ERP software",
            "offer": "run accounting and ERP software such as Tally, Busy or SAP on a cloud server",
            "problem": "the software sits on one office computer, so work waits when that computer is busy, off or broken",
            "benefit": "Your team opens the same software and the same data from any office or from home, and backups run on their own",
        },
        "ad_multi_branch": {
            "name": "AD Multi-Branch",
            "topic": "user access across your offices",
            "offer": "manage users, passwords and file access for all offices in one place with Active Directory",
            "problem": "every office keeps its own users and files, and nobody is sure who can still open what",
            "benefit": "You add or remove a person once, and it applies in every office",
        },
        "cloud_vm": {
            "name": "Cloud VM",
            "topic": "your office server",
            "offer": "replace the office server with a cloud server that we set up and look after",
            "problem": "the office server gets old, needs repairs and stops work when it fails",
            "benefit": "You can add capacity when you need it, and there is no hardware in the office to maintain",
        },
        "website_ecom": {
            "name": "Website E-Com",
            "topic": "selling online",
            "offer": "set up a website or online shop with payments and stock in one place",
            "problem": "customers ask for photos and prices by phone, one by one",
            "benefit": "Customers see your products and order at any time, and orders arrive in one list",
        },
    }

    @classmethod
    def _infer_product_track(cls, lead: Dict[str, Any]) -> str:
        """The offer that fits best, from what is known about the company."""
        company = (lead.get("company_name") or "").lower()
        industry = (lead.get("industry_profession") or "").lower()
        if lead.get("tech_stack"):
            return "erp_cloud"
        if re.search(r"account|audit|\btax\b|financ", f"{industry} {company}"):
            return "erp_cloud"
        if re.search(r"\b(?:group|inc|corp|llc|branches)\b", company) or re.search(r"logistic|hospital|\bbank", industry):
            return "ad_multi_branch"
        if re.search(r"manufactur|production|factory|industr|engineer", industry):
            return "cloud_vm"
        if re.search(r"commerce|retail|shop|store|showroom|boutique|jewel", industry):
            return "website_ecom"
        return "erp_cloud"

    @classmethod
    def build_sequence(cls, lead: Dict[str, Any], product_track: str = "") -> Dict[int, Dict[str, str]]:
        """{step: {"subject", "body"}}. The same lead always gets the same text, and there are no links."""
        track = cls.PRODUCT_TRACKS.get(product_track) or cls.PRODUCT_TRACKS[cls._infer_product_track(lead)]
        name = lead.get("company_name") or "your company"
        where = f" in {lead['city']}" if lead.get("city") else ""
        greeting = f"Dear {lead['contact_name']}," if lead.get("contact_name") else "Hello,"
        texts = {
            1: (f"A question about {track['topic']} at {name}",
                f"Introducing us in one line: we help companies {track['offer']}. I came across {name}{where} and thought of you.\n\n"
                f"Often {track['problem']}. How do you handle this today?"),
            2: (f"Following up with {name}",
                f"I wrote to you a few days ago about {track['topic']}.\n\n"
                f"{track['benefit']}. Would a 15-minute demo be useful for {name}?"),
            3: (f"What would change for {name}",
                f"One more thought about {track['topic']}: the cost is easiest to judge against what you spend today "
                f"on repairs, waiting time and extra work.\n\n"
                f"If you tell me roughly how many people would use it, I can prepare a comparison for {name}. "
                f"How many would that be?"),
            4: (f"My final email to {name}",
                f"This is my final email about {track['topic']}, as now may not be the right time.\n\n"
                f"If it becomes a topic later, simply reply to this email. Thank you for your time."),
        }
        return {step: {"subject": " ".join(subject.split()), "body": f"{greeting}\n\n{middle}\n\n{OPT_OUT}\n\n{SIGNATURE}"}
                for step, (subject, middle) in texts.items()}

    @classmethod
    def generate_email_sequence(cls, lead: Dict[str, Any], product_track: str = "") -> Dict[int, str]:
        """The four email texts."""
        return {step: mail["body"] for step, mail in cls.build_sequence(lead, product_track).items()}

    @classmethod
    def create_for_lead(cls, lead_id: int, product_track: str = "") -> Dict[str, Any]:
        """Write and queue the emails for a stored lead."""
        lead = get_lead(lead_id)
        if not lead:
            return {"success": False, "error": "Lead not found"}
        if not lead["email"]:
            return {"success": False, "error": "This lead has no email address."}
        if lead["status"] != "new":
            return {"success": False, "error": f"This lead is already {lead['status']}. Use Reset Sequence to start over."}
        track = product_track if product_track in cls.PRODUCT_TRACKS else cls._infer_product_track(lead)
        return {"success": True, "queued": save_sequence(lead_id, cls.build_sequence(lead, track), track)}

    @classmethod
    def pdf_brief(cls, lead: Dict[str, Any], settings: Dict[str, str]) -> bytes:
        track = lead.get("product_track") or cls._infer_product_track(lead)
        stored = {m["step"]: m["body"] for m in get_emails(lead["id"])}
        texts = {**cls.generate_email_sequence(lead, track), **stored}
        return OllamaClient.generate_pdf_brief(lead, {s: render(t, settings) for s, t in texts.items()},
                                               cls.PRODUCT_TRACKS[track]["name"])
