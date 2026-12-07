"""Read-only Gmail access for OpenRole (replies, bounces, employer emails).

OpenRole asks Google for one scope, ``gmail.readonly``: it can search and read
mail, and cannot send, delete, label or change anything. The token lives on
this Mac in ``data/secrets/`` (gitignored, mode 600). Several mailboxes can be
connected (``--label cmu``, ``--label personal``), for example when LinkedIn
notifications go to a different address than outreach.

Setup (once, by the account owner):
1. Google Cloud console: create a project, enable the Gmail API, configure the
   OAuth consent screen (add yourself as a test user), create an OAuth client
   of type "Desktop app", and save its JSON as
   ``data/secrets/gmail_oauth_client.json``.
2. ``python scripts/connect_gmail.py --label cmu`` opens Google's consent page
   in the browser; you sign in and allow "Read your email".

If the school's Google Workspace blocks the consent, export the mailbox as
.mbox (Google Takeout) and use :class:`MboxMailbox` instead; nothing leaves the
machine either way.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import mailbox
import os
import re
import secrets
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.header import decode_header, make_header
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Iterable, Protocol
from urllib.parse import parse_qs, urlencode, urlparse

import requests

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URI = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
_BODY_LIMIT = 6000


def secrets_dir() -> Path:
    from openrole.config import _REPO_ROOT

    path = _REPO_ROOT / "data" / "secrets"
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def client_file() -> Path:
    return secrets_dir() / "gmail_oauth_client.json"


def token_file(label: str) -> Path:
    safe = re.sub(r"[^a-z0-9_-]", "", (label or "primary").lower()) or "primary"
    return secrets_dir() / f"gmail_token_{safe}.json"


@dataclass
class MailMessage:
    id: str
    thread_id: str
    date: datetime
    sender: str  # lowercased address
    sender_name: str
    to: list[str]
    subject: str
    snippet: str
    text: str = ""  # plain text body, read locally, never stored
    labels: list[str] = field(default_factory=list)


class MailSource(Protocol):
    account: str

    def search(self, query: str, max_results: int = 200) -> list[str]: ...

    def message(self, message_id: str, *, body: bool = False) -> MailMessage | None: ...


# ---------------------------------------------------------------- parsing helpers


def _decode(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:  # noqa: BLE001
        return value


def _html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>", "\n", raw)
    raw = re.sub(r"(?i)</p>|</div>|</li>|</tr>|</h\d>", "\n\n", raw)
    return html.unescape(re.sub(r"<[^>]+>", " ", raw))


def _clean_text(text: str) -> str:
    """Plain text with soft line wraps joined ("decided not\n to move forward" reads as one phrase)."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\f\v]*\n[ \t\f\v]*", "\n", text)
    text = re.sub(r"(?<!\n)\n(?!\n)", " ", text)  # a single newline is a wrap; a blank line is a paragraph
    text = re.sub(r"\n{3,}", "\n\n", text)
    return re.sub(r"[ \t\f\v]+", " ", text).strip()[:_BODY_LIMIT]


