"""Local AI (Ollama) and the prospect brief as PDF. Everything works without Ollama."""
import io
import re
import time
from typing import Any, Dict, Optional
from xml.sax.saxutils import escape

import httpx

DEFAULT_URL = "http://localhost:11434"
DEFAULT_MODEL = "qwen2.5:1.5b"
STEP_NAMES = {1: "Intro", 2: "Day 3 follow-up", 3: "Day 7 value", 4: "Day 12 goodbye"}

_status_cache: Dict[tuple, tuple] = {}


class OllamaClient:
    """Small client for a local Ollama server."""

    def __init__(self, base_url: str = "", model: str = ""):
        self.base_url = (base_url or DEFAULT_URL).rstrip("/")
        self.model = model or DEFAULT_MODEL

    @classmethod
    def from_settings(cls, settings: Dict[str, str]) -> "OllamaClient":
        return cls(settings.get("ollama_base_url", ""), settings.get("ollama_model", ""))

    def status(self, fresh: bool = False) -> Dict[str, Any]:
        """Is the server there, with the model? Remembered for 30 seconds so that pages never wait for it."""
        key = (self.base_url, self.model)
        cached = _status_cache.get(key)
        if cached and not fresh and time.monotonic() - cached[0] < 30:
            return cached[1]
        try:
            resp = httpx.get(f"{self.base_url}/api/tags", timeout=2, trust_env=False)
            resp.raise_for_status()
            names = {m.get("name", "") for m in resp.json().get("models", [])}
            wanted = self.model if ":" in self.model else f"{self.model}:latest"
            result = ({"online": True, "error": ""} if wanted in names else
                      {"online": False, "error": f"Ollama runs, but the model is missing. Run: ollama pull {self.model}"})
        except Exception:
            result = {"online": False, "error": f"No Ollama at {self.base_url}. Emails use the built-in templates."}
        _status_cache[key] = (time.monotonic(), result)
        return result

    def generate(self, prompt: str, system: str = "", max_tokens: int = 220, timeout: int = 90) -> Optional[str]:
        """Text from the model, or None if anything goes wrong."""
        try:
            resp = httpx.post(f"{self.base_url}/api/generate", timeout=timeout, trust_env=False, json={
                "model": self.model, "prompt": prompt, "system": system, "stream": False,
                "options": {"temperature": 0.3, "num_predict": max_tokens}})
            resp.raise_for_status()
            return (resp.json().get("response") or "").strip() or None
        except Exception:
            return None

    def improve_middle(self, middle: str, lead: Dict[str, Any]) -> Optional[str]:
        """Reword the middle of an email for one company. Returns None unless the result is safe to send."""
        text = self.generate(
            f"Company: {lead.get('company_name')}\nBusiness: {lead.get('industry_profession') or 'unknown'}\n"
            f"City: {lead.get('city') or 'unknown'}\n\nText:\n{middle}\n\nReworded text:",
            system="You reword the middle part of a short, polite business email so that it fits the company. "
                   "Keep the meaning and the question. Do not add facts, numbers, prices, promises, links, "
                   "a greeting or a signature. At most 80 words. Answer with the text only.")
        return text if text and is_safe_text(text, middle) else None

    @staticmethod
    def generate_pdf_brief(lead_info: Dict[str, Any], email_sequence: Dict[int, str], product_track: str = "") -> bytes:
        """Company details and the planned emails, as a PDF."""
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

        styles = getSampleStyleSheet()
        name = str(lead_info.get("company_name") or "Prospect")
        parts = [Paragraph(f"Prospect brief: {escape(name)}", styles["Title"])]
        rows = [("Business", "industry_profession"), ("City", "city"), ("Contact", "contact_name"), ("Email", "email"),
                ("Phone", "phone"), ("Website", "website"), ("Software seen", "tech_stack")]
        for label, key in rows:
            if lead_info.get(key):
                parts.append(Paragraph(f"<b>{label}:</b> {escape(str(lead_info[key]))}", styles["Normal"]))
        if product_track:
            parts.append(Paragraph(f"<b>Offer:</b> {escape(product_track)}", styles["Normal"]))
        for step, text in sorted(email_sequence.items()):
            parts += [Spacer(1, 14), Paragraph(f"Step {step}: {STEP_NAMES.get(step, '')}", styles["Heading3"])]
            parts += [Paragraph(escape(p).replace("\n", "<br/>"), styles["BodyText"]) for p in text.split("\n\n")]
        buffer = io.BytesIO()
        SimpleDocTemplate(buffer, pagesize=A4, title=f"Prospect brief: {name}").build(parts)
        return buffer.getvalue()


def is_safe_text(text: str, original: str) -> bool:
    """Small models invent links, numbers and placeholders. Such a text is not used."""
    words = len(text.split())
    invented = set(re.findall(r"\d+", text)) - set(re.findall(r"\d+", original))
    return (12 <= words <= 120 and not invented
            and not re.search(r"https?:|www\.|[\[\]{}<>*#%]|\b(?:dear|regards|sincerely|subject:|guarantee)", text, re.I))
