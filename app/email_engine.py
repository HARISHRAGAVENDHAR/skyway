"""
M365 Outlook Web & SMTP Mail Engine
Handles Outlook session management, email sending, and bounce/reply detection.
"""
import asyncio
import json
import smtplib
import ssl
from datetime import datetime, time as dt_time
from email.message import EmailMessage
from typing import Dict, List, Optional, Any, Set

import aiohttp


class M365SessionManager:
    """Manages M365 Outlook session via web login."""
    
    OULTRAUTH_URL = "https://outlook.office.com/mail/"
    CHROME_PROFILE_DIR = None  # Will be configured by user
    
    def __init__(self, chrome_profile_path: Optional[str] = None):
        self.chrome_profile_path = chrome_profile_path
        self.session_token: Optional[str] = None
        self.logged_in: bool = False
        self.last_login_time: Optional[datetime] = None
        self.is_daemon: bool = False
        
    async def connect_via_chrome(self, headless: bool = False) -> bool:
        """
        1-click "Connect M365 Session" - opens Chrome to Outlook login.
        
        Opens https://outlook.office.com/mail/ in a persistent Chrome profile
        so the user logs in once (with MFA). The profile persists so subsequent
        runs don't require re-login.
        
        Returns:
            True if session appears connected, False otherwise
        """
        from playwright.async_api import async_playwright
        
        try:
            playwright = await async_playwright().start()
            browser = await playwright.chromium.launch(headless=headless)
            
            # Create or use persistent context
            if self.chrome_profile_path:
                context = await browser.new_context(
                    user_data_dir=self.chrome_profile_path
                )
            else:
                # Use default temporary profile
                import tempfile
                tmpdir = tempfile.mkdtemp()
                context = await browser.new_context(
                    user_data_dir=tmpdir
                )
            
            page = await context.new_page()
            
            # Navigate to Outlook login
            await page.goto(self.OULTRAUTH_URL, wait_until="networkidle")
            
            # Wait for user to login - this is the 1-click experience
            # The page will wait until the user manually logs in
            # We'll look for the "New Message" button or mail interface indicator
            print("📧 Opened M365 Outlook. Please log in with MFA...")
            print("   The session will be saved in the Chrome profile for future use.")
            
            # Wait for user to complete login - watch for mail interface
            # Look for common indicators that user is logged in
            try:
                # Wait for the mail app to load - this could be various selectors
                await page.wait_for_selector(
                    "[aria-label='New mail'], .mail-header, .message-compose",
                    timeout=60000,  # 1 minute timeout
                    state="visible"
                )
                self.logged_in = True
                self.last_login_time = datetime.now()
                print("✅ M365 Session connected successfully!")
                return True
            except Exception:
                # Timeout - user may still be logging in
                # Check if we're past the login page
                current_url = page.url
                if "login.microsoftonline.com" not in current_url and "signin" not in current_url:
                    # We're past the login page, user may be logged in
                    self.logged_in = True
                    self.last_login_time = datetime.now()
                    print("✅ M365 Session appears connected (past login page).")
                    return True
                
                print("⏳ Please complete MFA login and click Continue.")
                # Wait indefinitely for user action - in practice, would have
                # a different UX flow
                await page.wait_for_timeout(60000)
                
            finally:
                pass
                # Don't close the browser - keep it for future use
                # await browser.close()
                # await playwright.stop()
                
            return self.logged_in
            
        except Exception as e:
            print(f"❌ M365 Session connection error: {str(e)}")
            return False
    
    @property
    def is_authenticated(self) -> bool:
        """Check if M365 session is authenticated."""
        return self.logged_in


