"""Job-link normalisation and source-side job IDs (plan D5, risk R14). Pure string work.

Alert emails link to jobs through tracking parameters and click-tracking wrappers. This
module turns such a link into a stable form and pulls out the source's own job ID:

- LinkedIn: ``/jobs/view/<id>`` (also ``/comm/jobs/view/...`` and ``...-<id>`` slugs) or the
  ``currentJobId`` query parameter.
- Indeed: the ``jk`` parameter (16 hex characters), or ``vjk`` as a fallback. It can sit on
  the outer link or inside a URL-encoded inner link of a tracking wrapper; inner links are
  searched up to ``MAX_DEPTH`` levels deep. Links in Indeed's alert mail look like
  ``https://cts.indeed.com/v3/<token>/<signature>``: the token is base64url of a gzip-compressed
  JSON object whose ``"u"`` is the real link. It is decoded here, offline (size-limited, so a
  hostile token cannot expand into memory), and its link searched like any inner link.

Nothing here touches the network and no redirect is ever followed: a wrapper whose job ID
is not written in the URL itself simply yields no ID, and the caller falls back to the
normalised URL (and later to company + title de-duplication).

Error messages never contain the URL: tracking links carry personal tokens.
"""

import base64
import binascii
import json
import re
import zlib
from dataclasses import dataclass
from typing import Literal
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

Source = Literal["linkedin", "indeed"]

MAX_URL_LENGTH = 4096
# Wrapper nesting we are willing to look through; deeper links are treated as opaque.
MAX_DEPTH = 3
_MAX_QUERY_FIELDS = 100
# Indeed's click-tracking token: the longest seen in real mail is about 1,300 characters.
MAX_CTS_TOKEN_LENGTH = 3000
MAX_CTS_DECODED_BYTES = 16 * 1024  # decompressed size; real tokens are about 1 KB
_CTS_PATH = re.compile(r"^/v3/([A-Za-z0-9_-]+)={0,2}/[A-Za-z0-9_=-]+/?$")

_LINKEDIN_HOST = re.compile(r"(?:^|\.)linkedin\.com$")
# indeed.com and country sites: tw.indeed.com, www.indeed.co.uk, indeed.com.br, de.indeed.com
_INDEED_HOST = re.compile(r"(?:^|\.)indeed\.(?:com|co\.[a-z]{2}|com\.[a-z]{2,3}|[a-z]{2})$")
_INDEED_COUNTRY_HOST = re.compile(
    r"(?:www\.|[a-z]{2}\.)?indeed\.(?:com|co\.[a-z]{2}|com\.[a-z]{2,3}|[a-z]{2})"
)

_LINKEDIN_PATH_ID = re.compile(r"^/(?:comm/)?jobs/view/(?:[^/]*-)?(\d{8,20})(?:/|$)")
_LINKEDIN_QUERY_ID = re.compile(r"\d{8,20}")
_INDEED_KEY = re.compile(r"[0-9a-fA-F]{16}")
_ENCODED_URL = re.compile(r"https?%(?:25)*3a", re.IGNORECASE)
_URL = re.compile(r"https?://", re.IGNORECASE)
_CONTROL = re.compile(r"[\x00-\x20\x7f]")

# Parameters that only identify the email, the click or the campaign. Used for links without
# a job ID; everything else stays, sorted, so the same link always normalises the same way.
_TRACKING_EXACT = frozenset(
    {
        "trackingid", "refid", "jobsource", "lipi", "midtoken", "midsig", "otptoken", "eid",
        "fbclid", "gclid", "msclkid", "mc_cid", "mc_eid", "tk", "alid", "vjs",
    }
)  # fmt: skip
_TRACKING_PREFIX = ("utm_", "trk")


class InvalidJobUrlError(ValueError):
    """The text is not a usable http(s) link. The message never includes the link."""


@dataclass(frozen=True, slots=True)
class JobUrl:
    url: str  # normalised link
    source: Source | None  # None for sites we have no parser for
    job_id: str | None  # the source's own ID; None when the link does not carry one


def normalize_job_url(raw: str) -> JobUrl:
    """Normalise one link from an alert email; see the module docstring."""
    if not isinstance(raw, str):
        raise TypeError("url must be a string")
    parts = _split(raw)
    found = _find_id(parts.url, parts.host, depth=0)
    if found is not None:
        source, job_id, host = found
        return JobUrl(_canonical(source, job_id, host), source, job_id)
    return JobUrl(_clean(parts), _source_of(parts.host), None)


@dataclass(frozen=True, slots=True)
class _Parts:
    url: str
    scheme: str
    host: str
    port: int | None
    path: str
    query: str


def _split(raw: str) -> _Parts:
    text = raw.strip()
    if not text:
        raise InvalidJobUrlError("URL is empty")
    if len(text) > MAX_URL_LENGTH:
        raise InvalidJobUrlError(f"URL is longer than {MAX_URL_LENGTH} characters")
    if _CONTROL.search(text):
        raise InvalidJobUrlError("URL contains whitespace or control characters")
    try:
        parts = urlsplit(text)
        port = parts.port  # raises ValueError for a non-numeric or out-of-range port
        hostname = parts.hostname
    except ValueError:
        raise InvalidJobUrlError("URL cannot be parsed") from None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise InvalidJobUrlError("URL scheme must be http or https")
    if not hostname:
        raise InvalidJobUrlError("URL has no host")
    try:
        host = hostname.rstrip(".").encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise InvalidJobUrlError("URL host is not valid") from None
    if not host:
        raise InvalidJobUrlError("URL has no host")
    if port == (80 if scheme == "http" else 443):
        port = None
    return _Parts(text, scheme, host, port, parts.path, parts.query)