def _b64(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")


def _gmail_body(payload: dict[str, Any]) -> str:
    plain: list[str] = []
    htmls: list[str] = []

    def walk(part: dict[str, Any]) -> None:
        mime = part.get("mimeType") or ""
        data = (part.get("body") or {}).get("data")
        if data and mime == "text/plain":
            plain.append(_b64(data))
        elif data and mime == "text/html":
            htmls.append(_b64(data))
        for child in part.get("parts") or []:
            walk(child)

    walk(payload or {})
    return _clean_text("\n".join(plain) if plain else _html_to_text("\n".join(htmls)))


def _parse_headers(headers: Iterable[dict[str, str]]) -> dict[str, str]:
    return {str(h.get("name") or "").lower(): str(h.get("value") or "") for h in headers or []}


def _addresses(value: str) -> list[str]:
    return [addr.lower() for _, addr in getaddresses([value or ""]) if addr]


# ---------------------------------------------------------------- Gmail API mailbox


class GmailMailbox:
    """One connected Gmail account, read-only."""

    def __init__(self, label: str = "primary"):
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2.credentials import Credentials

        self.label = label
        self._path = token_file(label)
        if not self._path.is_file():
            raise RuntimeError(f"Gmail account '{label}' is not connected (run scripts/connect_gmail.py)")
        info = json.loads(self._path.read_text())
        self.account = str(info.get("email") or label)
        self._creds = Credentials.from_authorized_user_info(info, SCOPES)
        self._session = AuthorizedSession(self._creds)
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[bool, MailMessage]] = {}  # id -> (has body, message); one sync reads a mail once

    def _get(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        from google.auth.exceptions import RefreshError

        reconnect = (f"Gmail access for {self.account} expired or was revoked; reconnect with "
                     f"scripts/connect_gmail.py --label {self.label}")
        for attempt in range(5):
            try:
                response = self._session.get(url, params=params, timeout=30)
            except RefreshError as exc:  # e.g. 7-day refresh tokens while the consent screen is in "Testing"
                raise RuntimeError(reconnect) from exc
            if response.status_code == 401:
                raise RuntimeError(reconnect)
            if not _retryable(response) or attempt == 4:
                break
            retry_after = response.headers.get("Retry-After", "")
            if retry_after.isdigit():
                time.sleep(float(retry_after))
            elif response.status_code in (403, 429):  # Gmail's quota is per user per minute: wait the window out
                time.sleep(61.0)
            else:
                time.sleep(2.0 ** attempt)
        response.raise_for_status()
        self._save_if_refreshed()
        return response.json()

    def _save_if_refreshed(self) -> None:
        with self._lock:
            info = json.loads(self._path.read_text())
            if self._creds.token and info.get("token") != self._creds.token:
                info["token"] = self._creds.token
                info["expiry"] = self._creds.expiry.isoformat() if self._creds.expiry else None
                _write_secret(self._path, info)

    def search(self, query: str, max_results: int = 200) -> list[str]:
        ids: list[str] = []
        token = None
        while len(ids) < max_results:
            params: dict[str, Any] = {"q": query, "maxResults": min(100, max_results - len(ids))}
            if token:
                params["pageToken"] = token
            data = self._get(f"{API}/messages", params)
            ids.extend(m["id"] for m in data.get("messages") or [])
            token = data.get("nextPageToken")
            if not token:
                break
        return ids

    def message(self, message_id: str, *, body: bool = False) -> MailMessage | None:
        cached = self._cache.get(message_id)
        if cached and (cached[0] or not body):
            return cached[1]
        params: dict[str, Any] = {"format": "full"} if body else {
            "format": "metadata", "metadataHeaders": ["From", "To", "Cc", "Subject", "Date"]}
        try:
            data = self._get(f"{API}/messages/{message_id}", params)
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 404:  # deleted between search and read
                return None
            raise  # anything else must surface, or a reply could be silently missed
        msg = self._parse(data, message_id, body=body)
        self._cache[message_id] = (body, msg)
        return msg

    @staticmethod
    def _parse(data: dict[str, Any], message_id: str, *, body: bool) -> MailMessage:
        payload = data.get("payload") or {}
        headers = _parse_headers(payload.get("headers") or [])
        name, sender = parseaddr(headers.get("from", ""))
        when = datetime.fromtimestamp(int(data.get("internalDate") or 0) / 1000, tz=timezone.utc)
        return MailMessage(
            id=data.get("id") or message_id,
            thread_id=data.get("threadId") or "",
            date=when,
            sender=sender.lower(),
            sender_name=_decode(name),
            to=_addresses(headers.get("to", "")) + _addresses(headers.get("cc", "")),
            subject=_decode(headers.get("subject", "")),
            snippet=html.unescape(data.get("snippet") or ""),
            text=_gmail_body(payload) if body else "",
            labels=list(data.get("labelIds") or []),
        )


# ---------------------------------------------------------------- .mbox fallback


class MboxMailbox:
    """A local .mbox export (Google Takeout), for when OAuth is blocked.

    Supports the Gmail operators the sync uses: from:, to:, in:sent, after:,
    and OR-groups of addresses or domains.
    """

    def __init__(self, path: str | Path, account: str):
        self.account = account.lower()
        self._messages: dict[str, MailMessage] = {}
        for index, msg in enumerate(mailbox.mbox(str(path))):
            name, sender = parseaddr(_decode(msg.get("From")))
            try:
                when = parsedate_to_datetime(msg.get("Date"))
                when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
            except Exception:  # noqa: BLE001
                continue
            body_parts: list[str] = []
            html_parts: list[str] = []
            for part in msg.walk():
                if part.get_content_maintype() == "multipart":
                    continue
                payload = part.get_payload(decode=True) or b""
                text = payload.decode(part.get_content_charset() or "utf-8", "replace")
                (body_parts if part.get_content_type() == "text/plain" else html_parts).append(text)
            text = _clean_text("\n".join(body_parts) if body_parts else _html_to_text("\n".join(html_parts)))
            labels = [x.strip() for x in str(msg.get("X-Gmail-Labels") or "").split(",") if x.strip()]
            mid = str(msg.get("Message-ID") or f"mbox-{index}")
            self._messages[mid] = MailMessage(
                id=mid, thread_id=str(msg.get("X-GM-THRID") or mid), date=when, sender=sender.lower(),
                sender_name=name, to=_addresses(str(msg.get("To") or "")) + _addresses(str(msg.get("Cc") or "")),
                subject=_decode(msg.get("Subject")), snippet=text[:200], text=text, labels=labels,
            )

    def search(self, query: str, max_results: int = 200) -> list[str]:
        q = query.lower()
        after = re.search(r"after:(\d{4})/(\d{1,2})/(\d{1,2})", q)
        since = datetime(int(after[1]), int(after[2]), int(after[3]), tzinfo=timezone.utc) if after else None

        def terms(op: str, *, negated: bool = False) -> list[str]:
            lead = "-" if negated else r"(?<!-)"
            match = re.search(rf"{lead}{op}:\(([^)]*)\)|{lead}{op}:(\S+)", q)
            if not match:
                return []
            return [t for t in re.split(r"\s+or\s+|\s+", match[1] or match[2]) if t and t != "or"]

        # Free-word groups such as "(application OR interview)" are not applied here:
        # the classifier filters job mail afterwards, and an export has no quota to save.
        froms, tos, not_froms = terms("from"), terms("to"), terms("from", negated=True)
        sent, not_sent = bool(re.search(r"(?<!-)in:sent", q)), "-in:sent" in q
        hits = []
        for mid, m in sorted(self._messages.items(), key=lambda kv: kv[1].date):
            if since and m.date < since:
                continue
            if (sent and m.sender != self.account) or (not_sent and m.sender == self.account):
                continue
            if froms and not any(t in m.sender for t in froms):
                continue
            if any(t in m.sender for t in not_froms):
                continue
            if tos and not any(any(t in addr for addr in m.to) for t in tos):
                continue
            hits.append(mid)
        return hits[:max_results]

    def message(self, message_id: str, *, body: bool = False) -> MailMessage | None:
        return self._messages.get(message_id)


# ---------------------------------------------------------------- OAuth connect (loopback + PKCE)


def _retryable(response: Any) -> bool:
    """Gmail signals per-user rate limits as 429 or as 403 with a rate-limit reason."""
    if response.status_code == 429 or response.status_code >= 500:
        return True
    if response.status_code == 403:
        return "ratelimitexceeded" in response.text.lower()  # rateLimitExceeded, userRateLimitExceeded
    return False


def _write_secret(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data, indent=2))
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def connected_accounts() -> list[dict[str, str]]:
    out = []
    for path in sorted(secrets_dir().glob("gmail_token_*.json")):
        try:
            info = json.loads(path.read_text())
        except Exception:  # noqa: BLE001
            continue
        out.append({"label": path.stem.removeprefix("gmail_token_"), "email": str(info.get("email") or "")})
    return out


