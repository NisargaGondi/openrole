"""GmailMailbox: rate-limit retries, strict error handling, one read per message."""

from __future__ import annotations

import json

import pytest
import requests

from openrole.integrations import gmail_reader
from openrole.integrations.gmail_reader import GmailMailbox


class _Resp:
    def __init__(self, status, payload=None, text=""):
        self.status_code, self._payload, self.headers = status, payload or {}, {}
        self.text = text or json.dumps(self._payload)

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}", response=self)


class _Session:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        return self.responses.pop(0)


MSG = {"id": "m1", "threadId": "t1", "internalDate": "1700000000000", "snippet": "hi",
       "payload": {"headers": [{"name": "From", "value": "Ana <ana@acme.com>"}, {"name": "Subject", "value": "Re: hi"}]}}


@pytest.fixture
def mailbox(monkeypatch):
    box = GmailMailbox.__new__(GmailMailbox)
    box.label, box.account = "cmu", "me@school.edu"
    box._cache, box._lock = {}, __import__("threading").Lock()
    box._save_if_refreshed = lambda: None
    monkeypatch.setattr(gmail_reader.time, "sleep", lambda _s: None)
    return box


def test_rate_limited_requests_are_retried(mailbox):
    limited = _Resp(403, text='{"error": {"errors": [{"reason": "rateLimitExceeded"}]}}')
    mailbox._session = _Session([limited, _Resp(429), _Resp(200, MSG)])
    assert mailbox.message("m1").sender == "ana@acme.com"
    assert len(mailbox._session.calls) == 3


def test_deleted_message_is_skipped_but_other_errors_surface(mailbox):
    mailbox._session = _Session([_Resp(404)])
    assert mailbox.message("gone") is None
    mailbox._session = _Session([_Resp(403, text='{"error": {"reason": "insufficientPermissions"}}')])
    with pytest.raises(requests.HTTPError):
        mailbox.message("m2")


def test_each_message_is_read_once_per_sync(mailbox):
    mailbox._session = _Session([_Resp(200, MSG)])
    first = mailbox.message("m1")
    assert mailbox.message("m1") is first  # metadata from cache
    mailbox._session = _Session([_Resp(200, MSG)])
    mailbox.message("m1", body=True)  # body needs a full read once
    mailbox.message("m1", body=True)
    mailbox.message("m1")
    assert len(mailbox._session.calls) == 1


def test_soft_wrapped_plain_text_reads_as_sentences():
    from openrole.integrations.gmail_reader import _clean_text

    wrapped = "we received your application for the R160087 Senior \n Machine Learning Engineer role.\r\n\r\nBest,\nAdobe"
    assert _clean_text(wrapped) == ("we received your application for the R160087 Senior Machine Learning Engineer "
                                    "role.\n\nBest, Adobe")
