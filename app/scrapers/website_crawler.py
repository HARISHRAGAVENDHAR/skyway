"""
Website Crawler & Email Extractor
Fetches homepage and /contact pages to extract business email, contact name,
and simple tech/ERP clues.
"""
import asyncio
import re
import tldextract
from typing import List, Dict, Optional, Set
from urllib.parse import urljoin, urlparse

import aiohttp


class WebsiteCrawler:
    def __init__(self, timeout: int = 10, max_pages: int = 3):
        self.timeout = timeout
        self.max_pages = max_pages
        self.session: Optional[aiohttp.ClientSession] = None
        
        # ERP/tech keywords to detect
        self.erp_keywords = {
            'tally': ['tally', 'tallyerp'],
            'sap': ['sap', 'sapbusiness'],
            'busy': ['busy', 'busyaccounting'],
            'zoho': ['zoho', 'zohocrm'],
        }
        
        # Generic headings to ignore when looking for contact names
        self.generic_headings = {
            'home', 'about', 'services', 'contact', 'careers', 'privacy',
            'terms', 'blog', 'news', 'faq'
        }
    
    async def _get_session(self) -> aiohttp.ClientSession:
        """Get or create aiohttp session."""
        if self.session is None or self.session.closed:
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                             '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
            }
            self.session = aiohttp.ClientSession(headers=headers)
        return self.session
    
    async def close(self):
        """Close the session."""
        if self.session and not self.session.closed:
            await self.session.close()
    
    async def crawl_website(self, website_url: str) -> Dict[str, any]:
        """
        Crawl a business website to extract contact info and tech clues.
        
        Args:
            website_url: The business website URL
            
        Returns:
            Dictionary with extracted information
        """
        results = {
            "business_email": None,
            "contact_name": None,
            "tech_stack": [],
            "pages_visited": 0,
            "error": None
        }
        
        try:
            session = await self._get_session()
            parsed = urlparse(website_url)
            
            # Ensure we have a valid URL
            if not parsed.scheme:
                website_url = f"https://{website_url}"
                parsed = urlparse(website_url)
            
            visited: Set[str] = set()
            to_visit = [website_url]
            
            while to_visit and results["pages_visited"] < self.max_pages:
                url = to_visit.pop(0)
                
                if url in visited:
                    continue
                
                # Normalize URL
                parsed_url = urlparse(url)
                normalized = f"{parsed_url.scheme}://{parsed_url.netloc}{parsed_url.path or '/'}"
                
                if normalized in visited:
                    continue
                
                visited.add(normalized)
                
                try:
                    async with session.get(url, timeout=self.timeout) as response:
                        if response.status != 200:
                            continue
                        
                        html = await response.text()
                        results["pages_visited"] += 1
                        
                        # Extract from current page
                        self._extract_from_page(html, url, results)
                        
                        # Find links to continue crawling (limited to same domain)
                        if results["pages_visited"] < self.max_pages:
                            links = self._extract_links(html, url)
                            for link in links:
                                if link not in visited and self._same_domain(
                                    url, link):
                                    to_visit.append(link)
                
                except asyncio.TimeoutError:
                    results["error"] = f"Timeout fetching {url}"
                    continue
                except Exception as e:
                    results["error"] = str(e)
                    continue
        
        except Exception as e:
            results["error"] = f"Crawl error: {str(e)}"
        
        return results
    
    def _extract_from_page(self, html: str, url: str, results: Dict):
        """Extract email, contact name, and tech clues from page HTML."""
        text = self._strip_html(html)
        
        # Extract business email
        email = self._extract_email(text)
        if email and not results["business_email"]:
            results["business_email"] = email
        
        # Extract contact name (avoid generic headings)
        name = self._extract_contact_name(text, url)
        if name and not results["contact_name"]:
            results["contact_name"] = name
        
        # Detect tech/ERP clues
        tech = self._detect_tech_stack(text)
        results["tech_stack"] = list(set(results["tech_stack"] + tech))
    
    def _strip_html(self, html: str) -> str:
        """Remove HTML tags and normalize text."""
        # Remove scripts and styles
        clean = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.DOTALL)
        clean = re.sub(r'<style[^>]*>.*?</style>', '', clean, flags=re.DOTALL)
        # Remove HTML tags
        clean = re.sub(r'<[^>]+>', ' ', clean)
        # Decode HTML entities
        clean = re.sub(r'&nbsp;', ' ', clean)
        clean = re.sub(r'&amp;', '&', clean)
        clean = re.sub(r'&lt;', '<', clean)
        clean = re.sub(r'&gt;', '>', clean)
        clean = re.sub(r'&quot;', '"', clean)
        # Normalize whitespace
        clean = re.sub(r'\s+', ' ', clean)
        return clean.strip()
    
    def _extract_email(self, text: str) -> Optional[str]:
        """Extract business email from text."""
        # Email pattern - avoid generic patterns
        email_pattern = r'[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}'
        matches = re.findall(email_pattern, text)
        
        if matches:
            # Filter out common generic emails
            generic = {'info@', 'contact@', 'support@', 'admin@', 'sales@'}
            for email in matches:
                domain = email.split('@')[1].lower()
                if domain not in [g.split('@')[1] if '@' in g else '' for g in generic]:
                    # Additional check - if the local part is very short or generic
                    local_part = email.split('@')[0].lower()
                    if local_part not in ['info', 'contact', 'support', 'admin', 'sales']:
                        return email
            # If all are generic, return first one
            return matches[0] if matches else None
        return None
    
    def _extract_contact_name(self, text: str, url: str) -> Optional[str]:
        """
        Extract contact name from page, ignoring generic headings.
        Looks for patterns like "Name: John Doe" or "Contact: Jane Smith"
        """
        # Look for common contact name patterns
        patterns = [
            r'(?:contact|email|call)\s*[:\-]\s*([A-Z][a-z]+\s+[A-Z][a-z]+)',
            r'(?:meet|our\s+team|director|manager)\s*[:\-]\s*([A-Z][a-z]+\s+[A-Z][a-z]+)',
            r'([A-Z][a-z]+\s+[A-Z][a-z]+)\s*(?:at|—|:)\s*(?:company|business)',
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                name = match.group(1).strip()
                # Validate it looks like a real name (not too short, proper casing)
                if len(name) > 3 and name.replace(' ', '').isalpha():
                    return name
        
        return None
    
    def _detect_tech_stack(self, text: str) -> List[str]:
        """Detect ERP/tech stack clues in text."""
        detected = []
        text_lower = text.lower()
        
        for tech_name, keywords in self.erp_keywords.items():
            for kw in keywords:
                if kw in text_lower:
                    detected.append(tech_name)
                    break
        
        return detected
    
    def _extract_links(self, html: str, base_url: str) -> List[str]:
        """Extract valid links from HTML."""
        parsed_base = urlparse(base_url)
        links = re.findall(r'href=[\'"]?([^\'" >]+)', html, re.IGNORECASE)
        result = []
        
        for link in links:
            # Resolve relative URLs
            full_url = urljoin(base_url, link)
            parsed = urlparse(full_url)
            
            # Only same domain, http/https, and reasonable paths
            if parsed.netloc == parsed_base.netloc and parsed.scheme in ('http', 'https'):
                # Skip common non-content paths
                skip_paths = ['/unsubscribe', '/privacy', '/terms', '/cancel']
                if not any(parsed.path.lower().startswith(p) for p in skip_paths):
                    result.append(full_url)
        
        return result
    
    @staticmethod
    def _same_domain(url1: str, url2: str) -> bool:
        """Check if two URLs are same domain."""
        return urlparse(url1).netloc == urlparse(url2).netloc