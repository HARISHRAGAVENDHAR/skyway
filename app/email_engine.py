"""Sends email by SMTP or through a signed-in Outlook on the web, and reads the inbox for replies."""
import email
import email.policy
import imaplib
import os
import re
import smtplib
import ssl
import threading
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from app import database as store
from app.browser import launch
from app.email_sequencer import OPT_OUT

OUTLOOK = "https://outlook.office.com/mail/"
LOGIN_HOSTS = ("login.microsoftonline.com", "login.live.com", "login.microsoft.com")
SMTP_TIMEOUT = 20


class MailUnavailable(Exception):
    """The connection or the setup is the problem. Nothing was sent, so the email stays in the queue."""


class MailFailed(Exception):
    """This one email failed, or nobody can tell whether it went out."""


# --- limits ----------------------------------------------------------------

def to_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def daily_cap(settings: Dict[str, str], first_sent: Optional[str] = None) -> int:
    """Today's limit. With warm-up it starts at 10 and grows by 5 a day."""
    cap = to_int(settings.get("daily_send_cap"), 50)
    if settings.get("warmup_ramp") != "1":
        return cap
    days = (datetime.now().date() - datetime.fromisoformat(first_sent).date()).days if first_sent else 0
    return min(cap, 10 + 5 * days)


def blocked_reason(settings: Dict[str, str], stats: Dict[str, Any], now: Optional[datetime] = None) -> str:
    """Why no automatic email may go out right now, or ''."""
    now = now or datetime.now()
    start, end = settings.get("business_hours_start") or "09:00", settings.get("business_hours_end") or "17:00"
    if not start <= now.strftime("%H:%M") < end:
        return f"Outside business hours ({start} to {end})"
    if stats["today"] >= daily_cap(settings, stats["first"]):
        return "Daily limit reached"
    wait = to_int(settings.get("send_interval_secs"), 300)
    if stats["last"] and (now - datetime.fromisoformat(stats["last"])).total_seconds() < wait:
        return "Waiting between two emails"
    return ""


def profile_dir(settings: Dict[str, str]) -> str:
    return settings.get("chrome_profile_path") or os.path.join(os.path.dirname(store.DB_PATH), "m365_profile")


def mail_method(settings: Dict[str, str]) -> str:
    """'m365', 'smtp' or '' when no way to send is set up."""
    if settings.get("m365_connected") == "1":
        return "m365"
    if settings.get("sender_email") and settings.get("smtp_password") and settings.get("smtp_host"):
        return "smtp"
    return ""


def send_email(settings: Dict[str, str], to: str, subject: str, body: str):
    """Send one email, or raise MailUnavailable or MailFailed."""
    if not settings.get("sender_name"):
        raise MailUnavailable("Add your name under Settings, Sender Profile.")
    method = mail_method(settings)
    if method == "smtp":
        _send_smtp(settings, to, subject, body)
    elif method == "m365":
        M365Session(settings).send(to, subject, body)
    else:
        raise MailUnavailable("No mail account yet. Connect Microsoft 365 or add an SMTP server under Settings.")


# --- SMTP and IMAP -----------------------------------------------------------

def _send_smtp(settings: Dict[str, str], to: str, subject: str, body: str):
    sender = settings["sender_email"]
    message = EmailMessage()
    message["From"] = formataddr((settings["sender_name"], sender))
    message["To"] = to
    message["Subject"] = subject
    message["Message-ID"] = make_msgid(domain=sender.rpartition("@")[2])
    message.set_content(body)
    host, port = settings["smtp_host"], to_int(settings.get("smtp_port"), 587)
    context = ssl.create_default_context()
    try:
        if port == 465:
            smtp = smtplib.SMTP_SSL(host, port, timeout=SMTP_TIMEOUT, context=context)
        else:
            smtp = smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT)
            smtp.starttls(context=context)
        smtp.login(sender, settings["smtp_password"])
    except smtplib.SMTPAuthenticationError as exc:
        raise MailUnavailable(f"{host} did not accept the email address or password.") from exc
    except (OSError, smtplib.SMTPException) as exc:
        raise MailUnavailable(f"No connection to {host}:{port} ({exc})") from exc
    try:
        smtp.send_message(message)
    except smtplib.SMTPRecipientsRefused as exc:
        raise MailFailed(f"{to} was refused by the mail server") from exc
    except smtplib.SMTPResponseException as exc:
        raise MailFailed(f"The mail server refused this email ({exc.smtp_code})") from exc
    except (OSError, smtplib.SMTPException) as exc:
        raise MailFailed("The connection broke while sending. Check your Sent folder before you retry.") from exc
    finally:
        smtp.close()


