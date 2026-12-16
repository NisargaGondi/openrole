"""Inbox sync: replies, bounces, sent dates, LinkedIn notices and job statuses from email."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from openrole.agents.inbox_sync import classify, extract_role, sync_inbox
from openrole.db.models import Company, Contact, Job, JobStatus, Outreach, OutreachChannel, OutreachStatus
from openrole.db.session import init_db, session_scope
from openrole.integrations.gmail_reader import MailMessage, MboxMailbox

ME = "me@school.edu"
NOW = datetime.now(timezone.utc)


def _msg(mid, sender, subject, text="", *, to=(ME,), name="", hours_ago=1.0):
    return MailMessage(id=mid, thread_id=f"t-{mid}", date=NOW - timedelta(hours=hours_ago), sender=sender,
                       sender_name=name, to=list(to), subject=subject, snippet=text[:200], text=text)


class FakeMailbox(MboxMailbox):
    """MboxMailbox's search semantics over in-memory messages."""

    def __init__(self, messages):
        self.account = ME
        self._messages = {m.id: m for m in messages}


# ---------------------------------------------------------------- rules on real phrasing


@pytest.mark.parametrize(("subject", "text", "expected"), [
    ("Update on your application to Legora – Security Engineer",
     "Hi Nisarga, Thank you for applying to the Security Engineer role at Legora. After reviewing your application, "
     "we have decided to move forward with other candidates whose experience more closely matches.", "rejection"),
    ("Anthropic Follow-Up for Red Team Engineer, Safeguards | Nisarga",
     "Thank you so much for your interest in Anthropic. After consideration, we have decided not to move forward "
     "with your application.", "rejection"),
    ("Your Application to Cogent Security, Nisarga",
     "Thank you for applying for the Agent Engineer - Forward Deployed at Cogent Security. Our hiring team is "
     "reviewing applications, and if we'd like to move forward, we'll reach out to schedule an interview.",
     "confirmation"),
    ("Next steps with Perpay", "We'd like to schedule a call with you. Please select a time: calendly.com/perpay/30",
     "interview"),
    ("Perpay coding assessment", "Please complete the HackerRank assessment within 5 days.", "assessment"),
    ("Thanks for applying to Mercor!", "If selected, you will receive a CodeSignal assessment.", "confirmation"),
    ("HIGH IMPORTANCE! PAYROLL ALERT: You have time entered but not submitted.", "", "ignore"),
    ("Security code for your application to Figma", "Your code is 123456", "ignore"),
    ("Your job application is incomplete!", "Finish your application to Rivian.", "incomplete"),
    ("Meeting Summary for Nisarga Gondi and Sisi Li", "Next steps: complete the take-home assessment.", "ignore"),
    ("Update on your application", "The position has been filled. Thank you for your interest.", "closure"),
    ("Update on your application", "We have filled the role and are no longer hiring for this position.", "closure"),
    ("Update on your application", "We have decided not to move forward with your application.", "rejection"),
])
def test_classify_real_email_phrasing(subject, text, expected):
    assert classify(_msg("x", "no-reply@ashbyhq.com", subject, text)) == expected


