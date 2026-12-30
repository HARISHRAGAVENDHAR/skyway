"""
Pytest tests for B2B Sales Autopilot
Covering DB, scraper helpers, email sequencing, and web routes.
"""
import os
import sys
import tempfile

# Add project to path
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from app.database import (
    get_db, init_db, add_lead, get_leads, update_lead,
    deduplicate_leads, get_lead, set_lead_status, update_qualification_score,
    get_settings
)
from app.qualification import LeadQualifier
from app.csv_import import CSVDeduplicator
from app.email_sequencer import EmailSequencer


@pytest.fixture(autouse=True)
def setup_database():
    """Set up clean database for each test."""
    # Use a temporary database
    db_path = os.path.join(os.path.dirname(__file__), "test_leads.db")
    if os.path.exists(db_path):
        os.unlink(db_path)
    
    # Override DB path for testing
    import app.database
    app.database.DB_PATH = db_path
    
    # Initialize fresh database
    init_db()
    
    yield
    
    # Cleanup
    if os.path.exists(db_path):
        os.unlink(db_path)


class TestDatabase:
    """Test SQLite database operations."""

    def test_init_db_creates_tables(self):
        """Test that init_db creates all required tables."""
        from app.database import get_db
        conn = get_db()
        cur = conn.cursor()

        # Check tables exist
        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [row[0] for row in cur.fetchall()]

        assert "leads" in tables
        assert "email_logs" in tables
        assert "settings" in tables

        conn.close()

    def test_add_and_get_lead(self):
        """Test adding and retrieving a lead."""
        lead_id = add_lead(
            company_name="Test Corp",
            industry_profession="Manufacturing",
            city="Pune",
            email="test@testcorp.com",
            phone="+91-22-23456789",
            website="https://testcorp.com"
        )

        lead = get_lead(lead_id)
        assert lead is not None
        assert lead['company_name'] == 'Test Corp'
        assert lead['industry_profession'] == 'Manufacturing'
        assert lead['city'] == 'Pune'
        assert lead['email'] == 'test@testcorp.com'
        assert lead['phone'] == '+91-22-23456789'
        assert lead['website'] == 'https://testcorp.com'
        assert lead['status'] == 'new'
        assert lead['qualification_score'] == 0

    def test_update_lead(self):
        """Test updating lead fields."""
        lead_id = add_lead(company_name="Original Inc")

        success = update_lead(lead_id, company_name="Updated Corp", industry_profession="Tech")
        assert success

        lead = get_lead(lead_id)
        assert lead['company_name'] == 'Updated Corp'
        assert lead['industry_profession'] == 'Tech'

    def test_qualification_scoring(self):
        """Test qualification score calculation."""
        # Lead with all required fields
        score_result = LeadQualifier.calculate_score(
            company_name="ABC Group Ltd",
            industry_profession="Manufacturing",
            city="Mumbai",
            email="contact@abccorp.com",
            phone="+91-22-23456789",
            website="https://abccorp.com"
        )

        assert score_result['score'] >= 50
        assert score_result['is_qualified'] == True
        assert 'valid_corporate_email' in score_result['reasons']
        assert 'has_phone' in score_result['reasons']
        assert 'has_website' in score_result['reasons']
        assert 'multi_branch_clue' in score_result['reasons']  # "Group" = multi-branch

    def test_unqualified_lead(self):
        """Test lead without qualifying features."""
        score_result = LeadQualifier.calculate_score(
            company_name="Solo Ltd",
            industry_profession="",
            city="",
            email="gmail.user@gmail.com",
            phone="",
            website=""
        )

        assert score_result['score'] < 50
        assert score_result['is_qualified'] == False
        assert 'valid_corporate_email' not in score_result['reasons']

    def test_deduplicate_by_email(self):
        """Test deduplication by email."""
        leads = [
            {"company_name": "Company A", "email": "info@companya.com", "city": "Mumbai"},
            {"company_name": "Company B", "email": "info@companya.com", "city": "Pune"},
            {"company_name": "Company C", "email": "", "city": "Delhi"},
        ]

        deduped, removed = CSVDeduplicator.deduplicate_by_email(leads)

        # Should have 2 unique leads (one duplicate removed)
        assert len(deduped) == 2
        assert removed == 1

    def test_deduplicate_by_company_city(self):
        """Test deduplication by company_name + city."""
        leads = [
            {"company_name": "Same Co", "email": "", "city": "Mumbai"},
            {"company_name": "Same Co", "email": "", "city": "Mumbai"},  # Duplicate
            {"company_name": "Different Co", "email": "", "city": "Bangalore"},
        ]

        deduped, removed = CSVDeduplicator.deduplicate_by_company_city(leads)

        # Should have 2 unique leads
        assert len(deduped) == 2
        assert removed == 1


