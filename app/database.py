import sqlite3
import os
from datetime import datetime
from typing import List, Optional, Dict, Any

# Database path relative to project root
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DB_PATH = os.path.join(PROJECT_ROOT, "test_leads.db") if "test" in os.path.basename(__file__) else os.path.join(PROJECT_ROOT, "leads.db")

def get_db():
    """Get SQLite connection with WAL mode."""
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    """Initialize the database with required tables."""
    conn = get_db()
    cur = conn.cursor()
    
    # Leads table
    cur.execute("""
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
        )
    """)
    
    # Email logs table
    cur.execute("""
        CREATE TABLE IF NOT EXISTS email_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lead_id INTEGER,
            step_number INTEGER,
            status TEXT,
            sent_at TIMESTAMP,
            reply_status TEXT DEFAULT 'none',
            bounce INTEGER DEFAULT 0,
            FOREIGN KEY (lead_id) REFERENCES leads(id)
        )
    """)
    
    # Settings table
    cur.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    
    # Create indexes for performance
    cur.execute("CREATE INDEX IF NOT EXISTS idx_leads_status ON leads(status)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_leads_qualification ON leads(qualification_score)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_leads_city ON leads(city)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_leads_email ON leads(email)")
    
    conn.commit()
    conn.close()

# Initialize on import
init_db()

def add_lead(company_name: str, industry_profession: Optional[str] = None, 
             city: Optional[str] = None, email: Optional[str] = None,
             phone: Optional[str] = None, website: Optional[str] = None,
             source: str = "scraper") -> int:
    """Add a new lead and return its ID."""
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO leads (company_name, industry_profession, city, email, phone, website, source, status) VALUES (?, ?, ?, ?, ?, ?, ?, 'new')",
        (company_name, industry_profession, city, email, phone, website, source)
    )
    lead_id = cur.lastrowid
    conn.commit()
    conn.close()
    return lead_id

def get_leads(
    status: Optional[str] = None,
    min_score: Optional[int] = None,
    city: Optional[str] = None,
    limit: int = 100
) -> List[Dict[str, Any]]:
    """Get leads with optional filtering."""
    conn = get_db()
    cur = conn.cursor()
    query = "SELECT * FROM leads WHERE 1=1"
    params = []
    
    if status:
        query += " AND status = ?"
        params.append(status)
    if min_score is not None:
        query += " AND qualification_score >= ?"
        params.append(min_score)
    if city:
        query += " AND city = ?"
        params.append(city)
    
    query += " ORDER BY qualification_score DESC, created_at DESC LIMIT ?"
    params.append(limit)
    
    cur.execute(query, params)
    rows = cur.fetchall()
    conn.close()
    return [dict(row) for row in rows]

def update_lead(
    lead_id: int,
    **kwargs
) -> bool:
    """Update lead fields."""
    conn = get_db()
    cur = conn.cursor()
    set_clause = ", ".join([f"{k} = ?" for k in kwargs.keys()])
    values = list(kwargs.values()) + [lead_id]
    query = f"UPDATE leads SET {set_clause} WHERE id = ?"
    cur.execute(query, values)
    conn.commit()
    rows_affected = cur.rowcount
    conn.close()
    return rows_affected > 0

def deduplicate_leads(company_name: str = None, email: str = None) -> int:
    """Deduplicate leads by email or company_name + city. Returns count of removed duplicates."""
    conn = get_db()
    cur = conn.cursor()
    
    if email:
        # Delete duplicates by email, keep the one with highest score
        cur.execute("""
            DELETE FROM leads 
            WHERE id NOT IN (
                SELECT MIN(id) 
                FROM leads 
                WHERE email = ? 
                GROUP BY email
            )
            AND email = ?
        """, (email, email))
    elif company_name and city:
        # Delete duplicates by company_name + city
        cur.execute("""
            DELETE FROM leads 
            WHERE id NOT IN (
                SELECT MIN(id) 
                FROM leads 
                WHERE company_name = ? AND city = ?
                GROUP BY company_name, city
            )
            AND company_name = ? AND city = ?
        """, (company_name, city, company_name, city))
    else:
        conn.close()
        return 0
    
    conn.commit()
    removed = cur.rowcount
    conn.close()
    return removed

def get_lead(lead_id: int) -> Optional[Dict[str, Any]]:
    """Get a single lead by ID."""
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM leads WHERE id = ?", (lead_id,))
    row = cur.fetchone()
    conn.close()
    return dict(row) if row else None

def increment_send_counter(lead_id: int) -> bool:
    """Increment the send counter for a lead."""
    conn = get_db()
    cur = conn.cursor()
    cur.execute("UPDATE leads SET updated_at = CURRENT_TIMESTAMP WHERE id = ?", (lead_id,))
    conn.commit()
    conn.close()
    return True

def set_lead_status(lead_id: int, status: str) -> bool:
    """Set lead status."""
    conn = get_db()
    cur = conn.cursor()
    cur.execute("UPDATE leads SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (status, lead_id))
    conn.commit()
    rows_affected = cur.rowcount
    conn.close()
    return rows_affected > 0

def update_qualification_score(lead_id: int, score: int) -> bool:
    """Update qualification score."""
    conn = get_db()
    cur = conn.cursor()
    cur.execute("UPDATE leads SET qualification_score = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (score, lead_id))
    conn.commit()
    rows_affected = cur.rowcount
    conn.close()
    return rows_affected > 0

def get_settings(key: Optional[str] = None) -> Dict[str, Any]:
    """Get settings. If key specified, return single value; otherwise all settings."""
    conn = get_db()
    cur = conn.cursor()
    if key:
        cur.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = cur.fetchone()
        conn.close()
        return {"key": key, "value": row[0] if row else None}
    else:
        cur.execute("SELECT key, value FROM settings")
        rows = cur.fetchall()
        conn.close()
        return {row[0]: row[1] for row in rows}


def set_settings(settings_dict: Dict[str, str]):
    """Set multiple settings at once."""
    conn = get_db()
    cur = conn.cursor()
    for key, value in settings_dict.items():
        cur.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = ?",
            (key, value, value),
        )
    conn.commit()
    conn.close()