@pytest.mark.parametrize(("subject", "text", "role"), [
    ("Anthropic Follow-Up for Red Team Engineer, Safeguards | Nisarga", "", "Red Team Engineer, Safeguards"),
    ("Update on your application to Legora – Security Engineer", "", "Security Engineer"),
    ("We've received your application to Nooks! | Security Engineer", "", "Security Engineer"),
    ("Your Application to Cogent Security, Nisarga",
     "Thank you for applying for the Agent Engineer - Forward Deployed at Cogent Security.",
     "Agent Engineer - Forward Deployed"),
    ("Thank you for applying", "Thank you for applying to the Software Engineer, New Grad role at Perpay.",
     "Software Engineer, New Grad"),
    ("Thanks for Applying to Adobe", "We received your application for the R172085 2027 University Graduate - "
     "Machine Learning Engineer role. We look forward to it.", "2027 University Graduate - Machine Learning Engineer"),
    ("Thank you for Applying to Adobe", "Thank you for taking the time to apply for the R164904 Software Development "
     "Engineer role. We have received a lot of interest in this role.", "Software Development Engineer"),
    ("Docusign | Your Application", "Thank you for your application to the Software Engineer Intern position with us.",
     "Software Engineer Intern"),
    ("Qualcomm Application", "Thank you again for applying to Software Engineering Internship - Summer 2026 (3078849) "
     "and choosing Qualcomm as a prospective employer.", "Software Engineering Internship - Summer 2026"),
    ("Thanks for Considering Cisco", "Thank you for your interest in the AI Security Engineer (Req. 2024998). We "
     "appreciate the time.", "AI Security Engineer"),
    ("Cisco Application Status Update", "Thank you for applying to the FY26 Splunk Solutions Engineer Intern (Summer "
     "2026) (Req. 2007121) position at Cisco.", "FY26 Splunk Solutions Engineer Intern"),
    ("Thank you for your application to Figma", "We received your application for Software Engineer - Machine "
     "Learning, and we are delighted.", "Software Engineer - Machine Learning"),
    ("Your application to Cohere: Applied AI Engineer, Agents & Automations", "", "Applied AI Engineer, Agents & Automations"),
    ("Your application for University Grad Software Engineer 2027 (USA) at Pinterest", "",
     "University Grad Software Engineer 2027"),
    ("Thank you for your application!", "Thank you for taking the time to apply to the Software Engineer, New Grad "
     "(2027) role here at Harvey.", "Software Engineer, New Grad"),
    ("Thanks for applying to Pensar", "Your application for the Security Research Engineer job was submitted.",
     "Security Research Engineer"),
    ("Nisarga, we've received your application!", "Thank you for expressing an interest in New York Life by applying "
     "to Req 94760 - Associate - Full-Stack AI Engineer position.", "Associate - Full-Stack AI Engineer"),
    ("Thank you for applying to OpenAI", "Thank you for applying to OpenAI. Our team will review it for the role you "
     "applied to.", None),
    ("Application received", "x " * 900 + "Thank you for applying to DoorDash's Software Engineer I, Entry-Level - US "
     "role.", "Software Engineer I, Entry-Level - US"),
])
def test_extract_role(subject, text, role):
    assert extract_role(_msg("x", "no-reply@ashbyhq.com", subject, text), own_names={"Nisarga"}) == role


def test_negative_mail_does_not_attach_to_a_similar_role():
    from openrole.agents.inbox_sync import _job_for

    class Status:
        def __init__(self, value):
            self.value = value

    class Row:
        def __init__(self, title, status="applied", url=""):
            self.title = title
            self.status = Status(status)
            self.source_url = url
            self.apply_url = ""
            self.raw_payload = {}

    engineer = Row("Software Engineer")
    researcher = Row("Security Researcher")
    assert _job_for([engineer, researcher], "rejection", "Software Engineer") == (engineer, 1.0)
    chosen, score = _job_for([engineer, researcher], "rejection", "Engineer")
    assert chosen is engineer and score < 0.75
    assert _job_for([engineer, Row("Software Engineer")], "rejection", "Software Engineer") == (None, 0.0)
    chosen, score = _job_for([engineer], "rejection", None)
    assert chosen is engineer and score < 0.75
    chosen, score = _job_for([Row("Software Engineer", url="https://jobs.example/2024998")], "rejection", None, {"2024998"})
    assert score == 1.0


# ---------------------------------------------------------------- end to end on a seeded DB


