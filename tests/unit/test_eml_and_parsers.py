from email.message import EmailMessage

import pytest

from jobagent.ingest.eml import EmlError, read_alert
from jobagent.ingest.parsers.base import AlertJob, ParseResult, ParserRegistry


def message(*, text=None, html=None, subject="Jobs for you") -> bytes:
    msg = EmailMessage()
    msg["From"] = "Alerts <alerts@linkedin.com>"
    msg["To"] = "reader@example.test"
    msg["Subject"] = subject
    if text is not None:
        msg.set_content(text)
        if html is not None:
            msg.add_alternative(html, subtype="html")
    elif html is not None:
        msg.set_content(html, subtype="html")
    return msg.as_bytes()


def test_multipart_alternative_gives_both_bodies():
    body = read_alert(message(text="plain job list", html="<p>html job list</p>"))

    assert body.text.strip() == "plain job list"
    assert "html job list" in body.html


def test_html_only_and_text_only():
    assert read_alert(message(html="<b>only html</b>")).text is None
    assert read_alert(message(text="only text")).html is None


def test_non_ascii_bodies_are_decoded():
    body = read_alert(message(text="後端工程師 – Taipei"))

    assert "後端工程師" in body.text


def test_a_message_without_a_body_is_refused():
    msg = EmailMessage()
    msg["From"] = "a@linkedin.com"
    msg["Subject"] = "no body"

    with pytest.raises(EmlError, match="no text or HTML body"):
        read_alert(msg.as_bytes())


@pytest.mark.parametrize("raw", [b"", b"\x00\x01\x02", b"not an email at all"])
def test_garbage_does_not_crash(raw):
    try:
        body = read_alert(raw)
    except EmlError as exc:
        assert "SECRET" not in str(exc)
    else:  # a bare line parses as a message with a text body; that is fine
        assert body.text is not None or body.html is not None


def test_whitespace_only_bodies_count_as_missing():
    with pytest.raises(EmlError):
        read_alert(message(text="   \n  "))


def test_huge_bodies_are_cut():
    body = read_alert(message(text="x" * 3_000_000))

    assert len(body.text) <= 2_000_000


class _Parser:
    def __init__(self, source, domains):
        self.name, self.version, self.source = f"{source}_parser", "1", source
        self._domains = domains

    def matches(self, sender_domain: str) -> bool:
        return sender_domain in self._domains or any(
            sender_domain.endswith("." + d) for d in self._domains
        )

    def parse(self, html, text):
        return ParseResult([AlertJob("t", "c", "https://example.com/1")])


def test_registry_picks_the_first_matching_parser_then_the_fallback():
    linkedin, indeed, fallback = (
        _Parser("linkedin", {"linkedin.com"}),
        _Parser("indeed", {"indeed.com"}),
        _Parser("fallback", set()),
    )
    registry = ParserRegistry([linkedin, indeed], fallback)

    assert registry.for_sender("linkedin.com") is linkedin
    assert registry.for_sender("e.linkedin.com") is linkedin
    assert registry.for_sender("mail.indeed.com") is indeed
    assert registry.for_sender("other.example") is fallback
    assert ParserRegistry([linkedin]).for_sender("other.example") is None
    assert ParserRegistry().for_sender("linkedin.com") is None
