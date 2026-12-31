"""SQLite storage. Every function opens its own short-lived connection, so it is safe from any thread."""
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("SKYWAY_DATA_DIR") or os.path.join(PROJECT_ROOT, "data")
DB_PATH = os.path.join(DATA_DIR, "leads.db")
# Earlier versions stored the database one folder above the project.
LEGACY_DB_PATH = os.path.join(os.path.dirname(PROJECT_ROOT), "leads.db")

STEP_DAYS = {1: 0, 2: 3, 3: 7, 4: 12}

LEAD_COLUMNS = {
    "company_name", "industry_profession", "city", "email", "phone", "website", "source",
    "qualification_score", "status", "contact_name", "product_track", "tech_stack",
    "reply_kind", "last_reply",
}
# Columns added after the first version; created on databases that lack them.
ADDED_LEAD_COLUMNS = ("contact_name", "product_track", "tech_stack", "reply_kind", "last_reply")

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_name TEXT NOT NULL,
    industry_profession TEXT,
    city TEXT,
    email TEXT,
    phone TEXT,
    website TEXT,
    source TEXT DEFAULT 'scraper',
    qualification_score INTEGER DEFAULT 0,
    status TEXT DEFAULT 'new',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS email_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id INTEGER,
    step_number INTEGER,
    status TEXT,
    sent_at TIMESTAMP,
    reply_status TEXT DEFAULT 'none',
    bounce INTEGER DEFAULT 0,
    FOREIGN KEY (lead_id) REFERENCES leads(id)
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS emails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id INTEGER NOT NULL REFERENCES leads(id),
    step INTEGER NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    scheduled_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    sent_at TEXT,
    error TEXT DEFAULT '',
    ai_checked INTEGER DEFAULT 0,
    UNIQUE (lead_id, step)
);
CREATE TABLE IF NOT EXISTS searches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    query TEXT NOT NULL,
    max_results INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    found INTEGER DEFAULT 0,
    added INTEGER DEFAULT 0,
    note TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS demos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id INTEGER NOT NULL REFERENCES leads(id),
    starts_at TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'scheduled'
);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_leads_status ON leads(status);
CREATE INDEX IF NOT EXISTS idx_leads_qualification ON leads(qualification_score);
CREATE INDEX IF NOT EXISTS idx_leads_city ON leads(city);
CREATE INDEX IF NOT EXISTS idx_leads_email ON leads(email);
CREATE INDEX IF NOT EXISTS idx_leads_name ON leads(LOWER(company_name));
CREATE INDEX IF NOT EXISTS idx_leads_email_low ON leads(LOWER(email));
CREATE INDEX IF NOT EXISTS idx_emails_due ON emails(status, scheduled_at);
CREATE INDEX IF NOT EXISTS idx_logs_sent ON email_logs(sent_at);
"""


def now_str(moment: Optional[datetime] = None) -> str:
    """Local time in the one format used for every time this app compares."""
    return (moment or datetime.now()).strftime("%Y-%m-%d %H:%M:%S")


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def db():
    """Connection that commits on success, rolls back on error and always closes."""
    conn = get_db()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db():
    """Create missing tables and columns. Existing data is kept."""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    with db() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        have = {r["name"] for r in conn.execute("PRAGMA table_info(leads)")}
        for column in ADDED_LEAD_COLUMNS:
            if column not in have:
                conn.execute(f"ALTER TABLE leads ADD COLUMN {column} TEXT DEFAULT ''")


def adopt_legacy_db():
    """Copy the database of an earlier version into data/ once. The old file stays where it is."""
    if "SKYWAY_DATA_DIR" in os.environ or os.path.exists(DB_PATH) or not os.path.exists(LEGACY_DB_PATH):
        return
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    try:
        source = sqlite3.connect(LEGACY_DB_PATH)
        target = sqlite3.connect(DB_PATH)
        try:
            source.execute("SELECT company_name FROM leads LIMIT 1")
            source.backup(target)
        finally:
            source.close()
            target.close()
    except sqlite3.Error:
        os.path.exists(DB_PATH) and os.remove(DB_PATH)  # not one of ours: start empty


# --- leads ---------------------------------------------------------------

def add_lead(company_name: str, industry_profession: Optional[str] = None, city: Optional[str] = None,
             email: Optional[str] = None, phone: Optional[str] = None, website: Optional[str] = None,
             source: str = "scraper", **extra) -> int:
    """Insert a lead and return its id."""
    values = {"company_name": company_name, "industry_profession": industry_profession, "city": city,
              "email": email, "phone": phone, "website": website, "source": source, "status": "new", **extra}
    _check_columns(values)
    with db() as conn:
        return conn.execute(
            f"INSERT INTO leads ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
            list(values.values()),
        ).lastrowid


def _check_columns(names: Iterable[str]):
    unknown = set(names) - LEAD_COLUMNS
    if unknown:
        raise ValueError(f"Unknown lead fields: {', '.join(sorted(unknown))}")


def _lead_filter(status, min_score, city, q, has_email):
    where, params = ["1=1"], []
    if status:
        where.append("status = ?")
        params.append(status)
    if min_score is not None:
        where.append("qualification_score >= ?")
        params.append(min_score)
    if city:
        where.append("city = ?")
        params.append(city)
    if has_email:
        where.append("COALESCE(email, '') != ''")
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where.append("(company_name LIKE ? ESCAPE '\\' OR email LIKE ? ESCAPE '\\' OR city LIKE ? ESCAPE '\\')")
        params += [like] * 3
    return " AND ".join(where), params


def get_leads(status: Optional[str] = None, min_score: Optional[int] = None, city: Optional[str] = None,
              limit: int = 100, offset: int = 0, q: str = "", has_email: bool = False) -> List[Dict[str, Any]]:
    where, params = _lead_filter(status, min_score, city, q, has_email)
    with db() as conn:
        rows = conn.execute(
            f"SELECT * FROM leads WHERE {where} ORDER BY qualification_score DESC, id DESC LIMIT ? OFFSET ?",
            params + [limit, offset],
        ).fetchall()
    return [dict(r) for r in rows]


def count_leads(status: Optional[str] = None, min_score: Optional[int] = None, city: Optional[str] = None,
                q: str = "", has_email: bool = False) -> int:
    where, params = _lead_filter(status, min_score, city, q, has_email)
    with db() as conn:
        return conn.execute(f"SELECT COUNT(*) FROM leads WHERE {where}", params).fetchone()[0]


def get_lead(lead_id: int) -> Optional[Dict[str, Any]]:
    with db() as conn:
        row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
    return dict(row) if row else None


def update_lead(lead_id: int, **kwargs) -> bool:
    if not kwargs:
        return False
    _check_columns(kwargs)
    with db() as conn:
        return conn.execute(
            f"UPDATE leads SET {', '.join(f'{k} = ?' for k in kwargs)}, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            list(kwargs.values()) + [lead_id],
        ).rowcount > 0


def set_lead_status(lead_id: int, status: str) -> bool:
    return update_lead(lead_id, status=status)


def update_qualification_score(lead_id: int, score: int) -> bool:
    return update_lead(lead_id, qualification_score=score)


def find_duplicate(company_name: str = "", city: str = "", email: str = "") -> Optional[int]:
    """Id of a lead with the same email, or the same company in the same city."""
    with db() as conn:
        if email:
            row = conn.execute("SELECT id FROM leads WHERE LOWER(email) = ?", (email.strip().lower(),)).fetchone()
            if row:
                return row[0]
        if company_name:
            row = conn.execute(
                "SELECT id FROM leads WHERE LOWER(company_name) = ? AND LOWER(COALESCE(city, '')) = ?",
                (company_name.strip().lower(), (city or "").strip().lower()),
            ).fetchone()
            if row:
                return row[0]
    return None


def deduplicate_leads(company_name: Optional[str] = None, email: Optional[str] = None,
                      city: Optional[str] = None) -> int:
    """Remove copies of one lead that was never written to, keeping the oldest. Returns how many went."""
    if email:
        match, params = "email = ?", [email]
    elif company_name and city:
        match, params = "company_name = ? AND city = ?", [company_name, city]
    else:
        return 0
    with db() as conn:
        return conn.execute(
            f"DELETE FROM leads WHERE {match} AND id != (SELECT MIN(id) FROM leads WHERE {match}) "
            "AND id NOT IN (SELECT lead_id FROM emails) AND id NOT IN (SELECT lead_id FROM demos)",
            params + params,
        ).rowcount


# --- emails --------------------------------------------------------------

def save_sequence(lead_id: int, sequence: Dict[int, Dict[str, str]], product_track: str) -> int:
    """Queue the emails of a new sequence. Steps that already exist are left alone."""
    start = datetime.now()
    added = 0
    with db() as conn:
        for step, mail in sequence.items():
            added += conn.execute(
                "INSERT OR IGNORE INTO emails (lead_id, step, subject, body, scheduled_at) VALUES (?, ?, ?, ?, ?)",
                (lead_id, step, mail["subject"], mail["body"], now_str(start + timedelta(days=STEP_DAYS[step]))),
            ).rowcount
        if added:
            conn.execute(
                "UPDATE leads SET status = 'sequenced', product_track = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND status = 'new'", (product_track, lead_id))
    return added


def get_emails(lead_id: int) -> List[Dict[str, Any]]:
    with db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM emails WHERE lead_id = ? ORDER BY step", (lead_id,))]


def get_email(email_id: int) -> Optional[Dict[str, Any]]:
    with db() as conn:
        row = conn.execute("SELECT * FROM emails WHERE id = ?", (email_id,)).fetchone()
    return dict(row) if row else None


def list_queue(limit: int = 200) -> List[Dict[str, Any]]:
    """Problems first, then what goes out next, then what was sent."""
    with db() as conn:
        rows = conn.execute(
            """SELECT e.*, l.company_name, l.email AS to_email FROM emails e JOIN leads l ON l.id = e.lead_id
               WHERE e.status != 'cancelled'
               ORDER BY CASE e.status WHEN 'sending' THEN 0 WHEN 'failed' THEN 1 WHEN 'queued' THEN 2 ELSE 3 END,
                        CASE WHEN e.status = 'sent' THEN NULL ELSE e.scheduled_at END, e.sent_at DESC LIMIT ?""",
            (limit,)).fetchall()
    return [dict(r) for r in rows]


# A step is due only when every earlier step of that lead went out.
DUE = """e.status = 'queued' AND e.scheduled_at <= ? AND l.status IN ('sequenced', 'contacted')
         AND COALESCE(l.email, '') != ''
         AND NOT EXISTS (SELECT 1 FROM emails p WHERE p.lead_id = e.lead_id AND p.step < e.step
                         AND p.status NOT IN ('sent', 'cancelled'))"""


def next_due_email() -> Optional[Dict[str, Any]]:
    with db() as conn:
        row = conn.execute(
            f"""SELECT e.*, l.email AS to_email, l.company_name FROM emails e JOIN leads l ON l.id = e.lead_id
                WHERE {DUE} ORDER BY e.step DESC, l.qualification_score DESC, e.scheduled_at LIMIT 1""",
            (now_str(),)).fetchone()
    return dict(row) if row else None


def queue_counts() -> Dict[str, int]:
    with db() as conn:
        by = dict(conn.execute("SELECT status, COUNT(*) FROM emails GROUP BY status").fetchall())
        ready = conn.execute(f"SELECT COUNT(*) FROM emails e JOIN leads l ON l.id = e.lead_id WHERE {DUE}",
                             (now_str(),)).fetchone()[0]
    return {"total": by.get("queued", 0), "ready": ready, "in_progress": by.get("sending", 0),
            "completed": by.get("sent", 0), "failed": by.get("failed", 0)}


def claim_email(email_id: int) -> bool:
    """Reserve one email for sending. Only one caller can win, so nothing goes out twice."""
    with db() as conn:
        return conn.execute("UPDATE emails SET status = 'sending', error = '' "
                            "WHERE id = ? AND status IN ('queued', 'failed')", (email_id,)).rowcount == 1


def finish_email(email_id: int, status: str, error: str = ""):
    """Give back a reserved email as 'queued' or 'failed'."""
    with db() as conn:
        conn.execute("UPDATE emails SET status = ?, error = ? WHERE id = ? AND status = 'sending'",
                     (status, error[:300], email_id))


def record_sent(email_id: int) -> bool:
    """Store a sent email, drop skipped earlier steps and space the later ones from today."""
    now = datetime.now()
    with db() as conn:
        mail = conn.execute("SELECT * FROM emails WHERE id = ?", (email_id,)).fetchone()
        if not mail or mail["status"] == "sent":
            return False
        lead_id, step = mail["lead_id"], mail["step"]
        conn.execute("UPDATE emails SET status = 'sent', sent_at = ?, error = '' WHERE id = ?", (now_str(now), email_id))
        conn.execute("INSERT INTO email_logs (lead_id, step_number, status, sent_at) VALUES (?, ?, 'sent', ?)",
                     (lead_id, step, now_str(now)))
        conn.execute("UPDATE emails SET status = 'cancelled' WHERE lead_id = ? AND step < ? AND status IN ('queued', 'failed')",
                     (lead_id, step))
        for later, days in STEP_DAYS.items():
            if later > step:
                conn.execute("UPDATE emails SET scheduled_at = ? WHERE lead_id = ? AND step = ? AND status = 'queued'",
                             (now_str(now + timedelta(days=days - STEP_DAYS[step])), lead_id, later))
        conn.execute("UPDATE leads SET status = 'contacted', updated_at = CURRENT_TIMESTAMP "
                     "WHERE id = ? AND status IN ('new', 'sequenced')", (lead_id,))
    return True


def recover_interrupted():
    """After a crash nobody knows whether these went out, so a person decides."""
    with db() as conn:
        conn.execute("UPDATE emails SET status = 'failed', error = ? WHERE status = 'sending'",
                     ("The app closed while sending. Check your Sent folder before you retry.",))
        conn.execute("UPDATE searches SET status = 'queued' WHERE status = 'running'")


def cancel_followups(lead_id: int, status: str) -> int:
    """Stop everything still planned for a lead and set its status."""
    with db() as conn:
        n = conn.execute("UPDATE emails SET status = 'cancelled' WHERE lead_id = ? AND status IN ('queued', 'failed')",
                         (lead_id,)).rowcount
        conn.execute("UPDATE leads SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (status, lead_id))
    return n


def reset_sequence(lead_id: int) -> bool:
    """Start a lead over. Refused for people who said no and for addresses that bounced."""
    with db() as conn:
        lead = conn.execute("SELECT status, reply_kind FROM leads WHERE id = ?", (lead_id,)).fetchone()
        busy = conn.execute("SELECT 1 FROM emails WHERE lead_id = ? AND status = 'sending'", (lead_id,)).fetchone()
        if not lead or busy or lead["status"] == "bounced" or lead["reply_kind"] == "negative":
            return False
        conn.execute("DELETE FROM emails WHERE lead_id = ?", (lead_id,))
        conn.execute("UPDATE leads SET status = 'new', reply_kind = '', last_reply = '', "
                     "updated_at = CURRENT_TIMESTAMP WHERE id = ?", (lead_id,))
    return True


def delay_followups(lead_id: int, days: int):
    with db() as conn:
        conn.execute("UPDATE emails SET scheduled_at = datetime(scheduled_at, ?) WHERE lead_id = ? AND status = 'queued'",
                     (f"+{int(days)} days", lead_id))


def sent_stats() -> Dict[str, Any]:
    """Counted from the log, so limits hold after a restart."""
    with db() as conn:
        today = conn.execute("SELECT COUNT(*) FROM email_logs WHERE status = 'sent' AND sent_at >= ?",
                             (datetime.now().strftime("%Y-%m-%d 00:00:00"),)).fetchone()[0]
        first, last = conn.execute("SELECT MIN(sent_at), MAX(sent_at) FROM email_logs WHERE status = 'sent'").fetchone()
    return {"today": today, "first": first, "last": last}


# --- activity and settings -------------------------------------------------

def log_activity(kind: str, message: str):
    with db() as conn:
        conn.execute("INSERT INTO activity (kind, message, created_at) VALUES (?, ?, ?)", (kind, message[:300], now_str()))


def recent_activity(limit: int = 15) -> List[Dict[str, Any]]:
    with db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM activity ORDER BY id DESC LIMIT ?", (limit,))]


def get_settings(key: Optional[str] = None) -> Dict[str, Any]:
    """All settings, or {"key", "value"} for one."""
    with db() as conn:
        if key:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return {"key": key, "value": row[0] if row else None}
        return dict(conn.execute("SELECT key, value FROM settings").fetchall())


def set_settings(settings_dict: Dict[str, Any]):
    with db() as conn:
        conn.executemany("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                         [(k, str(v)) for k, v in settings_dict.items()])


adopt_legacy_db()
init_db()
