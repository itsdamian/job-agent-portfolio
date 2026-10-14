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


def metadata(sender: str | None, internal_ms: int | str | None = 1_760_000_000_000) -> tuple:
    headers = [] if sender is None else [{"name": "From", "value": sender}]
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