def _seed():
    init_db()
    with session_scope() as s:
        acme = Company(name="Acme Robotics", domain="acme.com")
        # Real shape written by tools/mail_domain.py: a dict, not a string.
        legora = Company(name="Legora", domain="legora.com",
                         metadata_json={"mail_domain": {"domain": "legora.com", "website": "https://www.legora.com/"}})
        cogent = Company(name="Cogent Security", domain="cogent.security")
        perpay = Company(name="Perpay", domain="perpay.com")
        s.add_all([acme, legora, cogent, perpay])
        s.flush()
        jobs = {
            "acme": Job(company_id=acme.id, title="ML Engineer", description="x", status=JobStatus.APPLIED),
            "legora": Job(company_id=legora.id, title="Security Engineer", description="x", status=JobStatus.APPLIED),
            "cogent": Job(company_id=cogent.id, title="Forward Deployed Agent Engineer, Early Career",
                          description="x", status=JobStatus.DISCOVERED),
            "perpay": Job(company_id=perpay.id, title="Software Engineer, New Grad", description="x",
                          status=JobStatus.DISCOVERED),
        }
        s.add_all(jobs.values())
        s.flush()
        people = {
            "ana": Contact(company_id=acme.id, full_name="Ana Lee", email="ana@acme.com", metadata_json={}),
            "bo": Contact(company_id=acme.id, full_name="Bo Park", email="bo@acme.com", metadata_json={}),
            "cy": Contact(company_id=acme.id, full_name="Cy Diaz", email="cy@acme.com", metadata_json={}),
            "jane": Contact(company_id=acme.id, full_name="Jane Doe", linkedin_url="https://linkedin.com/in/jd",
                            metadata_json={}),
        }
        s.add_all(people.values())
        s.flush()
        out = {
            "ana": Outreach(contact_id=people["ana"].id, job_id=jobs["acme"].id, channel=OutreachChannel.EMAIL,
                            subject="ML at Acme", body="b", status=OutreachStatus.SENT, validation_notes={}),
            "bo": Outreach(contact_id=people["bo"].id, job_id=jobs["acme"].id, channel=OutreachChannel.EMAIL,
                           subject="Quick question about the ML team", body="b", status=OutreachStatus.DRAFT,
                           validation_notes={}),
            "cy": Outreach(contact_id=people["cy"].id, job_id=jobs["acme"].id, channel=OutreachChannel.EMAIL,
                           subject="Hello", body="b", status=OutreachStatus.SENT, validation_notes={}),
            "jane": Outreach(contact_id=people["jane"].id, job_id=jobs["acme"].id, channel=OutreachChannel.LINKEDIN,
                             body="b", status=OutreachStatus.SENT, validation_notes={}),
        }
        for row in out.values():
            row.created_at = NOW - timedelta(days=3)  # drafted before the mail below was sent
        s.add_all(out.values())
        s.commit()
        return {k: v.id for k, v in jobs.items()}, {k: v.id for k, v in out.items()}, people["cy"].id


def _mailbox():
    return FakeMailbox([
        _msg("s1", ME, "ML at Acme", to=("ana@acme.com",), hours_ago=30),
        _msg("s2", ME, "Quick question about the ML team", to=("bo@acme.com",), hours_ago=29),
        _msg("s3", ME, "Hello", to=("cy@acme.com",), hours_ago=28),
        _msg("r1", "ana@acme.com", "Re: ML at Acme", "Happy to chat! Thursday works.", name="Ana Lee", hours_ago=5),
        _msg("r2", "bo@acme.com", "Automatic reply: Quick question", "I am out of the office until Monday.",
             hours_ago=4),
        _msg("b1", "mailer-daemon@googlemail.com", "Delivery Status Notification (Failure)",
             "Your message wasn't delivered to cy@acme.com because the address couldn't be found.", hours_ago=27),
        _msg("li1", "invitations@linkedin.com", "Jane Doe accepted your invitation", hours_ago=20),
        _msg("li2", "messages-noreply@linkedin.com", "Jane Doe sent you a new message", hours_ago=10),
        _msg("a1", "no-reply@ashbyhq.com", "Update on your application to Legora – Security Engineer",
             "Thank you for applying to the Security Engineer role at Legora. We have decided to move forward "
             "with other candidates.", name="Legora Recruiting Team", hours_ago=3),
        _msg("a2", "no-reply@ashbyhq.com", "Your Application to Cogent Security, Nisarga",
             "Thank you for applying for the Agent Engineer - Forward Deployed at Cogent Security. If we'd like "
             "to move forward we'll reach out to schedule an interview.", name="Cogent Security Hiring Team",
             hours_ago=50),
        _msg("a3", "no-reply@ashbyhq.com", "Thank you for applying",
             "Thank you for applying to the Software Engineer, New Grad role at Perpay.", name="Perpay Hiring Team",
             hours_ago=48),
        _msg("a4", "no-reply@greenhouse-mail.io", "Thank you for applying to Zyxel Widgets",
             "Thank you for applying to the Data Engineer role at Zyxel Widgets.", hours_ago=40),
        _msg("p1", "cmu@myworkday.com", "PAYROLL ALERT: You have not submitted hours this week", hours_ago=2),
    ])


