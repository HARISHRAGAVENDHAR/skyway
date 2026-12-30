"""Skyway web app: pages and API."""
import os
import re
from contextlib import asynccontextmanager
from datetime import datetime
from typing import List, Literal
from urllib.parse import urlparse

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app import database as store
from app.autopilot import autopilot, deliver, status
from app.csv_import import CSVDeduplicator
from app.demos import build_ics
from app.email_engine import M365Session, daily_cap
from app.email_sequencer import EmailSequencer, render
from app.ollama_client import OllamaClient

MAX_UPLOAD = 10 * 1024 * 1024
SECRETS = {"smtp_password"}


@asynccontextmanager
async def lifespan(_: FastAPI):
    autopilot.start()
    yield
    autopilot.stop()


app = FastAPI(title="Skyway - B2B Sales Autopilot", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=os.path.join(store.PROJECT_ROOT, "static")), name="static")
templates = Jinja2Templates(directory=os.path.join(store.PROJECT_ROOT, "templates"))
templates.env.globals["asset_version"] = int(max(
    os.path.getmtime(os.path.join(store.PROJECT_ROOT, "static", f)) for f in ("app.css", "app.js")))


@app.middleware("http")
async def same_site_only(request: Request, call_next):
    """Other websites open in the same browser must not be able to change anything here."""
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin and urlparse(origin).netloc != request.headers.get("host"):
        return JSONResponse({"success": False, "error": "Request from another website refused"}, 403)
    return await call_next(request)


# The app has no login, so it answers only to this computer.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])


# --- pages -------------------------------------------------------------------

def page(path: str, template: str, name: str):
    def view(request: Request):
        settings = {k: v for k, v in store.get_settings().items() if k not in SECRETS}
        settings["has_password"] = bool(store.get_settings("smtp_password")["value"])
        return templates.TemplateResponse(request, template, {"page": name, "settings": settings})
    app.get(path, include_in_schema=False)(view)


page("/", "dashboard.html", "dashboard")
page("/find-leads", "find_leads.html", "find")
page("/leads", "leads.html", "leads")
page("/email-queue", "email_queue.html", "queue")
page("/demos", "demos.html", "demos")
page("/settings", "settings.html", "settings")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/status")
def api_status():
    return status()


@app.get("/api/activity")
def api_activity():
    return store.recent_activity()


class Switch(BaseModel):
    enabled: bool


@app.post("/api/autopilot")
def set_autopilot(body: Switch):
    store.set_settings({"autopilot_enabled": int(body.enabled)})
    store.log_activity("autopilot", f"Autopilot turned {'on' if body.enabled else 'off'}")
    autopilot.settings_changed()
    return {"success": True}


# --- searches and import --------------------------------------------------------

class Search(BaseModel):
    query: str = Field(min_length=3, max_length=200)
    max_results: int = Field(25, ge=1, le=100)


@app.post("/api/leads/search")
def queue_search(body: Search):
    query = " ".join(body.query.split())
    with store.db() as conn:
        if conn.execute("SELECT 1 FROM searches WHERE LOWER(query) = ? AND status IN ('queued', 'running')",
                        (query.lower(),)).fetchone():
            return {"success": False, "error": "This search is already in the list."}
        conn.execute("INSERT INTO searches (query, max_results, created_at) VALUES (?, ?, ?)",
                     (query, body.max_results, store.now_str()))
    autopilot.wake("search")
    return {"success": True}


@app.get("/api/searches")
def list_searches():
    with store.db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM searches ORDER BY id DESC LIMIT 30")]


@app.post("/api/searches/{search_id}/{action}")
def change_search(search_id: int, action: Literal["skip", "retry"]):
    new, old = ("skipped", ("queued", "running")) if action == "skip" else ("queued", ("failed", "skipped", "completed"))
    with store.db() as conn:
        done = conn.execute("UPDATE searches SET status = ? WHERE id = ? AND status IN (%s)" % ",".join("?" * len(old)),
                            (new, search_id, *old)).rowcount
    autopilot.wake("search")
    return {"success": bool(done), "error": "" if done else "The search has changed in the meantime."}


@app.post("/api/leads/import")
def import_leads(file: UploadFile = File(...), dedup_by: Literal["email", "company_city"] = Form("company_city")):
    raw = file.file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD:
        return {"success": False, "error": "The file is larger than 10 MB."}
    try:
        result = CSVDeduplicator.import_leads(CSVDeduplicator.parse_csv(raw), dedup_by)
    except ValueError as exc:
        return {"success": False, "error": str(exc)}
    result.pop("leads")
    store.log_activity("import", f"CSV import: {result['added_to_db']} new leads from {result['imported']} rows")
    autopilot.wake("mail")
    return {"success": True, **result}


