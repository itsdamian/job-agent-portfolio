"""Read the bodies out of a stored alert email (.eml)."""

from dataclasses import dataclass
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser

MAX_BODY_CHARS = 2_000_000


class EmlError(ValueError):
    """The message cannot be read. Messages never contain email content."""


@dataclass(frozen=True, slots=True)
class AlertBody:
    html: str | None
    text: str | None


def read_alert(raw: bytes) -> AlertBody:
    """HTML and plain-text bodies of an RFC 822 message; either may be None."""
    try:
        message = BytesParser(policy=policy.default).parsebytes(raw)
    except Exception:  # the email package raises many kinds on hostile input
        raise EmlError("the message cannot be parsed") from None
    if not isinstance(message, EmailMessage):
        raise EmlError("the message cannot be parsed")
    html = _body(message, "html")
    text = _body(message, "plain")
    if html is None and text is None:
        raise EmlError("the message has no text or HTML body")
    return AlertBody(html, text)


def _body(message: EmailMessage, kind: str) -> str | None:
    try:
        part = message.get_body(preferencelist=(kind,))
        if part is None or part.get_content_type() != f"text/{kind}":
            return None
        content = part.get_content()
    except Exception:  # unknown charsets, broken encodings
        return None
    if not isinstance(content, str) or not content.strip():
        return None
    return content[:MAX_BODY_CHARS]