class SMPEngine:
    """SMTP email sending engine with M365 fallback."""
    
    # M365 SMTP settings
    OFFICE365_SMTP = {
        "host": "smtp.office365.com",
        "port": 587,
        "use_tls": True,
        "username": None,  # Set from configured sender profile
        "password": None,  # Set from configured sender profile
    }
    
    # Safety controls
    business_hours_start: time = dt_time(9, 0)  # 9:00 AM
    business_hours_end: time = dt_time(17, 0)  # 5:00 PM
    send_interval_secs: int = 300  # 5 minutes between emails
    daily_send_cap: int = 50  # Max emails per day
    warmup_ramp: bool = False  # Start slow and increase
    
    def __init__(self, sender_profile: Optional[Dict] = None):
        self.sender_profile = sender_profile or {}
        self.sent_today: int = 0
        self.last_send_time: Optional[datetime] = None
        self.domain_throttle: Dict[str, datetime] = {}  # domain -> last send time
        self.session: Optional[smtplib.SMTP] = None
        
    def configure_sender(self, profile: Dict[str, any]):
        """Configure sender profile with email and password."""
        self.sender_profile = {
            "email": profile.get("email", ""),
            "password": profile.get("password", ""),
            "name": profile.get("name", ""),
        }
        # Also update M365 SMTP settings if provided
        if profile.get("smtp_host"):
            self.OFFICE365_SMTP["host"] = profile["smtp_host"]
        if profile.get("smtp_port"):
            self.OFFICE365_SMTP["port"] = profile["smtp_port"]
    
    async def send_email(
        self,
        recipient: str,
        subject: str,
        body: str,
        html_body: Optional[str] = None,
        product_track: str = "",
        lead_id: int = None,
    ) -> Dict[str, any]:
        """
        Send an email via SMTP or M365.
        
        Args:
            recipient: Email address
            subject: Email subject
            body: Plain text body
            html_body: HTML body (optional)
            product_track: Product track for tailoring
            lead_id: Lead ID for tracking
            
        Returns:
            Send result dictionary
        """
        # Check safety controls
        if not self._check_safetyControls():
            return {
                "success": False,
                "error": "Safety control blocked send (outside business hours, daily cap, or throttling)",
                "sent": False,
            }
        
        try:
            # Try M365 SMTP first, then direct SMTP
            if self._is_m365_configured():
                result = await self._send_via_m365(
                    recipient, subject, body, html_body, lead_id
                )
            else:
                result = await self._send_via_smtp(
                    recipient, subject, body, html_body
                )
            
            if result.get("success"):
                self.sent_today += 1
                self.last_send_time = datetime.now()
                
                # Update lead tracking in DB
                if lead_id:
                    from app.database import update_lead, increment_send_counter
                    # Increment send counter
                    increment_send_counter(lead_id)
                
            return result
            
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "sent": False,
            }
    
    def _check_safetyControls(self) -> bool:
        """Check all safety controls before sending."""
        now = datetime.now()
        
        # Check business hours
        current_time = now.time()
        if current_time < self.business_hours_start or current_time >= self.business_hours_end:
            return False
        
        # Check daily send cap
        if self.sent_today >= self.daily_send_cap:
            return False
        
        # Check send interval
        if self.last_send_time:
            elapsed = (now - self.last_send_time).total_seconds()
            if elapsed < self.send_interval_secs:
                return False
        
        return True
    
    def _is_m365_configured(self) -> bool:
        """Check if M365 sender is configured."""
        return bool(
            self.sender_profile.get("email") and 
            "@microsoftonline.com" in self.sender_profile.get("email", "")
        )
    
    async def _send_via_m365(
        self,
        recipient: str,
        subject: str,
        body: str,
        html_body: Optional[str],
        lead_id: int = None,
    ) -> Dict[str, any]:
        """Send via M365 Graph API or Outlook.com."""
        # In a real implementation, this would use the Microsoft Graph API
        # or the authenticated session from the Chrome profile
        # For now, fall back to SMTP
        return await self._send_via_smtp(recipient, subject, body, html_body)
    
    async def _send_via_smtp(
        self,
        recipient: str,
        subject: str,
        body: str,
        html_body: Optional[str] = None,
    ) -> Dict[str, any]:
        """Send email via SMTP with STARTTLS."""
        if not self.sender_profile.get("email") or not self.sender_profile.get("password"):
            return {
                "success": False,
                "error": "SMTP sender profile not configured",
                "sent": False,
            }
        
        smtp_config = self.OFFICE365_SMTP
        
        message = EmailMessage()
        message["From"] = self.sender_profile["email"]
        message["To"] = recipient
        message["Subject"] = subject
        message.set_content(body)
        
        if html_body:
            message.add_alternative(html_body, subtype="html")
        
        try:
            async with aiohttp.ClientSession() as session:
                # Create SMTP connection
                ssl_context = ssl.create_default_context()
                
                # Connect to SMTP server
                smtp = smtplib.SMTP(smtp_config["host"], smtp_config["port"])
                smtp.set_debuglevel(0)
                smtp.starttls(context=ssl_context)
                smtp.login(self.sender_profile["email"], self.sender_profile["password"])
                
                # Send message
                smtp.send_message(message)
                smtp.quit()
                
                return {
                    "success": True,
                    "sent": True,
                    "method": "smtp",
                }
                
        except Exception as e:
            return {
                "success": False,
                "error": f"SMTP send error: {str(e)}",
                "sent": False,
            }
    
    def get_status(self) -> Dict[str, any]:
        """Get current engine status."""
        return {
            "sent_today": self.sent_today,
            "daily_cap": self.daily_send_cap,
            "business_hours": f"{self.business_hours_start.strftime('%H:%M')}-{self.business_hours_end.strftime('%H:%M')}",
            "last_send": self.last_send_time.iso() if self.last_send_time else None,
            "m365_connected": self._is_m365_configured(),
            "interval_secs": self.send_interval_secs,
        }


