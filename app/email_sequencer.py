"""
Email Sequencing & Domain Brain
Generates 4-step email sequences per lead via local Ollama with deterministic
template fallback. Handles product tracks and PDF brief generation.
"""
import asyncio
from typing import Dict, List, Optional, Any

from .ollama_client import (
    OllamaClient,
    generate_email_sequence_for_lead,
    generate_pdf_brief_for_lead,
    OllamaClient as OllamaClientAlias,
)
from app.database import add_lead, get_lead, update_lead, set_lead_status, \
    increment_send_counter, update_qualification_score, get_settings


class EmailSequencer:
    """Generates and manages email sequences for leads."""
    
    # Product tracks configuration
    PRODUCT_TRACKS = {
        "erp_cloud": {
            "name": "ERP Cloud",
            "description": "Cloud-based ERP solution for business process automation",
            "key_benefits": [
                "Scalable infrastructure",
                "Real-time analytics",
                "Reduced IT overhead",
            ],
        },
        "ad_multi_branch": {
            "name": "AD Multi-Branch",
            "description": "Active Directory & multi-branch management solution",
            "key_benefits": [
                "Centralized user management",
                "Branch-level reporting",
                "Secure access control",
            ],
        },
        "cloud_vm": {
            "name": "Cloud VM",
            "description": "Cloud virtual machine infrastructure for enterprise",
            "key_benefits": [
                "On-demand resources",
                "Business continuity",
                "Cost optimization",
            ],
        },
        "website_ecom": {
            "name": "Website E-Com",
            "description": "E-commerce website optimization and setup",
            "key_benefits": [
                "Online store setup",
                "Payment integration",
                "Inventory management",
            ],
        },
    }
    
    @classmethod
    def get_product_track_info(cls, track_name: str) -> Optional[Dict]:
        """Get product track configuration."""
        return cls.PRODUCT_TRACKS.get(track_name)
    
    @classmethod
    def generate_sequence_for_lead(
        cls,
        lead_id: int,
        product_track: str = "",
    ) -> Dict[str, any]:
        """
        Generate a 4-step email sequence for a lead.
        
        Args:
            lead_id: Database lead ID
            product_track: Product track to tailor the sequence
            
        Returns:
            Dictionary with sequence and lead info
        """
        # Get lead from database
        from app.database import get_lead
        lead = get_lead(lead_id)
        if not lead:
            return {"error": f"Lead {lead_id} not found"}
        
        # Build lead info dict
        lead_info = {
            "company_name": lead.get("company_name", ""),
            "industry_profession": lead.get("industry_profession", ""),
            "city": lead.get("city", ""),
            "email": lead.get("email", ""),
            "phone": lead.get("phone", ""),
            "website": lead.get("website", ""),
            "contact_name": "",  # Will be extracted if available
        }
        
        # Generate email sequence (uses deterministic templates primarily)
        sequence = OllamaClient.generate_email_sequence(lead_info, product_track=product_track)
        
        # Generate PDF brief
        pdf_bytes = OllamaClient.generate_pdf_brief(
            lead_info, sequence, product_track=product_track
        )
        
        return {
            "lead_id": lead_id,
            "company_name": lead.get("company_name", ""),
            "product_track": product_track or cls._infer_product_track(lead),
            "sequence": sequence,
            "pdf_brief_bytes": pdf_bytes,
            "pdf_filename": f"brief_{lead.get('company_name', 'prospect').replace(' ', '_')}.pdf",
            "generated_at": __import__('datetime').datetime.now().isoformat(),
        }
    
    @staticmethod
    def _infer_product_track(lead: Dict) -> str:
        """Infer the most suitable product track from lead data."""
        company = lead.get("company_name", "").lower()
        industry = lead.get("industry_profession", "").lower()
        website = lead.get("website", "").lower()
        
        # Check for multi-branch clues
        if any(kw in company for kw in ["group", "inc", "ltd", "corp", "llc"]):
            return "ad_multi_branch"
        
        # Check industry clues
        if any(kw in industry for kw in ["accounting", "chartered", "financial"]):
            return "erp_cloud"
        if any(kw in industry for kw in ["manufacturing", "production"]):
            return "cloud_vm"
        if any(kw in industry for kw in ["e-commerce", "retail", "shop"]):
            return "website_ecom"
        
        # Default
        return "erp_cloud"
    
    @classmethod
    def save_sequence_to_db(
        cls,
        lead_id: int,
        product_track: str,
        sequence: Dict[int, str],
    ) -> bool:
        """Save the generated email sequence to the database."""
        from app.database import update_lead
        
        # Store the sequence as JSON in a field or update status
        # For now, we'll update the lead with the product track and mark as sequenced
        lead = get_lead(lead_id)
        if not lead:
            return False
        
        # Update lead with product track info and status
        update_data = {
            "qualification_score": lead.get("qualification_score", 0),
            "status": "sequenced",
        }
        
        # In a full implementation, we'd have a separate email_sequences table
        # For now, just mark the lead
        return update_lead(lead_id, **update_data)


