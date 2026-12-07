"""Tests for company email pattern learning from CareerShift examples."""

from openrole.db.models import Company, Contact
from openrole.db.repository import infer_email_local_pattern, list_careershift_email_examples
from openrole.db.session import init_db, session_scope


def test_infer_email_local_pattern():
    assert infer_email_local_pattern("Sana Dorani", "sdorani@netflix.com", "netflix.com") == "flast@domain"
    assert infer_email_local_pattern("Pat Lee", "pat.lee@acme.com", "acme.com") == "first.last@domain"


def test_list_careershift_email_examples(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    init_db()
    with session_scope() as session:
        co = Company(name="Netflix", domain="netflix.com")
        session.add(co)
        session.flush()
        session.add(
            Contact(
                company_id=co.id,
                full_name="Sana Dorani",
                email="sdorani@netflix.com",
                metadata_json={
                    "careershift_email": "sdorani@netflix.com",
                    "careershift_email_fetched_at": "2026-06-25T00:00:00+00:00",
                },
            )
        )
        session.commit()
        examples = list_careershift_email_examples(session, company_id=co.id)
    assert len(examples) == 1
    assert examples[0]["email"] == "sdorani@netflix.com"
    assert examples[0]["pattern"] == "flast@domain"
