"""
CSV Import & Deduplication
Handles uploading CSV files of leads and deduplicating by email or 
company_name + city.
"""
import csv
import io
from typing import Any, Dict, List, Tuple

from app.leads import save_lead

FIELDS = ('company_name', 'industry_profession', 'city', 'email', 'phone', 'website')


class CSVDeduplicator:
    """Deduplicate leads based on email or company_name + city."""
    
    @staticmethod
    def parse_csv(raw: bytes) -> List[Dict[str, str]]:
        """Read leads from the bytes of a CSV file. Excel's own encodings and separators work too."""
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = raw.decode('cp1252', errors='replace')
        header = text.split('\n', 1)[0]
        delimiter = max(',;\t', key=header.count)
        reader = csv.DictReader(io.StringIO(text, newline=''), delimiter=delimiter)
        reader.fieldnames = [(n or '').strip().lower().replace(' ', '_') for n in reader.fieldnames or []]
        if not {'company_name', 'email'} & set(reader.fieldnames):
            raise ValueError("The first row must name the columns, with company_name or email among them.")
        leads = []
        try:
            for row in reader:
                lead = {f: (row.get(f) or '').strip() for f in FIELDS}
                lead['source'] = (row.get('source') or '').strip() or 'csv_import'
                if lead['company_name'] or lead['email']:
                    leads.append(lead)
        except csv.Error as e:
            raise ValueError(f"Error reading CSV file: {e}")
        return leads

    @staticmethod
    def read_csv_file(file_path: str) -> List[Dict[str, str]]:
        """Read leads from a CSV file."""
        with open(file_path, 'rb') as f:
            return CSVDeduplicator.parse_csv(f.read())

    @staticmethod
    def import_leads(leads: List[Dict[str, str]], dedup_by: str = 'email') -> Dict[str, Any]:
        """Drop duplicates inside the file, then store what the database does not have yet."""
        dedup = (CSVDeduplicator.deduplicate_by_email if dedup_by == 'email'
                 else CSVDeduplicator.deduplicate_by_company_city)
        unique, removed = dedup(leads)
        added = sum(save_lead(lead) is not None for lead in unique)
        return {'imported': len(leads), 'deduplicated': len(unique), 'removed': removed,
                'added_to_db': added, 'already_known': len(unique) - added, 'leads': unique}

    @staticmethod
    def import_csv_leads(file_path: str, dedup_by: str = 'email') -> Dict[str, Any]:
        return CSVDeduplicator.import_leads(CSVDeduplicator.read_csv_file(file_path), dedup_by)

    @staticmethod
    def deduplicate_by_email(leads: List[Dict[str, str]]) -> Tuple[List[Dict], int]:
        """
        Deduplicate leads by email address.
        Keeps the lead with the highest qualification potential.
        
        Returns:
            (deduplicated_leads, count_removed)
        """
        email_map: Dict[str, Dict[str, Any]] = {}
        removed = 0
        
        for lead in leads:
            email = lead.get('email', '').strip().lower()
            if not email:
                # No email, add by company_name + city
                key = f"{lead.get('company_name', '').strip().lower()}|{lead.get('city', '').strip().lower()}"
                if key not in email_map:
                    email_map[key] = lead
                else:
                    removed += 1
                continue
            
            if email in email_map:
                # Compare - keep the one with more info or higher potential
                existing = email_map[email]
                new_lead = CSVDeduplicator._score_lead(lead)
                existing_score = CSVDeduplicator._score_lead(existing)
                
                if new_lead['score'] > existing_score['score']:
                    email_map[email] = lead
                    removed += 1
                else:
                    removed += 1  # Keep existing, new is duplicate
            else:
                email_map[email] = lead
        
        return list(email_map.values()), removed
    
    @staticmethod
    def deduplicate_by_company_city(leads: List[Dict[str, str]]) -> Tuple[List[Dict], int]:
        """
        Deduplicate leads by company_name + city.
        
        Returns:
            (deduplicated_leads, count_removed)
        """
        city_map: Dict[str, Dict[str, Any]] = {}
        removed = 0
        
        for lead in leads:
            key = f"{lead.get('company_name', '').strip().lower()}|{lead.get('city', '').strip().lower()}"
            
            if key in city_map:
                # Compare scores
                new_score = CSVDeduplicator._score_lead(lead)['score']
                existing_score = CSVDeduplicator._score_lead(city_map[key])['score']
                
                if new_score > existing_score:
                    city_map[key] = lead
                removed += 1
            else:
                city_map[key] = lead
        
        return list(city_map.values()), removed
    
    @staticmethod
    def _score_lead(lead: Dict[str, str]) -> Dict[str, Any]:
        """Score a lead based on available information (0-100)."""
        score = 0
        reasons = []
        
        if lead.get('email') and lead['email'].strip():
            score += 25
            reasons.append('valid_email')
        
        if lead.get('phone') and lead['phone'].strip():
            score += 20
            reasons.append('has_phone')
        
        if lead.get('website') and lead['website'].strip():
            score += 25
            reasons.append('has_website')
        
        # Multi-branch clue (multiple locations mentioned)
        company = lead.get('company_name', '').lower()
        if any(word in company for word in ['group', 'corp', 'ltd', 'inc', 'llc']):
            score += 15
            reasons.append('multi_branch_clue')
        
        # City provided
        if lead.get('city') and lead['city'].strip():
            score += 15
            reasons.append('city_provided')
        
        # Industry profession
        if lead.get('industry_profession') and lead['industry_profession'].strip():
            score += 10
            reasons.append('industry_specified')
        
        score = min(score, 100)
        return {"score": score, "reasons": reasons}
