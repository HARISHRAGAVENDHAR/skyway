"""
Google Maps Scraper using Playwright
Searches Google Maps for businesses and extracts key contact information.
"""
import asyncio
import re
from typing import List, Dict, Optional
from urllib.parse import urlparse, unquote


class GoogleMapsScraper:
    def __init__(self, headless: bool = True):
        self.headless = headless
    
    async def search(self, query: str, max_results: int = 20) -> List[Dict]:
        """
        Search Google Maps for businesses.
        
        Args:
            query: Search query like "Chartered Accountant in Madurai"
            max_results: Maximum number of results to return
            
        Returns:
            List of lead dictionaries with extracted information
        """
        from playwright.async_api import async_playwright
        
        results = []
        
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=self.headless)
            context = await browser.new_context()
            page = await context.new_page()
            
            try:
                # Navigate to Google Maps search
                search_url = f"https://www.google.com/maps/search/{query}"
                await page.goto(search_url, wait_until="networkidle")
                await asyncio.sleep(2)  # Let results load
                
                # Scroll once to load more results
                await self._scroll_page(page)
                
                # Extract results
                results = await self._extract_results(page, max_results)
                
            finally:
                await browser.close()
        
        return results
    
    async def _scroll_page(self, page):
        """Scroll the page once to load more results."""
        last_height = await page.evaluate("document.body.scrollHeight")
        while True:
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await asyncio.sleep(1.5)
            new_height = await page.evaluate("document.body.scrollHeight")
            if new_height == last_height:
                break
            last_height = new_height
    
    async def _extract_results(self, page, max_results: int) -> List[Dict]:
        """Extract business results from the page."""
        results = []
        
        # Wait for result cards to be visible
        await page.wait_for_selector(".Nv2go.tsmbKF", timeout=10000)
        
        # Get all result cards
        cards = await page.query_selector_all(".Nv2go.tsmbKf")
        
        for card in cards[:max_results]:
            try:
                # Company name
                name_elem = await card.query_selector(".fontHeadline")
                company_name = await name_elem.inner_text() if name_elem else None
                
                # Industry/Profession (from breadcrumb/summary)
                industry = None
                breadcrumb = await card.query_selector(".Io6Yh.fontBodyMedium")
                if breadcrumb:
                    industry_text = await breadcrumb.inner_text()
                    industry = industry_text.strip()
                
                # City
                city = None
                city_elem = await card.query_selector(".L9m8M .fontBodyMedium")
                if city_elem:
                    city_text = await city_elem.inner_text()
                    city = city_text.strip()
                
                # Phone
                phone = None
                phone_elem = await card.query_selector(".Io6Yh span[aria-label*='phone']")
                if not phone_elem:
                    phone_elem = await card.query_selector(".L9m8M .fontTitle span")
                if phone_elem:
                    phone = await phone_elem.inner_text()
                
                # Website
                website = None
                website_link = await card.query_selector(".lcrR6 a[href^='http']")
                if website_link:
                    website = await website_link.get_attribute("href")
                
                if company_name:
                    results.append({
                        "company_name": company_name.strip(),
                        "industry_profession": industry,
                        "city": city,
                        "phone": phone,
                        "website": website,
                    })
            except Exception:
                continue
        
        return results
    
    @staticmethod
    def clean_website_url(url: str) -> str:
        """Clean and validate website URL."""
        if not url:
            return url
        # Remove tracking parameters
        parsed = urlparse(url)
        clean_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        return clean_url.rstrip("/")


# Convenience function
async def scrape_google_maps(query: str, max_results: int = 20) -> List[Dict]:
    """Quick scrape Google Maps for businesses."""
    scraper = GoogleMapsScraper(headless=True)
    return await scraper.search(query, max_results)