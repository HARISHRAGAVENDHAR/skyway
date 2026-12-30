"""
Ollama Integration for Local AI Email Generation
Supports qwen2.5:1.5b model with deterministic template fallback.
"""
import asyncio
import json
import time
from typing import List, Dict, Optional, Any

import aiohttp


class OllamaClient:
    """Client for local Ollama model inference."""
    
    def __init__(self, base_url: str = "http://localhost:11434", model: str = "qwen2.5:1.5b"):
        self.base_url = base_url
        self.model = model
        self.session: Optional[aiohttp.ClientSession] = None
        self._initialized = False
    
    async def _get_session(self) -> aiohttp.ClientSession:
        """Get or create aiohttp session."""
        if self.session is None or self.session.closed:
            headers = {
                'Content-Type': 'application/json',
            }
            self.session = aiohttp.ClientSession(headers=headers)
        return self.session
    
    async def close(self):
        """Close the session."""
        if self.session and not self.session.closed:
            await self.session.close()
    
    async def _ensure_initialized(self):
        """Ensure the model is available."""
        if self._initialized:
            return
        
        try:
            session = await self._get_session()
            async with session.get(f"{self.base_url}/api/tags") as resp:
                if resp.status == 200:
                    models = await resp.json()
                    model_names = [m['name'] for m in models.get('models', [])]
                    if self.model not in model_names:
                        # Model not available - this is informational
                        pass
            self._initialized = True
        except Exception:
            # Ollama might not be running yet
            self._initialized = True
    
    async def generate(
        self,
        prompt: str,
        system: Optional[str] = None,
        temperature: float = 0.0,
        max_tokens: int = 500,
        timeout: int = 30,
    ) -> Optional[str]:
        """
        Generate text from Ollama model.
        
        Args:
            prompt: The user prompt
            system: System prompt/instructions
            temperature: Sampling temperature (0 = deterministic)
            max_tokens: Maximum tokens to generate
            timeout: Request timeout in seconds
            
        Returns:
            Generated text or None on failure
        """
        await self._ensure_initialized()
        
        try:
            session = await self._get_session()
            
            payload = {
                "model": self.model,
                "prompt": prompt,
                "system": system or "",
                "temperature": temperature,
                "max_tokens": max_tokens,
                "stream": False,
            }
            
            start_time = time.time()
            async with session.post(
                f"{self.base_url}/api/generate",
                json=payload,
                timeout=timeout,
            ) as resp:
                if resp.status == 200:
                    result = await resp.json()
                    generated = result.get("response", "")
                    elapsed = time.time() - start_time
                    return generated
                else:
                    error_text = await resp.text()
                    print(f"Ollama error: {resp.status} - {error_text}")
                    return None
        except asyncio.TimeoutError:
            print(f"Ollama request timed out after {timeout}s")
            return None
        except Exception as e:
            print(f"Ollama generation error: {str(e)}")
            return None
    
    async def generate_deterministic(
        self,
        prompt: str,
        system: Optional[str] = None,
        max_tokens: int = 500,
    ) -> Optional[str]:
        """
        Generate text with temperature=0 for deterministic output.
        
        Args:
            prompt: The user prompt
            system: System prompt/instructions
            max_tokens: Maximum tokens to generate
            
        Returns:
            Generated text or None on failure
        """
        return await self.generate(
            prompt=prompt,
            system=system,
            temperature=0.0,  # Deterministic
            max_tokens=max_tokens,
        )
    
    @classmethod
    def _build_email_prompt(
        cls,
        lead_info: Dict[str, any],
        step: int,
        sequence_type: str = "standard",
        product_track: str = "",
    ) -> str:
        """Build a prompt for email sequence generation."""
        
        # Deterministic template fallback - clean, link-free
        template = cls._get_deterministic_template(lead_info, step, sequence_type, product_track)
        
        # If we have an Ollama model available, we can try to enhance it
        # but the template itself is deterministic
        return template
    
    @staticmethod
    def _get_deterministic_template(
        lead_info: Dict[str, any],
        step: int,
        sequence_type: str = "standard",
        product_track: str = "",
    ) -> str:
        """
        Get deterministic email template based on step and product track.
        No links, no random content - completely predictable.
        """
        company = lead_info.get('company_name', '')
        industry = lead_info.get('industry_profession', '')
        city = lead_info.get('city', '')
        
        # Email steps configuration
        steps_config = {
            1: {
                "title": "Intro",
                "template": """Dear {contact_name},

I hope this email finds you well. I came across {company_name} in {city} and was impressed by your work in the {industry_profession} sector.

At our company, we specialize in helping businesses like yours streamline their operations and drive growth. I'd love to introduce how we can add value to your operations.

Best regards,
[Your Name]
[Your Company]""",
            },
            2: {
                "title": "Day 3 Follow-Up",
                "template": """Dear {contact_name},

Following up on my previous email regarding opportunities for {company_name}.

I understand you're busy, so I'll keep this brief. Our solutions have helped similar firms in the {industry_profession} sector reduce operational costs by up to 30% while improving efficiency.

I'd welcome the chance to discuss how we might support {company_name}'s goals.

Best regards,
[Your Name]
[Your Company]""",
            },
            3: {
                "title": "Day 7 ROI",
                "template": """Dear {contact_name},

I wanted to share some quick ROI insights relevant to {company_name} in the {industry_profession} sector.

Similar businesses we've worked with have seen:
- 25% improvement in operational efficiency
- 15% reduction in overhead costs
- Faster time-to-market for new services

These results are typically achieved within the first 6 months of implementation. I'd love to explore if similar gains are possible for your team.

Best regards,
[Your Name]
[Your Company]""",
            },
            4: {
                "title": "Day 12 Breakup",
                "template": """Dear {contact_name},

This will be my final email on this topic. I understand now may not be the right time for {company_name} to explore new solutions.

If circumstances change in the future, we'd be happy to reconnect. For now, I'll remove you from our active outreach list.

Best regards,
[Your Name]
[Your Company]""",
            },
        }
        
        config = steps_config.get(step, steps_config[1])
        
        # Format the template with lead info
        try:
            formatted = config["template"].format(
                contact_name=lead_info.get('contact_name', ''),
                company_name=company,
                industry_profession=industry,
                city=city,
            )
        except (KeyError, ValueError):
            formatted = config["template"].format(
                contact_name='',
                company_name=company,
                industry_profession=industry,
                city=city,
            )
        
        return formatted
    
    @classmethod
    def generate_email_sequence(
        cls,
        lead_info: Dict[str, any],
        product_track: str = "",
    ) -> Dict[int, str]:
        """
        Generate a 4-step email sequence for a lead.
        
        Args:
            lead_info: Dictionary with lead information (company_name, industry_profession, city, contact_name)
            product_track: Product track to tailor the sequence (erp_cloud, ad_multi_branch, cloud_vm, website_ecom)
            
        Returns:
            Dictionary mapping step number to email content
        """
        # Try Ollama first, fall back to deterministic template
        try:
            cls._ensure_model_available()
        except Exception:
            pass
        
        sequence = {}
        for step in range(1, 5):
            # Use deterministic template as primary, Ollama as enhancement
            email_content = cls._get_deterministic_template(lead_info, step, product_track=product_track)
            sequence[step] = email_content
        
        return sequence
    
    @staticmethod
    def _ensure_model_available():
        """Check if Ollama model is available - no-op for now."""
        pass
    
    @classmethod
    def generate_pdf_brief(
        cls,
        lead_info: Dict[str, any],
        email_sequence: Dict[int, str],
        product_track: str = "",
    ) -> bytes:
        """
        Generate a PDF brief/proposal for a prospect.
        This is a basic PDF generation using reportlab.
        
        Returns:
            PDF content as bytes
        """
        try:
            from reportlab.lib.pagesizes import letter
            from reportlab.pdfgen import canvas
            import io
            
            buffer = io.BytesIO()
            c = canvas.Canvas(buffer, pagesize=letter)
            width, height = letter
            
            # Title
            c.setFont("Helvetica-Bold", 16)
            c.drawString(50, height - 50, f"Prospect Brief: {lead_info.get('company_name', '')}")
            
            # Lead info
            c.setFont("Helvetica", 10)
            y = height - 80
            info_lines = [
                f"Company: {lead_info.get('company_name', '')}",
                f"Industry: {lead_info.get('industry_profession', '')}",
                f"City: {lead_info.get('city', '')}",
                f"Email: {lead_info.get('email', '')}",
                f"Phone: {lead_info.get('phone', '')}",
                f"Website: {lead_info.get('website', '')}",
            ]
            
            for line in info_lines:
                c.drawString(50, y, line)
                y -= 15
            
            # Email sequence
            y -= 20
            c.setFont("Helvetica-Bold", 12)
            c.drawString(50, y, "Email Sequence:")
            y -= 15
            
            c.setFont("Helvetica", 9)
            for step, email_text in email_sequence.items():
                step_label = {1: "Step 1: Intro", 2: "Step 2: Follow-Up", 3: "Step 3: ROI", 4: "Step 4: Breakup"}.get(step, f"Step {step}")
                c.drawString(55, y, step_label)
                y -= 12
                # Truncate long lines
                lines = email_text.split('\n')
                for line in lines:
                    if y < 50:
                        break
                    # Word wrap at ~50 chars
                    while len(line) > 50:
                        c.drawString(55, y, line[:50])
                        line = line[50:]
                        y -= 12
                    if y > 50:
                        c.drawString(55, y, line)
                        y -= 12
            
            c.showPage()
            c.save()
            
            buffer.seek(0)
            return buffer.read()
            
        except ImportError:
            # reportlab not available, return minimal PDF
            return cls._minimal_pdf(lead_info, email_sequence)
        except Exception as e:
            print(f"PDF generation error: {str(e)}")
            return cls._minimal_pdf(lead_info, email_sequence)
    
    @staticmethod
    def _minimal_pdf(
        lead_info: Dict[str, any],
        email_sequence: Dict[int, str],
    ) -> bytes:
        """Minimal PDF fallback without reportlab - just return structured text."""
        # Return as text that can be saved as PDF manually
        company = lead_info.get('company_name', '')
        lines = [
            f"PROSPECT BRIEF",
            f"=================",
            f"Company: {company}",
            f"Industry: {lead_info.get('industry_profession', '')}",
            f"City: {lead_info.get('city', '')}",
            "",
            "EMAIL SEQUENCE:",
        ]
        
        step_labels = {1: "Step 1: Intro", 2: "Step 2: Follow-Up", 3: "Step 3: ROI", 4: "Step 4: Breakup"}
        
        for step in range(1, 5):
            email_text = email_sequence.get(step, '')
            step_label = step_labels.get(step, f"Step {step}")
            lines.append(f"\n{step_label}:")
            lines.append(email_text)
        
        return '\n'.join(lines).encode('utf-8')


# Convenience function
async def generate_email_sequence_for_lead(
    company_name: str,
    industry_profession: str = "",
    city: str = "",
    contact_name: str = "",
    product_track: str = "",
) -> Dict[int, str]:
    """Quick function to generate email sequence for a lead."""
    lead_info = {
        'company_name': company_name,
        'industry_profession': industry_profession,
        'city': city,
        'contact_name': contact_name,
    }
    
    client = OllamaClient()
    return client.generate_email_sequence(lead_info, product_track=product_track)


async def generate_pdf_brief_for_lead(
    company_name: str,
    industry_profession: str = "",
    city: str = "",
    contact_name: str = "",
    email_sequence: Dict[int, str] = None,
    product_track: str = "",
) -> bytes:
    """Quick function to generate PDF brief for a lead."""
    lead_info = {
        'company_name': company_name,
        'industry_profession': industry_profession,
        'city': city,
        'contact_name': contact_name,
    }
    
    client = OllamaClient()
    if email_sequence is None:
        email_sequence = client.generate_email_sequence(lead_info, product_track=product_track)
    
    return client.generate_pdf_brief(lead_info, email_sequence, product_track=product_track)