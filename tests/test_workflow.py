"""The whole way of a lead: found, written to, answered, met."""
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import autopilot as ap
from app import database as store
from app import email_engine as mail
from app.email_sequencer import EmailSequencer, split_body
from app.leads import save_lead
from app.main import app
from app.ollama_client import is_safe_text
from app.scrapers.google_maps import MapsUnavailable
from app.scrapers.openstreetmap import build_query
from app.scrapers.website_crawler import pick_email


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", str(tmp_path / "leads.db"))
    store.init_db()
    monkeypatch.setattr(ap.OllamaClient, "status", lambda self, fresh=False: {"online": False, "error": ""})


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr(ap, "send_email", lambda s, to, subject, body: sent.append((to, subject, body)))
    monkeypatch.setattr(ap, "check_replies", lambda s: 0)
    store.set_settings({"sender_name": "Asha", "sender_company": "Skyway", "autopilot_enabled": 1,
                        "business_hours_start": "00:00", "business_hours_end": "23:59", "send_interval_secs": 0})
    monkeypatch.setattr(ap, "blocked_reason", lambda s, stats: mail.blocked_reason(s, stats, datetime(2030, 1, 7, 11)))
    return sent


def lead(name="Kumar Mills Ltd", email="info@kumarmills.in", **more):
    return save_lead({"company_name": name, "email": email, "city": "Karur", **more})


def incoming(body, sender="info@kumarmills.in", subject="Re: hello"):
    return [{"from": sender, "subject": subject, "body": body}]


def make_due():
    with store.db() as conn:
        conn.execute("UPDATE emails SET scheduled_at = '2020-01-01 00:00:00' WHERE status = 'queued'")


@pytest.mark.parametrize("path", ["/", "/find-leads", "/leads", "/email-queue", "/demos", "/settings", "/health",
                                  "/api/status", "/api/activity", "/api/searches", "/api/leads", "/api/email/queue", "/api/demos"])
def test_every_page_and_list_answers(client, path):
    assert client.get(path).status_code == 200


def test_autopilot_sends_one_step_at_a_time_and_only_when_due(outbox):
    lid = lead()
    pilot = ap.Autopilot()
    pilot.mail_step()
    pilot.mail_step()
    assert [to for to, *_ in outbox] == ["info@kumarmills.in"]
    assert "Asha\nSkyway" in outbox[0][2] and "{{" not in outbox[0][2]
    assert store.get_lead(lid)["status"] == "contacted"
    planned = datetime.fromisoformat(store.get_emails(lid)[1]["scheduled_at"])
    assert timedelta(days=2, hours=23) < planned - datetime.now() < timedelta(days=3, minutes=1)
    make_due()
    pilot.mail_step()
    assert len(outbox) == 2 and store.get_emails(lid)[2]["status"] == "queued"


def test_autopilot_off_sends_nothing(outbox):
    lead()
    store.set_settings({"autopilot_enabled": 0})
    ap.Autopilot().mail_step()
    assert not outbox


def test_limits():
    settings = {"daily_send_cap": "20", "warmup_ramp": "1", "send_interval_secs": "300"}
    now = datetime.now().replace(hour=11, minute=0)
    stats = {"today": 0, "first": None, "last": None}
    assert mail.blocked_reason(settings, stats, now) == ""
    assert "hours" in mail.blocked_reason(settings, stats, now.replace(hour=20))
    assert "limit" in mail.blocked_reason(settings, {**stats, "today": 10}, now)
    assert "Waiting" in mail.blocked_reason(settings, {**stats, "last": store.now_str(now - timedelta(seconds=60))}, now)


def test_connection_problem_keeps_the_email_and_pauses(outbox, monkeypatch):
    lid = lead()

    def down(*_):
        raise mail.MailUnavailable("No connection")
    monkeypatch.setattr(ap, "send_email", down)
    pilot = ap.Autopilot()
    pilot.mail_step()
    assert store.get_emails(lid)[0]["status"] == "queued" and pilot.alert == "No connection"
    monkeypatch.setattr(ap, "send_email", lambda *a: outbox.append(a))
    pilot.mail_step()
    assert not outbox  # still pausing
    pilot.settings_changed()
    pilot.mail_step()
    assert len(outbox) == 1


def test_failed_step_blocks_followups_and_is_never_sent_twice(outbox, monkeypatch):
    lid = lead()
    monkeypatch.setattr(ap, "send_email", lambda *a: (_ for _ in ()).throw(mail.MailFailed("refused")))
    ap.Autopilot().mail_step()
    make_due()
    assert store.get_emails(lid)[0]["status"] == "failed" and store.next_due_email() is None
    first = store.get_emails(lid)[0]["id"]
    assert store.claim_email(first) and not store.claim_email(first)


@pytest.mark.parametrize("body,status,kind", [
    ("Yes, please call me tomorrow", "replied", "positive"),
    ("Not interested, thanks", "stopped", "negative"),
    ("Stop", "stopped", "negative"),
    ("Who gave you this address?", "replied", "neutral"),
    ("Yes, send a quote.\n\nOn Mon, 6 Jan 2030, Asha wrote:\n> reply \"stop\" and I will not write", "replied", "positive"),
])
def test_replies_stop_followups(outbox, body, status, kind):
    lid = lead()
    ap.Autopilot().mail_step()
    assert mail.BounceReplyHandler.process(incoming(body)) == 1
    row = store.get_lead(lid)
    assert (row["status"], row["reply_kind"]) == (status, kind)
    make_due()
    assert store.next_due_email() is None
    assert store.reset_sequence(lid) == (kind != "negative")