def _plain_text(message) -> str:
    part = message.get_body(preferencelist=("plain", "html"))
    if part is None:  # delivery reports have no body of their own
        return "\n".join(str(p.get_payload()) for p in message.walk() if not p.is_multipart())
    try:
        text = part.get_content()
    except (LookupError, ValueError):
        return ""
    return re.sub(r"<[^>]+>", " ", text) if part.get_content_type() == "text/html" else text


def read_imap(settings: Dict[str, str]) -> List[Dict[str, str]]:
    """New inbox messages since the last look. The inbox is opened read-only, so nothing is marked as read."""
    context = ssl.create_default_context()
    with imaplib.IMAP4_SSL(settings["imap_host"], 993, ssl_context=context, timeout=SMTP_TIMEOUT) as box:
        box.login(settings["sender_email"], settings["smtp_password"])
        box.select("INBOX", readonly=True)
        validity = (box.response("UIDVALIDITY")[1] or [b""])[0] or b""
        mark = f"{settings['sender_email']}|{validity.decode()}"
        known = settings.get("imap_mark") == mark
        last = to_int(settings.get("imap_last_uid"), 0) if known else 0
        # Fixed English month names: IMAP does not know the computer's language.
        since = datetime.now() - timedelta(days=3)
        month = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()[since.month - 1]
        query = f"UID {last + 1}:*" if last else f"SINCE {since.day:02d}-{month}-{since.year}"
        uids = [int(u) for u in (box.uid("SEARCH", None, query)[1][0] or b"").split()]
        found = []
        for uid in sorted(u for u in uids if u > last)[:100]:
            data = box.uid("FETCH", str(uid), "(BODY.PEEK[])")[1]
            raw = next((d[1] for d in data or [] if isinstance(d, tuple)), None)
            last = uid
            if raw:
                message = email.message_from_bytes(raw, policy=email.policy.default)
                found.append({"from": parseaddr(str(message.get("From", "")))[1].lower(),
                              "subject": str(message.get("Subject", "")), "body": _plain_text(message)[:20000]})
    store.set_settings({"imap_mark": mark, "imap_last_uid": last})
    return found


# --- Outlook on the web --------------------------------------------------------

