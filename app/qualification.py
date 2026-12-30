"""
Lead Qualification Scoring
Scores leads 0-100 based on having valid corporate email, phone, website,
and detected ERP/multi-branch clues.
"""
from typing import Dict, Any


class LeadQualifier:
    """Calculate qualification score for a lead (0-100)."""
    
    # Weighting for different criteria
    WEIGHTS = {
        'valid_email': 25,
        'has_phone': 20,
        'has_website': 25,
        'multi_branch_clue': 15,
        'city_provided': 10,
        'industry_specified': 5,
    }
    
    @classmethod
    def calculate_score(
        cls,
        company_name: str = '',
        industry_profession: str = '',
        city: str = '',
        email: str = '',
        phone: str = '',
        website: str = '',
    ) -> Dict[str, any]:
        """
        Calculate qualification score for a lead.
        
        Args:
            company_name: Company name
            industry_profession: Industry/profession
            city: City location
            email: Email address
            phone: Phone number
            website: Website URL
            
        Returns:
            Dictionary with score (0-100) and breakdown
        """
        score = 0
        breakdown = {}
        reasons = []
        
        # Valid corporate email (not generic)
        email_val = email.strip() if email else ''
        if email_val and '@' in email_val:
            # Check if it's a generic email
            domain = email_val.split('@')[1].lower()
            generic_domains = ['gmail.com', 'yahoo.com', 'hotmail.com', 'outlook.com', 'live.com']
            if domain not in generic_domains:
                score += cls.WEIGHTS['valid_email']
                breakdown['valid_email'] = cls.WEIGHTS['valid_email']
                reasons.append('valid_corporate_email')
            else:
                breakdown['valid_email'] = 0
        else:
            breakdown['valid_email'] = 0
        
        # Has phone
        phone_val = phone.strip() if phone else ''
        if phone_val:
            score += cls.WEIGHTS['has_phone']
            breakdown['has_phone'] = cls.WEIGHTS['has_phone']
            reasons.append('has_phone')
        else:
            breakdown['has_phone'] = 0
        
        # Has website
        website_val = website.strip() if website else ''
        if website_val and website_val.startswith(('http://', 'https://')):
            score += cls.WEIGHTS['has_website']
            breakdown['has_website'] = cls.WEIGHTS['has_website']
            reasons.append('has_website')
        else:
            breakdown['has_website'] = 0
        
        # Multi-branch clues (Ltd, Inc, Group, Corp)
        company = company_name.lower() if company_name else ''
        multi_branch_keywords = ['ltd', 'inc', 'corp', 'llc', 'group', 'private limited']
        has_multi_branch = any(kw in company for kw in multi_branch_keywords)
        if has_multi_branch:
            score += cls.WEIGHTS['multi_branch_clue']
            breakdown['multi_branch_clue'] = cls.WEIGHTS['multi_branch_clue']
            reasons.append('multi_branch_clue')
        else:
            breakdown['multi_branch_clue'] = 0
        
        # City provided
        city_val = city.strip() if city else ''
        if city_val:
            score += cls.WEIGHTS['city_provided']
            breakdown['city_provided'] = cls.WEIGHTS['city_provided']
            reasons.append('city_provided')
        else:
            breakdown['city_provided'] = 0
        
        # Industry specified
        industry = industry_profession.lower() if industry_profession else ''
        if industry:
            score += cls.WEIGHTS['industry_specified']
            breakdown['industry_specified'] = cls.WEIGHTS['industry_specified']
            reasons.append('industry_specified')
        else:
            breakdown['industry_specified'] = 0
        
        # Cap at 100
        score = min(score, 100)
        
        return {
            "score": score,
            "breakdown": breakdown,
            "reasons": reasons,
            "is_qualified": score >= 50,
        }
    
    @classmethod
    def from_lead_dict(cls, lead: Dict[str, any]) -> Dict[str, any]:
        """Calculate score from a lead dictionary."""
        return cls.calculate_score(
            company_name=lead.get('company_name', ''),
            industry_profession=lead.get('industry_profession', ''),
            city=lead.get('city', ''),
            email=lead.get('email', ''),
            phone=lead.get('phone', ''),
            website=lead.get('website', ''),
        )