class TestEmailSequencing:
    """Test email sequence generation."""

    def test_deterministic_email_template(self):
        """Test that email templates are deterministic and link-free."""
        from app.email_sequencer import EmailSequencer

        sequence = EmailSequencer.generate_email_sequence(
            {
                'company_name': 'ABC Chartered Accountants',
                'industry_profession': 'Accounting',
                'city': 'Madurai',
                'email': 'contact@abcca.com',
                'phone': '+91-452-2345678',
                'website': 'https://abcca.com',
                'contact_name': 'Mr. Sharma',
            }
        )

        # Should have 4 steps
        assert len(sequence) == 4

        # Step 1: Intro
        assert 'Intro' in sequence[1] or 'Step 1' in sequence[1]

        # Step 4: Breakup
        assert 'Breakup' in sequence[4] or 'final' in sequence[4].lower()

        # No links should be in the template
        for step_content in sequence.values():
            # Check no HTTP links
            assert 'http://' not in step_content
            assert 'https://' not in step_content

    def test_product_track_inference(self):
        """Test product track inference from lead data."""
        # Multi-branch company
        lead_multi = {
            'company_name': 'XYZ Group Inc',
            'industry_profession': '',
            'city': '',
        }
        track = EmailSequencer._infer_product_track(lead_multi)
        assert track == 'ad_multi_branch'

        # Accounting industry
        lead_accounting = {
            'company_name': 'ABC Financial Services',
            'industry_profession': 'Chartered Accountant',
            'city': '',
        }
        track = EmailSequencer._infer_product_track(lead_accounting)
        assert track == 'erp_cloud'

    def test_pdf_brief_generation(self):
        """Test PDF brief generation."""
        from app.ollama_client import OllamaClient

        sequence = {
            1: "Dear Contact,\n\nIntro email.",
            2: "Dear Contact,\n\nFollow-up email.",
            3: "Dear Contact,\n\nROI email.",
            4: "Dear Contact,\n\nBreakup email.",
        }

        pdf_bytes = OllamaClient.generate_pdf_brief(
            {
                'company_name': 'Test Company',
                'industry_profession': 'Accounting',
                'city': 'Mumbai',
                'email': 'contact@test.com',
                'phone': '+91-22-2345678',
                'website': 'https://test.com',
                'contact_name': '',
            },
            sequence
        )

        # Should return bytes
        assert isinstance(pdf_bytes, bytes)


class TestCSVDeduplication:
    """Test CSV import and deduplication."""

    def test_import_csv_with_dedup(self):
        """Test CSV import with email deduplication."""
        # Create a temporary CSV
        csv_content = """company_name,industry_profession,city,email,phone,website
ABC Chartered Accountants,Chartered Accountant,Madurai,contact@abc.com,+91-452-2345678,https://abc.com
XYZ Manufacturing,Manufacturing,Pune,xyz@manuf.com,+91-22-23456789,https://xyz.com
ABC Chartered Accountants,Chartered Accountant,Madurai,contact@abc.com,+91-452-2345678,https://abc.com
"""

        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            f.write(csv_content)
            tmp_path = f.name

        try:
            result = CSVDeduplicator.import_csv_leads(tmp_path, dedup_by='email')

            # Should have 2 unique leads (3 rows - 1 duplicate)
            assert result['imported'] == 3
            assert result['deduplicated'] == 2
            assert result['removed'] == 1
            assert result['added_to_db'] == 2
        finally:
            os.unlink(tmp_path)


class TestWebRoutes:
    """Test web route responses."""

    def test_root_route(self):
        """Test that root route returns dashboard."""
        from fastapi.testclient import TestClient
        from app.main import app

        client = TestClient(app)
        response = client.get("/")
        assert response.status_code == 200
        assert "B2B Sales Autopilot" in response.text

    def test_health_route(self):
        """Test health check route."""
        from fastapi.testclient import TestClient
        from app.main import app

        client = TestClient(app)
        response = client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data['status'] == 'ok'

    def test_settings_route(self):
        """Test settings route."""
        from fastapi.testclient import TestClient
        from app.main import app

        client = TestClient(app)
        response = client.get("/settings")
        assert response.status_code == 200