class M365Session:
    """A browser profile in which the user signed in to Outlook once. No administrator rights are needed."""

    lock = threading.Lock()  # a profile can be open only once

    def __init__(self, settings: Dict[str, str]):
        self.profile = profile_dir(settings)

    def connect_in_background(self) -> str:
        """Open Outlook in a visible window for the login. Returns a problem, or ''."""
        if not self.lock.acquire(blocking=False):
            return "The Outlook browser is busy. Try again in a minute."
        threading.Thread(target=self._login, daemon=True, name="m365-login").start()
        return ""

    def _login(self):
        from playwright.sync_api import sync_playwright
        try:
            os.makedirs(self.profile, exist_ok=True)
            with sync_playwright() as p:
                context = launch(p, self.profile, headless=False)
                page = context.pages[0] if context.pages else context.new_page()
                page.goto(OUTLOOK, wait_until="domcontentloaded", timeout=60000)
                # The mailbox shows a list of folders; the login pages and the advertising page do not.
                page.wait_for_selector('[role="tree"], [role="option"]', timeout=600000)
                page.wait_for_timeout(3000)
                context.close()
            store.set_settings({"m365_connected": "1"})
            store.log_activity("mail", "Microsoft 365 is connected")
        except Exception as exc:
            store.log_activity("problem", f"Microsoft 365 was not connected: {short(exc)}")
        finally:
            self.lock.release()

    def _open(self, playwright, url: str):
        context = launch(playwright, self.profile)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3000)
            if any(h in page.url for h in LOGIN_HOSTS):
                store.set_settings({"m365_connected": "0"})
                raise MailUnavailable("The Microsoft 365 login has expired. Connect it again under Settings.")
            return context, page
        except BaseException:
            context.close()
            raise

    def send(self, to: str, subject: str, body: str):
        from playwright.sync_api import sync_playwright
        url = f"{OUTLOOK}deeplink/compose?to={quote(to)}&subject={quote(subject)}&body={quote(body)}"
        clicked = False
        with self.lock:
            try:
                with sync_playwright() as p:
                    context, page = self._open(p, url)
                    try:
                        button = page.locator('button[aria-label="Send"], button[title^="Send"]').first
                        button.wait_for(state="visible", timeout=30000)
                        clicked = True
                        button.click(timeout=10000)
                        button.wait_for(state="hidden", timeout=20000)  # the message closes once Outlook took it
                        page.wait_for_timeout(3000)
                    finally:
                        context.close()
            except MailUnavailable:
                raise
            except Exception as exc:
                if clicked:
                    raise MailFailed("Outlook did not confirm this email. Check your Sent folder before you retry.") from exc
                raise MailUnavailable(f"Outlook did not open: {short(exc)}") from exc

    def read_inbox(self) -> List[Dict[str, str]]:
        """The newest rows of the inbox, as Outlook describes them."""
        from playwright.sync_api import sync_playwright
        with self.lock, sync_playwright() as p:
            context, page = self._open(p, f"{OUTLOOK}inbox")
            try:
                page.wait_for_selector('[role="option"]', timeout=20000)
                rows = page.eval_on_selector_all(
                    '[role="option"]', "els => els.slice(0, 40).map(e => e.getAttribute('aria-label') || e.innerText)")
            finally:
                context.close()
        return [{"from": "", "subject": "", "body": row} for row in rows if row]


def short(exc: Exception) -> str:
    """First line of an error, without the email that Playwright puts into addresses."""
    lines = str(exc).strip().splitlines()
    return re.sub(r"https?://\S+", "", lines[0] if lines else type(exc).__name__)[:160]


# --- replies ---------------------------------------------------------------