def test_dry_run_reports_but_writes_nothing():
    jobs, outs, _ = _seed()
    result = sync_inbox(apply=False, sources=[_mailbox()])
    assert [r["contact"] for r in result["replies"]] == ["Ana Lee", "Jane Doe"]
    with session_scope() as s:
        assert s.get(Outreach, outs["ana"]).status == OutreachStatus.SENT
        assert s.get(Job, jobs["legora"]).status == JobStatus.APPLIED


def test_sync_updates_outreach_linkedin_and_jobs():
    jobs, outs, cy = _seed()
    result = sync_inbox(apply=True, sources=[_mailbox()])

    with session_scope() as s:
        ana = s.get(Outreach, outs["ana"])
        assert ana.status == OutreachStatus.REPLIED
        assert ana.validation_notes["sent_at_source"] == "gmail"
        assert ana.validation_notes["reply"]["message_id"] == "r1"
        bo = s.get(Outreach, outs["bo"])  # sent by hand from Gmail; only an out-of-office came back
        assert bo.status == OutreachStatus.SENT and bo.validation_notes["marked_sent_by"] == "inbox_sync"
        cy_row = s.get(Outreach, outs["cy"])
        assert cy_row.status == OutreachStatus.NO_RESPONSE and "bounced_at" in cy_row.validation_notes
        assert s.get(Contact, cy).metadata_json["email_bounced"] is True
        jane = s.get(Outreach, outs["jane"])
        assert jane.status == OutreachStatus.REPLIED and "linkedin_accepted_at" in jane.validation_notes

        assert s.get(Job, jobs["legora"]).status == JobStatus.REJECTED
        perpay = s.get(Job, jobs["perpay"])
        assert perpay.status == JobStatus.APPLIED
        assert perpay.raw_payload["tracker"]["applied_detected_from"] == "email"
        cogent = s.get(Job, jobs["cogent"])  # similar but not the same title: recorded, not moved
        assert cogent.status == JobStatus.DISCOVERED
        assert cogent.raw_payload["email_signals"][0]["confidence"] == "possible"

    assert {c["change"] for c in result["status_changes"]} == {"applied->rejected", "discovered->applied"}
    assert [p["company"] for p in result["possible"]] == ["Cogent Security"]
    assert [u["from"] for u in result["unmatched"]] == ["no-reply@greenhouse-mail.io"]
    assert result["drafts_found_sent"] == 1 and result["bounces"][0]["email"] == "cy@acme.com"

    # Running again changes nothing and duplicates nothing.
    again = sync_inbox(apply=True, sources=[_mailbox()])
    assert again["status_changes"] == [] and again["replies"] == []
    with session_scope() as s:
        assert len(s.get(Job, jobs["legora"]).raw_payload["email_signals"]) == 1


