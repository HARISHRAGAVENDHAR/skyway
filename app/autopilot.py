"""Two background threads: one runs searches, the other writes, sends and reads email."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict

from app import database as store
from app.email_engine import MailFailed, MailUnavailable, blocked_reason, check_replies, daily_cap, send_email, short
from app.email_sequencer import EmailSequencer, render, split_body
from app.leads import save_lead
from app.ollama_client import OllamaClient
from app.scrapers.google_maps import MapsUnavailable, search_google_maps
from app.scrapers.openstreetmap import search_openstreetmap, split_query
from app.scrapers.website_crawler import crawl_website

COOLDOWN = 600
REPLY_EVERY = 600


def deliver(email_id: int) -> Dict[str, Any]:
    """Send one stored email. Used by the autopilot and by the Send button."""
    mail = store.get_email(email_id)
    lead = store.get_lead(mail["lead_id"]) if mail else None
    if not lead or not lead["email"]:
        return {"success": False, "error": "This lead has no email address."}
    if not store.claim_email(email_id):
        return {"success": False, "error": "This email was already sent, or is being sent."}
    settings = store.get_settings()
    try:
        send_email(settings, lead["email"], render(mail["subject"], settings), render(mail["body"], settings))
    except MailUnavailable as exc:
        store.finish_email(email_id, "queued", str(exc))
        return {"success": False, "error": str(exc), "unavailable": True}
    except Exception as exc:
        error = str(exc) if isinstance(exc, MailFailed) else f"Unexpected problem: {short(exc)}"
        store.finish_email(email_id, "failed", error)
        store.log_activity("problem", f"Email to {lead['company_name']} failed: {error}")
        return {"success": False, "error": error}
    store.record_sent(email_id)
    store.log_activity("sent", f"Step {mail['step']} sent to {lead['company_name']}")
    return {"success": True}


class Autopilot:
    def __init__(self):
        self.alert = ""      # shown in the top bar until it is solved
        self.waiting = ""    # why nothing is sent right now
        self._pause_until = 0.0
        self._next_reply_check = 0.0
        self._stop = threading.Event()
        self._wake = {"search": threading.Event(), "mail": threading.Event()}
        self._threads = []

    def start(self):
        store.recover_interrupted()
        for name, step, pause in (("search", self.search_step, 5), ("mail", self.mail_step, 10)):
            thread = threading.Thread(target=self._loop, args=(name, step, pause), daemon=True, name=f"skyway-{name}")
            thread.start()
            self._threads.append(thread)

    def stop(self):
        self._stop.set()
        for event in self._wake.values():
            event.set()
        for thread in self._threads:
            thread.join(timeout=3)

    def wake(self, name: str):
        self._wake[name].set()

    def settings_changed(self):
        """Try again at once after the user changed something."""
        self.alert, self._pause_until, self._next_reply_check = "", 0.0, 0.0
        self.wake("mail")

    def _loop(self, name, step, pause):
        while not self._stop.is_set():
            again = False
            try:
                again = step()
            except Exception as exc:  # the loop must survive anything
                store.log_activity("problem", f"{name.capitalize()}: {short(exc)}")
                self._stop.wait(30)
            if not again:
                self._wake[name].wait(pause)
            self._wake[name].clear()

    # --- searches ---

    def search_step(self) -> bool:
        with store.db() as conn:
            row = conn.execute("SELECT * FROM searches WHERE status = 'queued' ORDER BY id LIMIT 1").fetchone()
            if not row or not conn.execute("UPDATE searches SET status = 'running', found = 0, added = 0, note = '' "
                                           "WHERE id = ? AND status = 'queued'", (row["id"],)).rowcount:
                return False
        self.run_search(dict(row))
        return True

    def run_search(self, search: Dict[str, Any]):
        sid, query, limit = search["id"], search["query"], search["max_results"]
        _, city = split_query(query)

        def stopped() -> bool:
            if self._stop.is_set():
                return True
            with store.db() as conn:
                return conn.execute("SELECT status FROM searches WHERE id = ?", (sid,)).fetchone()[0] != "running"

        def bump(column: str):
            with store.db() as conn:
                conn.execute(f"UPDATE searches SET {column} = {column} + 1 WHERE id = ?", (sid,))

        def enrich_and_save(place: Dict[str, str], source: str):
            place = dict(place, source=source)
            # "Apollo Hospitals | Best Hospital in Madurai": the advertising part must not get into emails.
            place["company_name"] = place["company_name"].split("|")[0].strip() or place["company_name"]
            address = [p.strip() for p in place.pop("address", "").split(",")]
            place["city"] = city.split(",")[0].strip().title() or (address[-2] if len(address) > 2 else "")
            if store.find_duplicate(place["company_name"], place["city"]):
                return
            if place.get("website") and not stopped():
                site = crawl_website(place["website"])
                place.update({k: v for k, v in site.items() if v and not place.get(k)})
            if save_lead(place):
                bump("added")

        note, error = "", ""
        with ThreadPoolExecutor(max_workers=6) as pool:
            jobs = []

            def on_place(source):
                def add(place):
                    bump("found")
                    jobs.append(pool.submit(enrich_and_save, place, source))
                return add

            try:
                search_google_maps(query, limit, on_place("google_maps"), stopped)
            except Exception as exc:
                note = str(exc) if isinstance(exc, (MapsUnavailable, RuntimeError)) else f"Google Maps: {short(exc)}"
                if not jobs and not stopped():
                    try:
                        found = search_openstreetmap(query, limit, on_place("openstreetmap"), stopped)
                        note += ". Used OpenStreetMap instead." if found else ". OpenStreetMap has none either."
                    except Exception as osm:
                        error = f"{note}. OpenStreetMap: {short(osm)}"
        failed = [j.exception() for j in jobs if j.exception()]
        if failed:
            note = f"{note} {len(failed)} companies could not be saved: {short(failed[0])}".strip()
        with store.db() as conn:
            if self._stop.is_set():  # the app closes: go on with this search at the next start
                conn.execute("UPDATE searches SET status = 'queued' WHERE id = ? AND status = 'running'", (sid,))
                return
            conn.execute("UPDATE searches SET status = ?, note = ? WHERE id = ? AND status = 'running'",
                         ("failed" if error else "completed", error or note, sid))
            added = conn.execute("SELECT added FROM searches WHERE id = ?", (sid,)).fetchone()[0]
        store.log_activity("problem" if error else "search", error or f"Search '{query}': {added} new leads")
        self.wake("mail")

    # --- email ---

    def mail_step(self) -> bool:
        settings = store.get_settings()
        if settings.get("autopilot_enabled") != "1":
            self.waiting = ""
            return False
        for lead in store.get_leads(status="new", has_email=True, limit=50):
            EmailSequencer.create_for_lead(lead["id"])
        if time.monotonic() < self._pause_until:
            return False
        if time.monotonic() >= self._next_reply_check:  # answers first, so a "stop" counts before the next email
            self._next_reply_check = time.monotonic() + REPLY_EVERY
            try:
                check_replies(settings)
            except Exception as exc:
                self._problem(f"The inbox could not be read: {short(exc)}")
                return False
        self.waiting = blocked_reason(settings, store.sent_stats())
        if not self.waiting:
            mail = store.next_due_email()
            if mail:
                result = deliver(mail["id"])
                if result.get("unavailable"):
                    self._problem(result["error"])
                    return False
            self.alert = ""
        return self._improve_one(settings)

    def _problem(self, message: str):
        if message != self.alert:
            store.log_activity("problem", message)
        self.alert = message
        self._pause_until = time.monotonic() + COOLDOWN

    def _improve_one(self, settings: Dict[str, str]) -> bool:
        """Let the local AI reword one waiting email. True if there may be more to do."""
        client = OllamaClient.from_settings(settings)
        if not client.status()["online"]:
            return False
        with store.db() as conn:
            row = conn.execute("SELECT * FROM emails WHERE status = 'queued' AND ai_checked = 0 "
                               "ORDER BY scheduled_at, id LIMIT 1").fetchone()
        if not row:
            return False
        greeting, middle, ending = split_body(row["body"])
        better = client.improve_middle(middle, store.get_lead(row["lead_id"]))
        body = f"{greeting}\n\n{better}\n\n{ending}" if better else row["body"]
        with store.db() as conn:
            conn.execute("UPDATE emails SET body = ?, ai_checked = 1 WHERE id = ? AND status = 'queued'", (body, row["id"]))
        return True


autopilot = Autopilot()


def status() -> Dict[str, Any]:
    """Everything the top bar and the dashboard show."""
    from app.email_engine import mail_method
    settings, stats = store.get_settings(), store.sent_stats()
    with store.db() as conn:
        total, hot = conn.execute("SELECT COUNT(*), COALESCE(SUM(status = 'replied'), 0) FROM leads").fetchone()
        demos = conn.execute("SELECT COUNT(*) FROM demos WHERE status = 'scheduled'").fetchone()[0]
    return {
        "autopilot": settings.get("autopilot_enabled") == "1", "alert": autopilot.alert, "waiting": autopilot.waiting,
        "mail": mail_method(settings), "sent_today": stats["today"], "daily_cap": daily_cap(settings, stats["first"]),
        "total_prospects": total, "hot_replies": hot, "scheduled_demos": demos,
    }