# --- leads -----------------------------------------------------------------------

@app.get("/api/leads")
def list_leads(status: str = "", min_score: int = 0, q: str = "", has_email: bool = False,
               limit: int = 50, offset: int = 0):
    found = {"status": status or None, "min_score": min_score or None, "q": q.strip(), "has_email": has_email}
    return {"leads": store.get_leads(**found, limit=max(1, min(limit, 500)), offset=max(0, offset)),
            "total": store.count_leads(**found)}


def _lead(lead_id: int):
    lead = store.get_lead(lead_id)
    if not lead:
        raise HTTPException(404, "Lead not found")
    return lead


@app.get("/api/leads/{lead_id}")
def lead_detail(lead_id: int):
    settings = store.get_settings()
    emails = [{**m, "subject": render(m["subject"], settings), "body": render(m["body"], settings)}
              for m in store.get_emails(lead_id)]
    return {**_lead(lead_id), "emails": emails}


@app.get("/api/leads/{lead_id}/brief.pdf")
def lead_brief(lead_id: int):
    lead = _lead(lead_id)
    name = re.sub(r"[^A-Za-z0-9]+", "_", lead["company_name"]).strip("_") or "prospect"
    return Response(EmailSequencer.pdf_brief(lead, store.get_settings()), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="brief_{name}.pdf"'})


@app.post("/api/leads/{lead_id}/sequence")
def make_sequence(lead_id: int):
    return EmailSequencer.create_for_lead(lead_id)


class Bulk(BaseModel):
    ids: List[int] = Field(min_length=1, max_length=500)
    action: Literal["stop", "reset"]


@app.post("/api/leads/bulk")
def bulk(body: Bulk):
    done = 0
    for lead_id in body.ids:
        lead = store.get_lead(lead_id)
        if not lead:
            continue
        if body.action == "reset":
            done += store.reset_sequence(lead_id)
        elif lead["status"] in ("new", "sequenced", "contacted"):
            store.cancel_followups(lead_id, "stopped")
            done += 1
    return {"success": True, "changed": done, "unchanged": len(body.ids) - done}


# --- email queue ------------------------------------------------------------------

@app.get("/api/email/queue")
def email_queue():
    settings = store.get_settings()
    return {"counts": store.queue_counts(), "emails": [
        {**m, "subject": render(m["subject"], settings), "body": render(m["body"], settings)} for m in store.list_queue()]}


class ManualSend(BaseModel):
    lead_id: int
    step: int = Field(ge=1, le=4)


@app.post("/api/email/send-manual")
def send_manual(body: ManualSend):
    """A person decided to send this now, so office hours and pauses do not count. The daily limit does."""
    lead = _lead(body.lead_id)
    if lead["status"] in ("bounced", "stopped"):
        return {"success": False, "error": f"This lead is {lead['status']}. Nothing is sent to it."}
    stats = store.sent_stats()
    if stats["today"] >= daily_cap(store.get_settings(), stats["first"]):
        return {"success": False, "error": "The daily limit is reached. You can change it under Settings."}
    if lead["status"] == "new":
        made = EmailSequencer.create_for_lead(body.lead_id)
        if not made["success"]:
            return made
    mail = next((m for m in store.get_emails(body.lead_id) if m["step"] == body.step), None)
    if not mail or mail["status"] == "cancelled":
        return {"success": False, "error": "This step is no longer planned for this lead."}
    return deliver(mail["id"])


@app.post("/api/email/{email_id}/{action}")
def change_email(email_id: int, action: Literal["retry", "mark-sent"]):
    mail = store.get_email(email_id)
    if not mail or mail["status"] not in ("queued", "failed"):
        return {"success": False, "error": "This email has changed in the meantime."}
    if action == "mark-sent":
        return {"success": store.record_sent(email_id)}
    with store.db() as conn:
        conn.execute("UPDATE emails SET status = 'queued', error = '', scheduled_at = ? WHERE id = ? AND status = 'failed'",
                     (store.now_str(), email_id))
    autopilot.wake("mail")
    return {"success": True}


# --- demos --------------------------------------------------------------------------

def _demos(where: str = "1=1", params: tuple = ()):
    with store.db() as conn:
        return [dict(r) for r in conn.execute(
            f"SELECT d.*, l.company_name, l.email FROM demos d JOIN leads l ON l.id = d.lead_id WHERE {where} "
            "ORDER BY d.status != 'scheduled', d.starts_at", params)]


@app.get("/api/demos")
def list_demos():
    return _demos()


class NewDemo(BaseModel):
    prospect_id: int
    starts_at: datetime
    duration_minutes: Literal[15, 30, 60] = 30


@app.post("/api/demos/generate-ics")
def create_demo(body: NewDemo):
    lead = _lead(body.prospect_id)
    start = body.starts_at.replace(tzinfo=None) if body.starts_at.tzinfo is None else body.starts_at.astimezone().replace(tzinfo=None)
    if start < datetime.now():
        return {"success": False, "error": "Choose a time in the future."}
    with store.db() as conn:
        demo_id = conn.execute("INSERT INTO demos (lead_id, starts_at, duration_minutes) VALUES (?, ?, ?)",
                               (lead["id"], store.now_str(start), body.duration_minutes)).lastrowid
    store.cancel_followups(lead["id"], "demo")
    store.log_activity("demo", f"Demo with {lead['company_name']} on {start:%d %b, %H:%M}")
    return {"success": True, "id": demo_id}


@app.get("/api/demos/{demo_id}/invite.ics")
def demo_invite(demo_id: int):
    found = _demos("d.id = ?", (demo_id,))
    if not found:
        raise HTTPException(404, "Demo not found")
    return Response(build_ics(found[0], store.get_settings()), media_type="text/calendar",
                    headers={"Content-Disposition": f'attachment; filename="demo_{demo_id}.ics"'})


@app.post("/api/demos/{demo_id}/{action}")
def change_demo(demo_id: int, action: Literal["completed", "cancelled"]):
    with store.db() as conn:
        done = conn.execute("UPDATE demos SET status = ? WHERE id = ? AND status = 'scheduled'", (action, demo_id)).rowcount
    return {"success": bool(done)}


# --- settings -------------------------------------------------------------------------

class Sender(BaseModel):
    sender_name: str = Field("", max_length=100)
    sender_company: str = Field("", max_length=100)
    sender_email: str = Field("", max_length=200, pattern=r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$")
    smtp_password: str = ""
    smtp_host: str = Field("", max_length=200, pattern=r"^[\w.\-]*$")
    smtp_port: int = Field(587, ge=1, le=65535)
    imap_host: str = Field("", max_length=200, pattern=r"^[\w.\-]*$")
    chrome_profile_path: str = ""


@app.post("/api/settings/save-sender")
def save_sender(body: Sender):
    values = {k: " ".join(v.split()) if k.startswith("sender_") else v for k, v in body.model_dump().items()}
    old = store.get_settings()
    # The password is kept only for the account it was typed for.
    same = old.get("sender_email") == values["sender_email"] and old.get("smtp_host") == values["smtp_host"]
    if not values["smtp_password"] and same:
        del values["smtp_password"]
    store.set_settings(values)
    autopilot.settings_changed()
    return {"success": True}


class Safety(BaseModel):
    business_hours_start: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    business_hours_end: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    daily_send_cap: int = Field(ge=0, le=1000)
    send_interval_secs: int = Field(ge=10, le=86400)
    warmup_ramp: bool = False


@app.post("/api/settings/save-safety")
def save_safety(body: Safety):
    if body.business_hours_start >= body.business_hours_end:
        return {"success": False, "error": "The end of business hours must be later than the start."}
    store.set_settings({**body.model_dump(), "warmup_ramp": int(body.warmup_ramp)})
    autopilot.settings_changed()
    return {"success": True}


class Ollama(BaseModel):
    ollama_model: str = Field(min_length=1, max_length=100)
    ollama_base_url: str = Field(pattern=r"^https?://\S+$", max_length=200)


@app.post("/api/settings/save-ollama")
def save_ollama(body: Ollama):
    store.set_settings(body.model_dump())
    return {"success": True}


@app.get("/api/settings/test-ollama")
def test_ollama(fresh: bool = False):
    return OllamaClient.from_settings(store.get_settings()).status(fresh)


@app.post("/api/settings/connect-m365")
def connect_m365():
    problem = M365Session(store.get_settings()).connect_in_background()
    return {"success": not problem, "error": problem}


@app.post("/api/settings/disconnect-m365")
def disconnect_m365():
    store.set_settings({"m365_connected": "0"})
    return {"success": True}
