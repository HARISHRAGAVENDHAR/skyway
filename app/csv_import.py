"""
CSV Import & Deduplication
Handles uploading CSV files of leads and deduplicating by email or 
company_name + city.
"""
import csv
import io
from typing import List, Dict, Any, Set, Tuple


class CSVDeduplicator:
    """Deduplicate leads based on email or company_name + city."""
    
    @staticmethod
    def read_csv_file(file_path: str) -> List[Dict[str, str]]:
        """Read leads from a CSV file."""
        leads = []
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    # Normalize field names
                    lead = {
                        'company_name': row.get('company_name', '').strip(),
                        'industry_profession': row.get('industry_profession', '').strip(),
                        'city': row.get('city', '').strip(),
                        'email': row.get('email', '').strip(),
                        'phone': row.get('phone', '').strip(),
                        'website': row.get('website', '').strip(),
                        'source': row.get('source', 'csv_import').strip(),
                    }
                    # Only add if we have at least a company name or email
                    if lead['company_name'] or lead['email']:
                        leads.append(lead)
        except Exception as e:
            raise ValueError(f"Error reading CSV file: {str(e)}")
        return leads
    
    @staticmethod
    def deduplicate_by_email(leads: List[Dict[str, str]]) -> Tuple[List[Dict], int]:
        """
        Deduplicate leads by email address.
        Keeps the lead with the highest qualification potential.
        
        Returns:
            (deduplicated_leads, count_removed)
        """
        email_map: Dict[str, Dict[str, any]] = {}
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
        city_map: Dict[str, Dict[str, any]] = {}
        removed = 0
        
        for lead in leads:
            key = f"{lead.get('company_name', '').strip().lower()}|{lead.get('city', '').strip().lower()}"
            
            if key in city_map:
                # Compare scores
                new_score = CSVDeduplicator._score_lead(lead)['score']
                existing_score = CSVDeduplicator._score_lead(city_map[key])['score']
                
                if new_score > existing_score['score']:
                    city_map[key] = lead
                removed += 1
            else:
                city_map[key] = lead
        
        return list(city_map.values()), removed
    
    @staticmethod
    def _score_lead(lead: Dict[str, str]) -> Dict[str, any]:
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
    
    @staticmethod
    def merge_leads(existing: Dict, new: Dict) -> Dict:
        """Merge two lead records, preferring non-empty fields from new."""
        merged = {}
        fields = ['company_name', 'industry_profession', 'city', 'email', 'phone', 'website']
        
        for field in fields:
            # Prefer new value if it exists and is non-empty, otherwise keep existing
            new_val = new.get(field, '').strip()
            existing_val = existing.get(field, '').strip()
            
            if new_val:
                merged[field] = new_val
            elif existing_val:
                merged[field] = existing_val
            else:
                merged[field] = ''
        
        merged['source'] = new.get('source', existing.get('source', 'csv_import'))
        return merged


# Convenience functions
def import_csv_leads(file_path: str, dedup_by: str = 'email') -> Dict[str, any]:
    """
    Import leads from CSV file with optional deduplication.
    
    Args:
        file_path: Path to CSV file
        dedup_by: 'email' or 'company_city'
        
    Returns:
        Dictionary with imported leads and stats
    """
    leads = CSVDeduplicator.read_csv_file(file_path)
    
    if dedup_by == 'email':
        deduped, removed = CSVDeduplicator.deduplicate_by_email(leads)
    else:
        deduped, removed = CSVDeduplicator.deduplicate_by_company_city(leads)
    
    return {
        'imported': len(leads),
        'deduplicated': len(deduped),
        'removed': removed,
        'leads': deduped
    }