class BounceReplyHandler:
    """Decides what an incoming message means and updates the lead."""

    BOUNCE = ("undeliverable", "delivery has failed", "delivery failed", "delivery status notification (failure)", "invalid user", "user unknown",
              "no such user", "address not found", "mailbox unavailable", "couldn't be delivered", "could not be delivered",
              "wasn't delivered", "550 5.", "550-5.")
    TEMPORARY = ("mailbox full", "over quota", "temporary failure", "will retry", "try again later", "delivery is delayed", "(delay)")
    AUTO = ("out of office", "out of the office", "automatic reply", "auto-reply", "autoreply", "on vacation", "on leave", "away from the office")
    RECEIPT = ("this is an automated", "auto-generated", "we have received your", "ticket number", "do not reply to this")
    NEGATIVE = re.compile(r"\bstop\b|unsubscribe|remove (?:me|us)|not interested|no,? thank|no need|not required"
                          r"|(?:don't|do not) (?:contact|email|mail|write)")
    POSITIVE = re.compile(r"\binterested\b|\byes\b|\bdemo\b|\bcall\b|\bmeeting\b|more (?:info|details)|\bprice|\bquot|\bcost\b|\bschedule\b")
    # From here on the message quotes our own email.
    QUOTE = re.compile(r"^>.*|^-{2,} ?original message|^on .{5,200}wrote:|^from: .+", re.I | re.M | re.S)

    @classmethod
    def own_words(cls, body: str) -> str:
        return cls.QUOTE.split(body.replace("\r\n", "\n").replace("\u2019", "'"), maxsplit=1)[0]

    @classmethod
    def is_bounce_email(cls, subject: str, body: str) -> Optional[str]:
        text = f"{subject} {body}".lower().replace("\u2019", "'")
        if any(k in text for k in cls.TEMPORARY):
            return "temporary"
        return "permanent" if any(k in text for k in cls.BOUNCE) else None

    @classmethod
    def is_auto_response(cls, subject: str, body: str) -> bool:
        return any(k in f"{subject} {body}".lower() for k in cls.AUTO)

    @classmethod
    def is_real_reply(cls, subject: str, body: str) -> Optional[str]:
        """'positive', 'negative' or 'neutral' for a person's answer, None for an automatic one."""
        # Our own "reply stop" line, quoted without a marker, is not their answer.
        text = " ".join(cls.own_words(body).split()).lower().replace(OPT_OUT.lower(), " ")
        if any(k in f"{subject} {text}".lower() for k in cls.AUTO + cls.RECEIPT):
            return None
        if cls.NEGATIVE.search(text):
            return "negative"
        return "positive" if cls.POSITIVE.search(text) else "neutral"

    @classmethod
    def process(cls, messages: List[Dict[str, str]]) -> int:
        """Match messages to leads that were written to. Returns how many changed something."""
        with store.db() as conn:
            leads = [dict(r) for r in conn.execute(
                """SELECT * FROM leads WHERE COALESCE(email, '') != '' AND status IN ('contacted', 'replied')
                   AND id IN (SELECT lead_id FROM emails WHERE status = 'sent')""")]
            subjects: Dict[int, List[str]] = {}
            for r in conn.execute("SELECT lead_id, subject FROM emails WHERE status = 'sent'"):
                subjects.setdefault(r["lead_id"], []).append(r["subject"])
        by_email = {l["email"].lower(): l for l in leads}
        changed = 0
        for m in messages:
            text = f"{m['subject']} {m['body']}"
            low = text.lower()
            system_mail = m["from"].startswith(("mailer-daemon", "postmaster", "microsoftexchange"))
            if m["from"] and not system_mail:
                lead = by_email.get(m["from"]) or next(  # a colleague may answer from another address
                    (l for l in leads if any(s.lower() in m["subject"].lower() for s in subjects.get(l["id"], []))), None)
            else:  # a delivery report, or an Outlook row, which names no sender address
                lead = next((l for a, l in by_email.items() if re.search(rf"(?<![\w.+-]){re.escape(a)}(?![\w-])", low)), None)
                lead = lead or next((l for l in leads if any(s.lower() in low for s in subjects.get(l["id"], []))), None)
            if lead and cls._apply(lead, m, system_mail, subjects.get(lead["id"], [])):
                changed += 1
        return changed

    @classmethod
    def _apply(cls, lead: Dict[str, Any], m: Dict[str, str], system_mail: bool, subjects: List[str]) -> bool:
        name, body, subject = lead["company_name"], m["body"], m["subject"]
        if not m["from"]:  # Outlook row: our own subject must not count as their words
            for own in subjects:
                body = re.sub(re.escape(own), " ", body, flags=re.I)
        snippet = " ".join(cls.own_words(body).split())[:300]
        if snippet and snippet == lead["last_reply"]:
            return False  # Outlook shows the same row again
        bounce = cls.is_bounce_email(subject, body) if system_mail or not m["from"] else None
        if bounce == "temporary":
            return False
        if bounce:
            store.cancel_followups(lead["id"], "bounced")
            store.update_lead(lead["id"], last_reply=snippet, reply_kind="bounce")
            with store.db() as conn:
                conn.execute("UPDATE email_logs SET bounce = 1 WHERE lead_id = ?", (lead["id"],))
            store.log_activity("bounce", f"{name}: the address does not exist, follow-ups stopped")
            return True
        kind = cls.is_real_reply(subject, body)
        if kind is None:
            store.update_lead(lead["id"], last_reply=snippet)
            if cls.is_auto_response(subject, body):
                store.delay_followups(lead["id"], 3)
                store.log_activity("reply", f"{name} is out of office, follow-ups wait 3 more days")
            return True
        store.cancel_followups(lead["id"], "stopped" if kind == "negative" else "replied")
        store.update_lead(lead["id"], last_reply=snippet, reply_kind=kind)
        with store.db() as conn:
            conn.execute("UPDATE email_logs SET reply_status = ? WHERE lead_id = ?", (kind, lead["id"]))
        store.log_activity("reply", f"{name} asked to stop, follow-ups stopped" if kind == "negative"
                           else f"{name} replied, follow-ups stopped")
        return True


def check_replies(settings: Dict[str, str]) -> int:
    method = mail_method(settings)
    if method == "m365":
        return BounceReplyHandler.process(M365Session(settings).read_inbox())
    if method == "smtp" and settings.get("imap_host"):
        return BounceReplyHandler.process(read_imap(settings))
    return 0
