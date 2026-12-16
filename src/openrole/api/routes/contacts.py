"""Contact actions: delete, CareerShift email fetch, manual email / send flags."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from openrole.api.activity_store import log as act_log
from openrole.db.repository import (
    apply_careershift_email,
    delete_contact,
    update_contact_outreach_flags,
    update_outreach_status,
)
from openrole.db.models import Contact, Outreach, OutreachStatus
from openrole.db.session import session_scope
from openrole.scrapers import careershift_client

router = APIRouter(tags=["contacts"])


class CareerShiftFetchBody(BaseModel):
    preview: bool = False
    company_name: str | None = None


class ContactPatchBody(BaseModel):
    """Manual CareerShift email override and/or send-email opt-in."""

    careershift_email: str | None = Field(
        default=None,
        description="Set to an address to save, or empty string to clear.",
    )
    send_email_enabled: bool | None = None


class OutreachStatusBody(BaseModel):
    status: str


@router.delete("/contacts/{contact_id}")
def remove_contact(contact_id: str):
    with session_scope() as session:
        c = session.get(Contact, contact_id)
        name = c.full_name if c else contact_id[:8]
        if not delete_contact(session, contact_id):
            raise HTTPException(404, "Contact not found")
    act_log(f"Deleted contact {name}", level="warn", icon="alert")
    return {"deleted": True, "contact_id": contact_id}


@router.patch("/contacts/{contact_id}")
def patch_contact(contact_id: str, body: ContactPatchBody):
    """Manually set CareerShift email and/or toggle send-email for Cursor sends."""
    if body.careershift_email is None and body.send_email_enabled is None:
        raise HTTPException(400, "Provide careershift_email and/or send_email_enabled")

    with session_scope() as session:
        contact = session.get(Contact, contact_id)
        if not contact:
            raise HTTPException(404, "Contact not found")
        display_name = contact.full_name or contact_id[:8]

        if body.careershift_email is not None:
            raw = body.careershift_email.strip()
            if not raw:
                meta = dict(contact.metadata_json or {})
                meta.pop("careershift_email", None)
                meta.pop("careershift_email_manual", None)
                meta.pop("careershift_email_fetched_at", None)
                contact.metadata_json = meta
                session.flush()
                act_log(f"Cleared CareerShift email for {display_name}", level="warn", icon="alert")
            else:
                saved = apply_careershift_email(
                    session,
                    contact_id,
                    email=raw,
                    manual=True,
                )
                if not saved:
                    raise HTTPException(400, "Invalid email address")
                act_log(f"Manual CareerShift email saved for {display_name}", level="ok", icon="check")

        if body.send_email_enabled is not None:
            update_contact_outreach_flags(
                session,
                contact_id,
                send_email_enabled=body.send_email_enabled,
            )
            state = "on" if body.send_email_enabled else "off"
            act_log(f"Send email {state} for {display_name}", level="ok", icon="check")

        meta = dict(contact.metadata_json or {})
        return {
            "contact_id": contact_id,
            "careershift_email": meta.get("careershift_email"),
            "send_email_enabled": bool(meta.get("send_email_enabled")),
        }


@router.post("/contacts/{contact_id}/careershift-email")
def fetch_careershift_email(contact_id: str, body: CareerShiftFetchBody | None = None):
    with session_scope() as session:
        contact = session.get(Contact, contact_id)
        if not contact:
            raise HTTPException(404, "Contact not found")
        full_name = contact.full_name or ""
        title = contact.title
        previous_email = (contact.metadata_json or {}).get("careershift_email")
        display_name = contact.full_name or contact_id[:8]
        company_name = body.company_name if body and body.company_name else None
        if not company_name and contact.company_id:
            from openrole.db.models import Company

            company = session.get(Company, contact.company_id)
            company_name = company.name if company else None

    if not company_name:
        raise HTTPException(400, "company_name required")

    act_log(f"CareerShift fetch for {display_name}…", icon="radar")
    result = careershift_client.fetch_contact_email(
        company_name=company_name,
        full_name=full_name,
        title=title,
    )
    if body and body.preview and not result.get("ok"):
        return {"preview": True, "matched": False, "reason": result.get("error"), "trace": result.get("trace", [])}
    if not result.get("ok"):
        act_log(result.get("error", "CareerShift failed"), level="err", icon="alert")
        raise HTTPException(502, result.get("error", "CareerShift fetch failed"))

    with session_scope() as session:
        current = session.get(Contact, contact_id)
        if not current or (current.metadata_json or {}).get("careershift_email") != previous_email:
            raise HTTPException(409, "The contact changed during lookup. Refresh to see the latest address.")
        if body and body.preview:
            from openrole.db.repository import email_matches_company_domain

            domain = current.company.domain if current.company else None
            matched = not domain or email_matches_company_domain(result["email"], domain, company_name)
            return {"preview": True, "matched": matched, "domain_match": matched,
                    "matches_saved": previous_email == result["email"], "trace": result.get("trace", [])}
        saved = apply_careershift_email(
            session,
            contact_id,
            email=result["email"],
            fields=result.get("fields"),
        )
        if not saved:
            raise HTTPException(500, "Could not save email")
        accepted = (saved.metadata_json or {}).get("careershift_email") == result["email"]
    if not accepted:
        message = "The address did not match the employer’s domain. Your saved address was left unchanged."
        act_log(message, level="warn", icon="alert")
        raise HTTPException(422, message)
    act_log(f"CareerShift email saved for {display_name}", level="ok", icon="check")
    return {"email": result["email"], "contact_id": contact_id}


@router.delete("/outreach/{outreach_id}")
def remove_outreach(outreach_id: str):
    from sqlalchemy import delete as sql_delete


    with session_scope() as session:
        row = session.get(Outreach, outreach_id)
        if not row:
            raise HTTPException(404, "Draft not found")
        if row.status in (OutreachStatus.SENT, OutreachStatus.REPLIED, OutreachStatus.NO_RESPONSE):
            # Sent history is what stops a second message to the same person.
            raise HTTPException(409, "This message was already sent, so it stays in your history.")
        session.execute(sql_delete(Outreach).where(Outreach.id == outreach_id))
    act_log(f"Deleted outreach draft {outreach_id[:8]}…", level="warn", icon="alert")
    return {"deleted": True, "outreach_id": outreach_id}


@router.patch("/outreach/{outreach_id}/status")
def patch_outreach_status(outreach_id: str, body: OutreachStatusBody):
    with session_scope() as session:
        try:
            row = update_outreach_status(session, outreach_id, body.status)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
    act_log(f"Outreach {outreach_id[:8]}… → {body.status}", level="ok", icon="check")
    return {"outreach_id": outreach_id, "status": row.status.value}