def test_status_never_moves_backwards():
    jobs, _, _ = _seed()
    with session_scope() as s:
        s.get(Job, jobs["perpay"]).status = JobStatus.INTERVIEWING
        s.commit()
    sync_inbox(apply=True, sources=[_mailbox()])
    with session_scope() as s:
        assert s.get(Job, jobs["perpay"]).status == JobStatus.INTERVIEWING


def test_no_mailbox_connected_is_reported():
    assert sync_inbox(apply=True, sources=[])["error"].startswith("No mailbox connected")


class BrokenMailbox(FakeMailbox):
    def search(self, query, max_results=200):
        raise RuntimeError("Gmail access for old@school.edu expired or was revoked; reconnect")


def test_one_expired_mailbox_does_not_block_the_others():
    jobs, outs, _ = _seed()
    broken = BrokenMailbox([])
    broken.account = "old@school.edu"
    result = sync_inbox(apply=True, sources=[broken, _mailbox()])
    assert "error" not in result
    assert result["account_errors"][0]["account"] == "old@school.edu"
    with session_scope() as s:
        assert s.get(Job, jobs["legora"]).status == JobStatus.REJECTED

    only_broken = sync_inbox(apply=True, sources=[broken])
    assert only_broken["error"].startswith("Gmail access for old@school.edu expired")


def test_school_mail_is_never_read_as_employer_mail():
    from openrole.agents.inbox_sync import _home_domains

    assert {"andrew.cmu.edu", "cmu.edu"} <= _home_domains("me@andrew.cmu.edu")
    assert "edu" not in _home_domains("me@andrew.cmu.edu")
    jobs, _, _ = _seed()
    with session_scope() as s:
        cmu = Company(name="Carnegie Mellon University", domain="cmu.edu")
        s.add(cmu)
        s.flush()
        s.add(Job(company_id=cmu.id, title="Research Programmer", description="x", status=JobStatus.APPLIED))
        s.commit()
    box = FakeMailbox([_msg("c1", "registrar@cmu.edu", "Your application for graduation",
                            "We have decided not to move forward with the late fee waiver.", hours_ago=2)])
    box.account = "me@andrew.cmu.edu"
    result = sync_inbox(apply=True, sources=[box])
    assert result["status_changes"] == [] and result["unmatched"] == []


def test_location_tags_and_pipeline_prefixes_do_not_weaken_the_match():
    from openrole.agents.inbox_sync import _job_for

    class J:
        def __init__(self, title, status):
            self.title, self.status = title, JobStatus(status)

    cohere = J("Forward Deployed Engineer, Agentic Platform", "discovered")
    job, score = _job_for([cohere], "confirmation", "Forward Deployed Engineer, Agentic Platform (ET - Canada/US)")
    assert job is cohere and score == 1.0
    cogent = J("Forward Deployed Agent Engineer, Early Career", "discovered")
    assert _job_for([cogent], "confirmation", "Agent Engineer - Forward Deployed")[1] < 0.75  # a different role


def test_applications_made_outside_openrole_can_be_added_to_the_tracker():
    from openrole.agents.inbox_sync import extract_company, import_untracked, load_state

    assert extract_company(_msg("x", "no-reply@workablemail.com", "Thanks for applying to Pensar", name="Workable")) \
        == "Pensar"
    assert extract_company(_msg("x", "no-reply@ashbyhq.com", "Thank You for Applying", name="Harvey Hiring Team")) \
        == "Harvey"
    _seed()
    box = FakeMailbox([
        _msg("h1", "no-reply@ashbyhq.com", "Thank You for Applying to Harvey",
             "Thank you for applying to the Software Engineer, New Grad role at Harvey.", name="Harvey Hiring Team",
             hours_ago=90),
        _msg("h2", "no-reply@ashbyhq.com", "Thank you for your application!",
             "Unfortunately, we have decided not to move forward with your application.", name="Harvey Hiring Team",
             hours_ago=20),
        _msg("w1", "no-reply@workablemail.com", "Thanks for applying to Pensar",
             "We received your application for AI Security Engineer.", name="Workable", hours_ago=30),
    ])
    result = sync_inbox(apply=True, sources=[box])
    found = {(e["company"], e["role"], e["status"]) for e in result["untracked"]}
    assert ("Harvey", "Software Engineer, New Grad", "rejected") in found  # role-less rejection joined its role
    assert any(company == "Pensar" for company, _, _ in found)

    harvey = next(e for e in result["untracked"] if e["company"] == "Harvey")
    out = import_untracked([harvey["key"]])
    assert out["created"][0]["status"] == "rejected" and out["remaining"] == len(result["untracked"]) - 1
    with session_scope() as s:
        job = s.get(Job, out["created"][0]["job_id"])
        assert job.title == "Software Engineer, New Grad" and job.raw_payload["tracker"]["applied_detected_from"] == "email"
    assert all(e["company"] != "Harvey" for e in load_state()["untracked"])
    # Next sync matches the new job instead of listing it again.
    again = sync_inbox(apply=True, sources=[box])
    assert all(e["company"] != "Harvey" for e in again["untracked"])