def _source_of(host: str) -> Source | None:
    if _LINKEDIN_HOST.search(host):
        return "linkedin"
    if _INDEED_HOST.search(host):
        return "indeed"
    return None


def _find_id(url: str, host: str, depth: int) -> tuple[Source, str, str] | None:
    """(source, job id, host that carried it) from this link or, failing that, a link nested
    in its query parameters. The link's own ID wins over nested ones."""
    path_query = urlsplit(url)
    path, query = path_query.path, path_query.query
    source = _source_of(host)
    fields = _query_fields(query)

    if source == "linkedin":
        match = _LINKEDIN_PATH_ID.match(path)
        if match:
            return "linkedin", match.group(1), host
        for name, value in fields:
            if name.lower() == "currentjobid" and _LINKEDIN_QUERY_ID.fullmatch(value):
                return "linkedin", value, host
    elif source == "indeed":
        for wanted in ("jk", "vjk"):
            for name, value in fields:
                if name.lower() == wanted and _INDEED_KEY.fullmatch(value):
                    return "indeed", value.lower(), host

    if depth >= MAX_DEPTH:
        return None
    if source == "indeed" and host == "cts.indeed.com":
        decoded = _decode_cts_link(path)
        if decoded is not None:
            try:
                inner_parts = _split(decoded)
            except InvalidJobUrlError:
                inner_parts = None
            if inner_parts is not None:
                found = _find_id(inner_parts.url, inner_parts.host, depth + 1)
                if found is not None:
                    return found
    for _, value in fields:
        inner = _inner_url(value)
        if inner is None:
            continue
        try:
            inner_parts = _split(inner)
        except InvalidJobUrlError:
            continue
        found = _find_id(inner_parts.url, inner_parts.host, depth + 1)
        if found is not None:
            return found
    return None


def _decode_cts_link(path: str) -> str | None:
    """The link inside an Indeed ``/v3/<token>/<signature>`` path, or None for anything that
    does not decode cleanly (wrong shape, bad base64, not gzip, too big, not the expected
    JSON). Never raises, never touches the network."""
    match = _CTS_PATH.match(path)
    if match is None or len(match.group(1)) > MAX_CTS_TOKEN_LENGTH:
        return None
    token = match.group(1)
    try:
        packed = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        inflater = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)  # gzip only
        data = inflater.decompress(packed, MAX_CTS_DECODED_BYTES + 1)
        if len(data) > MAX_CTS_DECODED_BYTES or inflater.unconsumed_tail:
            return None
        payload = json.loads(data.decode("utf-8"))
    except (binascii.Error, ValueError, zlib.error, RecursionError):
        return None  # ValueError covers bad UTF-8 and bad JSON
    link = payload.get("u") if isinstance(payload, dict) else None
    return link if isinstance(link, str) else None


def _query_fields(query: str) -> list[tuple[str, str]]:
    try:
        return parse_qsl(query, keep_blank_values=True, max_num_fields=_MAX_QUERY_FIELDS)
    except ValueError:  # too many fields: treat the query as opaque
        return []


def _inner_url(value: str) -> str | None:
    """A link carried as a parameter value (already decoded once by parse_qsl). Wrappers
    sometimes encode it twice; undo up to two more layers."""
    for _ in range(3):
        if _URL.match(value):
            return value
        if _ENCODED_URL.match(value):
            value = unquote(value)
        else:
            return None
    return None


def _canonical(source: Source, job_id: str, host: str) -> str:
    if source == "linkedin":
        return f"https://www.linkedin.com/jobs/view/{job_id}"
    # Keep a country site (tw.indeed.com) so the link opens in the user's market; tracking
    # hosts such as cts.indeed.com or click.indeed.com cannot show a job page.
    shown = host if _INDEED_COUNTRY_HOST.fullmatch(host) else "www.indeed.com"
    return f"https://{shown}/viewjob?jk={job_id}"


def _clean(parts: _Parts) -> str:
    """Link without a job ID: drop credentials, fragment and tracking parameters, sort the
    rest. Known job sites are always https."""
    scheme = "https" if _source_of(parts.host) else parts.scheme
    netloc = parts.host + (f":{parts.port}" if parts.port else "")
    path = parts.path if parts.path in ("", "/") else parts.path.rstrip("/")
    kept = sorted(
        (name, value) for name, value in _query_fields(parts.query) if not _is_tracking(name)
    )
    query = urlencode(kept, quote_via=quote, safe="")
    return f"{scheme}://{netloc}{path}" + (f"?{query}" if query else "")


def _is_tracking(name: str) -> bool:
    lowered = name.lower()
    return lowered in _TRACKING_EXACT or lowered.startswith(_TRACKING_PREFIX)