def test_out_of_office_waits_and_bounce_stops(outbox):
    lid = lead()
    ap.Autopilot().mail_step()
    before = store.get_emails(lid)[1]["scheduled_at"]
    mail.BounceReplyHandler.process(incoming("I am away", subject="Automatic reply: hello"))
    assert store.get_lead(lid)["status"] == "contacted" and store.get_emails(lid)[1]["scheduled_at"] > before
    mail.BounceReplyHandler.process(incoming("Address not found: info@kumarmills.in", "mailer-daemon@googlemail.com", "Delivery Status Notification (Failure)"))
    assert store.get_lead(lid)["status"] == "bounced" and not store.reset_sequence(lid)


def test_strangers_are_ignored(outbox):
    lead()
    ap.Autopilot().mail_step()
    assert mail.BounceReplyHandler.process(incoming("Yes, buy now", "news@shop.com", "Offer")) == 0


def test_search_saves_leads_and_falls_back(monkeypatch):
    place = {"company_name": "City Hospital | Best in Karur", "website": "https://city.in", "phone": "1", "address": "", "industry_profession": ""}
    monkeypatch.setattr(ap, "crawl_website", lambda url: {"email": "care@city.in", "contact_name": "", "tech_stack": "Tally"})

    def blocked(*_):
        raise MapsUnavailable("Google asked for a robot check")

    def osm(query, limit, on_place, stop):
        on_place(dict(place))
        on_place(dict(place))
        return 2
    monkeypatch.setattr(ap, "search_google_maps", blocked)
    monkeypatch.setattr(ap, "search_openstreetmap", osm)
    TestClient(app).post("/api/leads/search", json={"query": "hospitals in karur", "max_results": 10})
    assert ap.Autopilot().search_step()
    search = TestClient(app).get("/api/searches").json()[0]
    assert (search["status"], search["found"], search["added"]) == ("completed", 2, 1)
    assert "OpenStreetMap" in search["note"]
    found = store.get_leads()[0]
    assert (found["company_name"], found["email"], found["city"], found["source"]) == ("City Hospital", "care@city.in", "Karur", "openstreetmap")


def test_csv_import_through_the_page(client):
    csv = "\ufeffCompany Name;City;Email\nA Ltd;Karur;a@a.in\nA Ltd;Karur;a@a.in\nB;Salem;\n".encode()
    r = client.post("/api/leads/import", files={"file": ("x.csv", csv)}, data={"dedup_by": "company_city"}).json()
    assert (r["imported"], r["removed"], r["added_to_db"]) == (3, 1, 2)
    assert client.post("/api/leads/import", files={"file": ("x.csv", csv)}).json()["added_to_db"] == 0
    assert not client.post("/api/leads/import", files={"file": ("x.csv", b"foo,bar\n1,2")}).json()["success"]


def test_manual_send_skips_earlier_steps(client, outbox):
    lid = lead()
    assert client.post("/api/email/send-manual", json={"lead_id": lid, "step": 2}).json()["success"]
    assert [m["status"] for m in store.get_emails(lid)] == ["cancelled", "sent", "queued", "queued"]


def test_demo_invite(client, outbox):
    lid = lead()
    ap.Autopilot().mail_step()
    start = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M")
    demo = client.post("/api/demos/generate-ics", json={"prospect_id": lid, "starts_at": start, "duration_minutes": 30}).json()
    ics = client.get(f"/api/demos/{demo['id']}/invite.ics").text
    assert "TRIGGER:-PT24H" in ics and "TRIGGER:-PT2H" in ics and "Kumar Mills" in ics
    assert store.get_lead(lid)["status"] == "demo" and store.queue_counts()["total"] == 0


def test_password_never_leaves_the_server(client):
    profile = {"sender_name": "Asha", "sender_email": "a@b.in", "smtp_host": "smtp.b.in", "smtp_password": "s3cretpw"}
    assert client.post("/api/settings/save-sender", json=profile).json()["success"]
    assert "s3cretpw" not in client.get("/settings").text
    client.post("/api/settings/save-sender", json={**profile, "smtp_password": ""})
    assert store.get_settings("smtp_password")["value"] == "s3cretpw"
    client.post("/api/settings/save-sender", json={**profile, "smtp_host": "evil.in", "smtp_password": ""})
    assert store.get_settings("smtp_password")["value"] == ""


def test_other_websites_are_refused(client):
    assert client.post("/api/autopilot", json={"enabled": True}, headers={"Origin": "https://evil.in"}).status_code == 403
    assert client.get("/api/leads", headers={"Host": "evil.in"}).status_code == 400


def test_pdf_brief(client):
    lid = lead(name="A & B <Textiles>")
    r = client.get(f"/api/leads/{lid}/brief.pdf")
    assert r.content.startswith(b"%PDF")


def test_small_helpers():
    body = EmailSequencer.build_sequence({"company_name": "X"})[1]["body"]
    assert "\n\n".join(split_body(body)) == body
    original = "How do you handle this today at your company, and who looks after it?"
    assert is_safe_text(original + " We are happy to show you.", original)
    assert not is_safe_text(original + " Save 40 percent now with us today.", original)
    assert pick_email(["logo@2x.png", "a@gmail.com", "info@acme.in"], "www.acme.in") == "info@acme.in"
    assert '"amenity"="hospital"' in build_query("Hospitals in Karur", 5) and build_query("Hospitals", 5) == ""