class DomainBrain:
    """Domain intelligence for lead qualification and sequencing."""
    
    # ERP/tech indicators per product track
    ERP_INDICATORS = {
        "erp_cloud": ["erp", "enterprise resource", "sap", "tally", "busy", "zoho", 
                      "integration", "modular", "cloud-based"],
        "ad_multi_branch": ["active directory", "multi-branch", "multi branch",
                          "branch office", "distributed", "heterogeneous"],
        "cloud_vm": ["cloud server", "vm", "virtual machine", "infrastructure",
                     "hosting", "scalable compute"],
        "website_ecom": ["e-commerce", "online store", "shopping cart",
                         "payment gateway", "web store"],
    }
    
    @classmethod
    def assess_product_track(cls, lead: Dict) -> str:
        """
        Assess which product track best fits a lead.
        
        Args:
            lead: Lead dictionary with company info
            
        Returns:
            Product track name
        """
        company = lead.get("company_name", "").lower()
        industry = lead.get("industry_profession", "").lower()
        website = lead.get("website", "").lower()
        
        scores = {}
        for track, indicators in cls.ERP_INDICATORS.items():
            score = 0
            for indicator in indicators:
                # Check in company name
                if indicator in company:
                    score += 2
                # Check in industry
                if indicator in industry:
                    score += 3
                # Check in website
                if indicator in website:
                    score += 5
            scores[track] = score
        
        # Return highest scoring track, or default
        if scores and max(scores.values()) > 0:
            return max(scores, key=scores.get)
        return "erp_cloud"  # Default
    
    @classmethod
    def extract_tech_clues(cls, lead: Dict) -> Dict[str, bool]:
        """Extract detected tech/ERP clues from lead data."""
        clues = {}
        all_text = " ".join([
            str(lead.get("company_name", "")),
            str(lead.get("industry_profession", "")),
            str(lead.get("website", "")),
        ]).lower()
        
        for track, indicators in cls.ERP_INDICATORS.items():
            clues[track] = any(ind in all_text for ind in indicators)
        
        return clues


# Convenience functions
async def create_email_sequence(
    lead_id: int,
    product_track: str = "",
) -> Dict[str, any]:
    """Create email sequence for a lead and save to DB."""
    result = EmailSequencer.generate_sequence_for_lead(lead_id, product_track)
    EmailSequencer.save_sequence_to_db(lead_id, product_track, result.get("sequence", {}))
    return result


async def create_pdf_brief(
    lead_id: int,
    product_track: str = "",
) -> bytes:
    """Create PDF brief for a lead."""
    from app.database import get_lead
    lead = get_lead(lead_id)
    if not lead:
        return b""
    
    lead_info = {
        "company_name": lead.get("company_name", ""),
        "industry_profession": lead.get("industry_profession", ""),
        "city": lead.get("city", ""),
        "email": lead.get("email", ""),
        "phone": lead.get("phone", ""),
        "website": lead.get("website", ""),
        "contact_name": "",
    }
    
    sequence = await generate_email_sequence_for_lead(lead_id, product_track)
    return EmailSequencer.generate_pdf_brief(
        lead_info, sequence.get("sequence", {}), product_track=product_track
    )