class BounceReplyHandler:
    """Handles bounce detection and reply processing for M365 inbox."""
    
    def __init__(self, m365_session: M365SessionManager):
        self.m365_session = m365_session
        self.keywords_bounce = {
            "permanent": ["invalid user", "user unknown", "no such user", "550 5.1.1",
                         "550 5.2.1", "550 5.3.1", "delivery failed", "mailbox unavailable"],
            "temporary": ["mailbox full", "over quota", "temporary failure", "try again later",
                         "421", "450", "451", "452"],
        }
        self.keywords_auto = {
            "ooo": ["out of office", "oof", "away", "on vacation", "unavailable"],
            "auto_ack": ["received this message", "auto-reply", "automatic reply"],
        }
        self.keywords_replies = {
            "positive": ["interested", "reply", "yes", "please contact", "send more info",
                        "schedule a call", "demo", "information"],
            "negative": ["not interested", "no thank you", "remove me", "unsubscribe"],
        }
    
    async def check_inbox_for_bounces_and_replies(
        self,
        since: Optional[datetime] = None,
    ) -> Dict[str, any]:
        """
        Check M365 inbox for bounces, auto-responses, and real replies.
        
        In a full implementation, this would use Microsoft Graph API to fetch
        recent emails from the authenticated inbox.
        
        For now, this is a framework that would integrate with:
        - Microsoft Graph API: GET /me/messages?$filter=receivedDateTime gt {since}
        - Or IMAP/POP3 access to the mailbox
        """
        result = {
            "bounces_detected": 0,
            "auto_responses": 0,
            "real_replies": 0,
            "leads_to_stop": [],  # Leads to stop follow-ups for
            "leads_to_engage": [],  # Leads with real replies to engage
        }
        
        # This would require Microsoft Graph API integration
        # or IMAP connection to the user's mailbox
        # The Chrome profile login enables Graph API auth tokens
        
        return result
    
    @classmethod
    def is_bounce_email(cls, subject: str, body: str) -> Optional[str]:
        """
        Determine if an email is a bounce.
        
        Returns:
            'permanent', 'temporary', or None
        """
        combined = (subject + " " + body).lower()
        
        for kw in cls.keywords_bounce["permanent"]:
            if kw in combined:
                return "permanent"
        
        for kw in cls.keywords_bounce["temporary"]:
            if kw in combined:
                return "temporary"
        
        return None
    
    @classmethod
    def is_auto_response(cls, subject: str, body: str) -> bool:
        """Check if email is an OOO or auto acknowledgment."""
        combined = (subject + " " + body).lower()
        
        for kw in cls.keywords_auto["ooo"]:
            if kw in combined:
                return True
        
        for kw in cls.keywords_auto["auto_ack"]:
            if kw in combined:
                return True
        
        return False
    
    @classmethod
    def is_real_reply(cls, subject: str, body: str) -> Optional[str]:
        """
        Check if email is a real reply (not auto).
        
        Returns:
            'positive', 'negative', or None
        """
        combined = (subject + " " + body).lower()
        
        # First check if it's an auto-response - if so, not a real reply
        auto_keywords = cls.keywords_auto["ooo"] + cls.keywords_auto["auto_ack"]
        for kw in auto_keywords:
            if kw in combined:
                return None  # It's an auto-response, not a real reply
        
        # Check for positive reply indicators
        for kw in cls.keywords_replies["positive"]:
            if kw in combined:
                return "positive"
        
        # Check for negative reply indicators
        for kw in cls.keywords_replies["negative"]:
            if kw in combined:
                return "negative"
        
        return None


# Convenience functions
def configure_m365_sender(profile: Dict[str, any]) -> SMPEngine:
    """Configure M365/SMTP sender profile."""
    engine = SMPEngine(sender_profile=profile)
    engine.configure_sender(profile)
    return engine


async def send_outreach_email(
    engine: SMPEngine,
    recipient: str,
    subject: str,
    body: str,
    html_body: Optional[str] = None,
    product_track: str = "",
    lead_id: int = None,
) -> Dict[str, any]:
    """Send a single outreach email."""
    return await engine.send_email(
        recipient=recipient,
        subject=subject,
        body=body,
        html_body=html_body,
        product_track=product_track,
        lead_id=lead_id,
    )


def get_mail_engine_status(engine: SMPEngine) -> Dict[str, any]:
    """Get mail engine status."""
    return engine.get_status()