def test_ats_address_names_the_employer_and_body_words_are_not_company_names():
    from openrole.agents.inbox_sync import _CompanyIndex, ats_tenant, extract_company

    assert ats_tenant("copart@myworkday.com") == "copart"
    assert ats_tenant("docusign+autoreply@talent.icims.com") == "docusign"
    assert ats_tenant("no-reply@ashbyhq.com") is None
    copart = _msg("x", "copart@myworkday.com", "Thank You for Your Interest",
                  "Thank you for your interest in the Software Engineering Intern position. Please check the box.")
    assert extract_company(copart) == "Copart"

    class C:
        def __init__(self, cid, name):
            self.id, self.name, self.domain, self.metadata_json = cid, name, None, {}

    index = _CompanyIndex.build([C("box", "Box"), C("adobe", "Adobe")])
    assert index.match(copart) is None  # not Box
    assert index.match(_msg("y", "adobe@myworkday.com", "Thanks for Applying", "")) == "adobe"
    boxed = _msg("z", "no-reply@ashbyhq.com", "Update", "Thank you for applying to Box. We have decided...")
    assert index.match(boxed) == "box"


def test_requisition_number_picks_the_exact_posting():
    from openrole.agents.inbox_sync import _job_for, req_ids

    class J:
        def __init__(self, title, url):
            self.title, self.source_url, self.apply_url, self.status = title, url, None, JobStatus.APPLIED

    ml = J("Machine Learning Engineer", "https://careers.adobe.com/us/en/job/R169938/Machine-Learning-Engineer")
    senior = J("Senior Machine Learning Engineer", "https://careers.adobe.com/us/en/job/R160087/Senior-ML-Engineer")
    msg = _msg("x", "adobe@myworkday.com", "Thank you for Applying to Adobe",
               "We received your application for the R160087 Senior Machine Learning Engineer role.")
    assert req_ids(msg) == {"r160087"}
    assert _job_for([ml, senior], "confirmation", "Machine Learning Engineer", req_ids(msg)) == (senior, 1.0)
    assert req_ids(_msg("y", "a@b.com", "x", "the AI Security Engineer (Req. 2024998).")) == {"2024998"}


def test_his_answer_after_a_reply_is_noticed():
    """He wrote back to Ana from Gmail after her reply: the Send page stops offering a reply draft."""
    _jobs, outs, _ = _seed()
    box = _mailbox()
    box._messages["s4"] = _msg("s4", ME, "Re: ML at Acme", "Thursday at 2 works.", to=("ana@acme.com",), hours_ago=2)
    sync_inbox(apply=True, sources=[box])
    with session_scope() as s:
        notes = s.get(Outreach, outs["ana"]).validation_notes
        assert notes["reply"]["message_id"] == "r1" and "reply_answered_at" in notes


