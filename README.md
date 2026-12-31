# Skyway - B2B Sales Autopilot

Finds companies, writes to them by email, follows up and stops when they answer. It runs on your own computer; all data stays in the `data/` folder.

## Start

You need Python 3.10 or newer.

- **Windows:** double-click `run.bat`
- **Mac or Linux:** run `./run.sh`

The first start installs everything. Then open http://127.0.0.1:8000.

## Set up once

1. **Settings > Sender Profile:** your name, company and email.
2. Choose how to send:
   - **Microsoft 365:** press *Connect M365 Session* and sign in to Outlook in the window that opens.
   - **SMTP:** for Gmail use `smtp.gmail.com`, port `587`, an [app password](https://myaccount.google.com/apppasswords), and `imap.gmail.com` for replies.
3. Optional: install [Ollama](https://ollama.com) and run `ollama pull qwen2.5:1.5b`. It rewords each email for the company. Without it, Skyway uses its templates.

## Use it

1. **Find Leads:** search for `Chartered Accountant in Madurai`, or import a CSV file. Skyway reads Google Maps, looks for email addresses on the companies' websites and scores each lead. If Google Maps gives nothing, it uses OpenStreetMap.
2. **Leads:** open a company, read its four emails, send one now, or download a PDF brief.
3. Press **Autopilot** at the top. It writes to every new lead that has an email address: at once, then after 3, 7 and 12 days.
4. **Email Queue** shows what goes out next and what failed. **Demos** makes calendar invites.

Emails go out only within your business hours, daily limit and pause between emails. When someone answers, asks to stop, or the address does not exist, the follow-ups stop. Replies are read only with Microsoft 365 or an IMAP server.

## For developers

```bash
pip install -r requirements-dev.txt
python -m pytest
```

| Path | What it does |
| --- | --- |
| `app/main.py` | Pages and API |
| `app/autopilot.py` | Background work: searches, sending, replies |
| `app/email_engine.py` | SMTP, IMAP, Outlook on the web, limits, reply detection |
| `app/email_sequencer.py` | The four emails and the offers |
| `app/scrapers/` | Google Maps, OpenStreetMap, company websites |
| `app/database.py` | SQLite storage |

Skyway has no login and answers only to this computer. Do not put it on a public server.