def open_mailboxes() -> list[GmailMailbox]:
    return [GmailMailbox(a["label"]) for a in connected_accounts()]


def connect_account(label: str = "primary", *, open_browser: bool = True, timeout: int = 300) -> dict[str, str]:
    """Run Google's consent flow in the browser and store a read-only token."""
    import requests

    path = client_file()
    if not path.is_file():
        raise RuntimeError(f"Save the Desktop OAuth client JSON as {path} first.")
    raw = json.loads(path.read_text())
    client = raw.get("installed") or raw.get("web") or raw
    client_id, client_secret = client["client_id"], client.get("client_secret", "")

    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    result: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            params = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            if params.get("state") == state:
                result.update(params)
            ok = "code" in params and params.get("state") == state
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            message = "OpenRole can now read this mailbox (read-only). You can close this tab." if ok else \
                "OpenRole did not get access. You can close this tab and try again."
            self.wfile.write(f"<p style='font-family:sans-serif'>{message}</p>".encode())

        def log_message(self, *_args):  # quiet
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    redirect = f"http://127.0.0.1:{server.server_port}"
    url = AUTH_URI + "?" + urlencode({
        "client_id": client_id, "redirect_uri": redirect, "response_type": "code", "scope": " ".join(SCOPES),
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
        # select_account: always show Google's account picker, since several mailboxes can be connected.
        "access_type": "offline", "prompt": "consent select_account",
    })
    print("Opening Google's consent page. If it does not open, visit:\n" + url, flush=True)
    if open_browser:
        webbrowser.open(url)
    deadline = time.monotonic() + timeout
    while "code" not in result and "error" not in result:  # ignore stray requests such as /favicon.ico
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        server.timeout = remaining
        server.handle_request()
    server.server_close()
    if "code" not in result:
        raise RuntimeError(f"No authorization code received ({result.get('error') or 'timed out'}).")

    response = requests.post(TOKEN_URI, data={
        "code": result["code"], "client_id": client_id, "client_secret": client_secret,
        "redirect_uri": redirect, "grant_type": "authorization_code", "code_verifier": verifier,
    }, timeout=30)
    response.raise_for_status()
    token = response.json()
    if "refresh_token" not in token:
        raise RuntimeError("Google returned no refresh token; remove OpenRole's access in your Google account and retry.")
    granted = set(str(token.get("scope") or "").split())
    if granted - set(SCOPES):
        raise RuntimeError(f"Unexpected scopes granted: {sorted(granted - set(SCOPES))}")
    profile = requests.get(f"{API}/profile", headers={"Authorization": f"Bearer {token['access_token']}"}, timeout=30)
    profile.raise_for_status()
    email = str(profile.json().get("emailAddress") or "")
    for other in connected_accounts():
        if other["email"].lower() == email.lower() and other["label"] != label:
            raise RuntimeError(f"{email} is already connected as '{other['label']}'. "
                               "Run again and pick the other Google account.")
    _write_secret(token_file(label), {
        "token": token["access_token"], "refresh_token": token["refresh_token"], "token_uri": TOKEN_URI,
        "client_id": client_id, "client_secret": client_secret, "scopes": SCOPES, "email": email,
    })
    return {"label": label, "email": email}