def test_unanswered_reply_is_not_marked_answered():
    _jobs, outs, _ = _seed()
    sync_inbox(apply=True, sources=[_mailbox()])
    with session_scope() as s:
        assert "reply_answered_at" not in s.get(Outreach, outs["ana"]).validation_notes


def _auto_add_on(monkeypatch):
    from openrole.config import get_settings

    monkeypatch.setenv("INBOX_AUTO_ADD_APPLICATIONS", "true")
    get_settings.cache_clear()


def test_obvious_applications_are_added_by_themselves_and_undo_sticks(monkeypatch):
    from openrole.agents.inbox_sync import load_state, undo_auto_added

    _auto_add_on(monkeypatch)
    _seed()
    box = FakeMailbox([
        _msg("p1", "no-reply@workablemail.com", "Thanks for applying to Pensar",
             "We received your application for AI Security Engineer.", name="Workable", hours_ago=30),
        _msg("o1", "no-reply@ashbyhq.com", "Thank you for applying to Orbit",
             "Thanks for your interest in Orbit. We will review your application.",
             name="Orbit Hiring Team", hours_ago=10),
    ])
    result = sync_inbox(apply=True, sources=[box])
    added = [(a["company"], a["status"]) for a in result["auto_added"]]
    assert added == [("Pensar", "applied")]
    assert [e["company"] for e in result["untracked"]] == ["Orbit"]  # no role named: he decides
    batch = load_state()["auto_added"]["batch"]
    with session_scope() as s:
        job = s.query(Job).filter(Job.source_platform == "email").one()
        assert job.status == JobStatus.APPLIED and job.raw_payload["auto_added"]["batch"] == batch

    assert undo_auto_added(batch) == {"removed": 1, "kept": 0}
    assert {e["company"] for e in load_state()["untracked"]} == {"Pensar", "Orbit"}
    assert load_state()["auto_added"]["undone_at"]
    again = sync_inbox(apply=True, sources=[box])  # the same email is not added again
    assert again["auto_added"] == [] and {e["company"] for e in again["untracked"]} == {"Pensar", "Orbit"}
    with session_scope() as s:
        assert s.query(Job).filter(Job.source_platform == "email").count() == 0


def test_undo_keeps_a_role_he_already_worked_on(monkeypatch):
    from openrole.agents.inbox_sync import load_state, undo_auto_added

    _auto_add_on(monkeypatch)
    _seed()
    box = FakeMailbox([
        _msg("p1", "no-reply@workablemail.com", "Thanks for applying to Pensar",
             "We received your application for AI Security Engineer.", name="Workable", hours_ago=30),
    ])
    sync_inbox(apply=True, sources=[box])
    with session_scope() as s:
        s.query(Job).filter(Job.source_platform == "email").one().status = JobStatus.INTERVIEWING
    assert undo_auto_added(load_state()["auto_added"]["batch"]) == {"removed": 0, "kept": 1}


def test_look_alike_titles_wait_for_him():
    from openrole.agents.inbox_sync import split_obvious

    init_db()
    with session_scope() as s:
        acme = Company(name="Acme")
        s.add(acme)
        s.flush()
        s.add(Job(company_id=acme.id, title="Machine Learning Engineer", description="x",
                  status=JobStatus.APPLIED))
        s.flush()

        def entry(company, role):
            return {"key": f"{company}::{role}", "company": company, "company_id": None, "role": role,
                    "status": "applied", "first_at": "2026-12-01T10:00:00+00:00", "emails": []}

        entries = [
            entry("Acme", "2026 Intern - Machine Learning Engineer"),  # contains a tracked title
            entry("Beta", "AI Engineer I"), entry("Beta", "AI Engineer II"),  # different levels: both fine
            entry("Gamma", "Data Scientist"), entry("Gamma", "Data Scientist, Ads"),  # one application
            entry("Delta", None),  # no role named
        ]
        obvious, waiting = split_obvious(s, entries)
    assert [e["role"] for e in obvious] == ["AI Engineer I", "AI Engineer II"]
    assert len(waiting) == 4
