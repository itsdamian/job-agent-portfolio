# ruff: noqa: E501
"""Scripted Gmail API: the real googleapiclient (bundled discovery document), fake HTTP.

googleapiclient's own HttpMockSequence answers requests in order and records them, so tests
can assert exactly which calls the client made. No network is involved.
"""

import base64
import json
from datetime import UTC, datetime
from email.message import EmailMessage
from urllib.parse import parse_qs, urlsplit

from googleapiclient.discovery import build
from googleapiclient.http import HttpMockSequence

ALERT_FROM = "LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>"


def reply(payload: dict | str, status: int = 200) -> tuple[dict, str]:
    body = payload if isinstance(payload, str) else json.dumps(payload)
    return {"status": str(status), "content-type": "application/json"}, body


def message_list(ids: list[str], next_token: str | None = None) -> tuple[dict, str]:
    payload: dict = {"resultSizeEstimate": len(ids)}
    if ids:
        payload["messages"] = [{"id": i, "threadId": f"t{i}"} for i in ids]
    if next_token:
        payload["nextPageToken"] = next_token
    return reply(payload)


def auth_results(
    domain: str = "linkedin.com", result: str = "pass", server: str = "mx.google.com"
) -> str:
    """The Authentication-Results header Gmail writes (its own, topmost)."""
    return (
        f"{server}; dkim={result} header.i=@{domain} header.s=s1 header.b=AbCdEf; "
        f"spf=pass (google.com: domain of bounce@{domain} designates 1.2.3.4 as permitted sender) "
        f"smtp.mailfrom=bounce@{domain}; dmarc=pass (p=REJECT sp=REJECT dis=NONE) header.from={domain}"
    )


AUTO = object()


def metadata(
    sender: str | None,
    internal_ms: int | str | None = 1_760_000_000_000,
    auth: object = AUTO,
    extra_headers: list[dict] | None = None,
) -> tuple[dict, str]:
    """A messages.get(format=metadata) answer. ``auth`` is the Authentication-Results value:
    by default a DKIM pass for the sender's domain; None leaves the header out."""
    headers: list[dict] = []
    if auth is AUTO:
        domain = (sender or "").rpartition("@")[2].rstrip(">").strip().lower() or "linkedin.com"
        auth = auth_results(domain)
    if auth is not None:
        headers.append({"name": "Authentication-Results", "value": auth})
    if sender is not None:
        headers.append({"name": "From", "value": sender})
    headers.extend(extra_headers or [])
    payload: dict = {"id": "x", "payload": {"headers": headers}}
    if internal_ms is not None:
        payload["internalDate"] = str(internal_ms)
    return reply(payload)


def raw_message(subject: str = "5 new jobs for you", sender: str = ALERT_FROM) -> bytes:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = "reader@example.test"
    msg["Subject"] = subject
    msg.set_content("Backend Engineer at Acme\nhttps://www.linkedin.com/jobs/view/3912345678")
    return msg.as_bytes()


def raw(data: bytes) -> tuple[dict, str]:
    return reply({"id": "x", "raw": base64.urlsafe_b64encode(data).decode().rstrip("=")})


def service(*replies: tuple[dict, str]):
    http = HttpMockSequence(list(replies))
    return build("gmail", "v1", http=http, cache_discovery=False), http


def calls(http: HttpMockSequence) -> list[tuple[str, str, dict]]:
    """(method, path, query) of every request sent, in order."""
    out = []
    for uri, method, _body, _headers in http.request_sequence:
        parts = urlsplit(uri)
        out.append((method, parts.path, {k: v[0] for k, v in parse_qs(parts.query).items()}))
    return out


def millis(moment: datetime) -> int:
    return int(moment.astimezone(UTC).timestamp() * 1000)
