"""Gmail access for job-alert emails (plan D5, D14): read-only, one label, allow-listed senders.

Only the ``gmail.readonly`` scope is ever requested and only mail under the configured label
(default ``job-alerts``) from the last few days is listed. The system never modifies a message,
label or thread. Sender domains are checked on the message metadata first, so mail from
anyone else is never downloaded.

Credentials are an authorised-user token JSON: from ``JOBAGENT_GMAIL_TOKEN_JSON`` (cloud
secret) or the ``gmail_token.json`` file in the file store (written by ``jobagent gmail
auth``). Errors never include tokens, message content or API response bodies.
"""

import base64
import binascii
import json
import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import getaddresses
from typing import TYPE_CHECKING, Any

from jobagent.settings import GMAIL_LABEL
from jobagent.storage.files import FileStore, FileStoreError, KeyNotFoundError

if TYPE_CHECKING:
    from google.auth.exceptions import RefreshError
    from google.oauth2.credentials import Credentials

# The Google client libraries are imported where they are used: loading them takes seconds on a
# slow disk (a container), and only a run that really talks to Gmail needs them.

SCOPES = ("https://www.googleapis.com/auth/gmail.readonly",)
TOKEN_KEY = "gmail_token.json"
PAGE_SIZE = 100
MAX_MESSAGES = 1000
API_RETRIES = 3  # googleapiclient retries 429 and 5xx with exponential backoff


class GmailError(Exception):
    """Base class. Messages never contain tokens, message content or response bodies."""


class GmailConfigError(GmailError):
    """Something needed to talk to Gmail is not configured (e.g. the OAuth client file)."""


class GmailAuthError(GmailError):
    """The token is missing, malformed, over-privileged, expired or revoked: run
    ``jobagent gmail auth`` again. The home page shows this as "needs re-authorisation"."""


class GmailApiError(GmailError):
    """Gmail could not be reached or answered with an error status."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


# --- sender allow-list ---------------------------------------------------------------------


def sender_domain(from_header: str) -> str | None:
    """The domain of a ``From`` header, or None when it does not name exactly one address.

    ``getaddresses`` is used (not ``parseaddr``) so ``a@linkedin.com, b@evil.example`` is
    refused instead of silently reading only the first address.
    """
    addresses = [addr for _, addr in getaddresses([from_header]) if addr]
    if len(addresses) != 1 or addresses[0].count("@") != 1:
        return None
    domain = addresses[0].rpartition("@")[2].strip().strip(".").lower()
    try:
        return domain.encode("idna").decode("ascii") if domain else None
    except UnicodeError:
        return None


def is_allowed_domain(domain: str | None, allowed: Iterable[str]) -> bool:
    """The domain, or a subdomain of it, is on the list (``e.linkedin.com`` yes,
    ``notlinkedin.com`` and ``linkedin.com.evil.example`` no)."""
    if not domain:
        return False
    return any(domain == d or domain.endswith("." + d) for d in allowed)


TRUSTED_AUTHSERV_IDS = ("mx.google.com",)


_METHOD = re.compile(r"^\s*([A-Za-z0-9-]+)\s*=\s*([A-Za-z0-9-]+)")
_PROPERTY = re.compile(r'([A-Za-z0-9-]+\.[A-Za-z0-9-]+)\s*=\s*("(?:[^"\\]|\\.)*"|[^\s;"()]*)')
_DOMAIN = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+"
)


def _split_header(header: str) -> list[str] | None:
    """Split an Authentication-Results value on ``;`` the way RFC 8601 reads it: not inside a
    quoted string, not inside a (possibly nested) comment; comments are replaced by a space.
    None if a quote or a comment is left open. Values the sender controls (``smtp.mailfrom``)
    can contain ``;``, ``)`` and the text of a fake result: they must stay inside their quotes."""
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    quoted = False
    escaped = False
    for char in header:
        if escaped:
            escaped = False
            if depth == 0:
                current.append(char)
        elif char == "\\" and (quoted or depth):
            escaped = True
            if depth == 0:
                current.append(char)
        elif quoted:
            current.append(char)
            quoted = char != '"'
        elif depth:
            depth += (char == "(") - (char == ")")
            if depth == 0:
                current.append(" ")
        elif char == "(":
            depth = 1
        elif char == '"':
            quoted = True
            current.append(char)
        elif char == ";":
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    if quoted or depth or escaped:
        return None
    parts.append("".join(current))
    return parts


_IDENTITY = re.compile(r"[A-Za-z0-9._%+=-]*@?")


def _same_or_below(domain: str, parent: str) -> bool:
    return domain == parent or domain.endswith("." + parent)


def dkim_pass_domains(
    auth_results: Sequence[str], *, trusted: Collection[str] = TRUSTED_AUTHSERV_IDS
) -> set[str]:
    """Domains with a passing DKIM signature, according to Gmail's own verdict.

    Only the topmost ``Authentication-Results`` header counts, and only when its server id is
    ``mx.google.com``: the sender can add header lines of its own further down, claiming a pass
    for any domain, but cannot put one above the receiving server's.

    Inside it only the *leading run of dkim results* is read, and reading stops at the first
    result of any other method (spf, dmarc, arc ...). Gmail writes the dkim results first, and
    everything after them can carry text the sender chose: Gmail copies the envelope
    local-part into the spf comment and ``smtp.mailfrom``, where a crafted value can contain
    quotes and parentheses that make any RFC-conforming reader see a fake result. A result
    counts only if it begins with ``dkim=pass``, and its signing domain is a plain domain,
    ``header.d`` or, where Gmail writes only the identity (what it does in practice), the
    domain of ``header.i``; if both are given the identity's domain must be the signing
    domain or below it. Anything malformed (an open quote or comment) yields nothing.
    """
    if not auth_results:
        return set()
    parts = _split_header(auth_results[0])
    if not parts or not parts[0].split():
        return set()
    if parts[0].split()[0].lower() not in {t.lower() for t in trusted}:
        return set()
    domains: set[str] = set()
    for part in parts[1:]:
        method = _METHOD.match(part)
        if not method or method.group(1).lower() != "dkim":
            break  # nothing after the dkim results is read
        if method.group(2).lower() != "pass":
            continue
        values: dict[str, str] = {}
        for name, value in _PROPERTY.findall(part[method.end() :]):
            if not value.startswith('"'):  # a signing domain is never a quoted string
                values.setdefault(name.lower(), value)
        signer = _signing_domain(values.get("header.d"), values.get("header.i"))
        if signer:
            domains.add(signer)
    return domains


def _signing_domain(header_d: str | None, header_i: str | None) -> str | None:
    identity_domain = None
    if header_i is not None:
        local, at, domain = header_i.rpartition("@")
        if not _IDENTITY.fullmatch(local + at) or not _DOMAIN.fullmatch(domain.strip(".")):
            return None
        identity_domain = domain.strip(".").lower()
    if header_d is not None:
        signer = header_d.strip(".").lower()
        if not _DOMAIN.fullmatch(signer):
            return None
        if identity_domain is not None and not _same_or_below(identity_domain, signer):
            return None  # the identity must belong to the signing domain
        return signer
    return identity_domain


# --- credentials ---------------------------------------------------------------------------


def credentials_from_token(token_json: str | bytes) -> "Credentials":
    """Credentials from an authorised-user token JSON, refusing anything but gmail.readonly.

    Errors are raised outside the ``except`` blocks so the parser's exception (it holds the
    token text) is on neither ``__cause__`` nor ``__context__``.
    """
    from google.auth.exceptions import GoogleAuthError
    from google.oauth2.credentials import Credentials

    retry = "run `jobagent gmail auth`"
    info: object = None
    failure: GmailAuthError | None = None
    try:
        info = json.loads(token_json)
    except (ValueError, UnicodeDecodeError):
        failure = GmailAuthError(f"the Gmail token is not valid JSON; {retry}")
    if failure is None and not isinstance(info, dict):
        failure = GmailAuthError(f"the Gmail token is not a JSON object; {retry}")
    if failure is None:
        assert isinstance(info, dict)
        missing = [k for k in ("refresh_token", "client_id", "client_secret") if not info.get(k)]
        granted = info.get("scopes")
        if missing:
            failure = GmailAuthError(f"the Gmail token lacks {', '.join(missing)}; {retry}")
        elif granted is not None and (not isinstance(granted, list) or set(granted) != set(SCOPES)):
            failure = GmailAuthError(
                f"the Gmail token has scopes other than gmail.readonly; {retry}"
            )
    if failure is not None:
        raise failure
    assert isinstance(info, dict)
    credentials: Credentials | None = None
    try:
        credentials = Credentials.from_authorized_user_info(info, scopes=list(SCOPES))
    except (ValueError, GoogleAuthError):
        failure = GmailAuthError(f"the Gmail token is unusable; {retry}")
    if failure is not None or credentials is None:
        raise failure or GmailAuthError(f"the Gmail token is unusable; {retry}")
    return credentials


def load_credentials(*, token_json: str | None, store: FileStore) -> "Credentials":
    """The env-provided token if set, else the one in the file store."""
    if token_json:
        return credentials_from_token(token_json)
    data: bytes | None = None
    failure: GmailAuthError | None = None
    try:
        data = store.get(TOKEN_KEY)
    except KeyNotFoundError:
        failure = GmailAuthError("no Gmail token yet; run `jobagent gmail auth`")
    except FileStoreError:
        failure = GmailAuthError("the Gmail token file cannot be read")
    if failure is not None or data is None:
        raise failure or GmailAuthError("the Gmail token file cannot be read")
    return credentials_from_token(data)


def build_service(credentials: "Credentials") -> Any:
    """The Gmail API client. Bundled discovery documents: building it needs no network."""
    from googleapiclient.discovery import build

    return build("gmail", "v1", credentials=credentials, cache_discovery=False)


def run_auth_flow(
    client_secret_file: str,
    store: FileStore,
    *,
    bind_addr: str = "localhost",
    port: int = 0,
    open_browser: bool = True,
) -> None:
    """Desktop OAuth: ask for gmail.readonly only, store the token.

    The redirect always goes to ``localhost:<port>`` (Google accepts only that for a desktop
    client). Inside a container, listen on ``0.0.0.0`` at a fixed port that is published to the
    host, and pass ``open_browser=False``: the address to open is printed instead.
    """
    import requests
    from oauthlib.oauth2.rfc6749.errors import OAuth2Error

    flow_class = globals().get("InstalledAppFlow")  # tests put a stand-in here
    if flow_class is None:
        from google_auth_oauthlib.flow import InstalledAppFlow as flow_class
    flow = None
    try:
        flow = flow_class.from_client_secrets_file(client_secret_file, scopes=list(SCOPES))
    except (OSError, ValueError, KeyError):
        pass
    if flow is None:
        raise GmailConfigError(
            "cannot read the OAuth client file (JOBAGENT_GMAIL_CLIENT_SECRET_FILE); download the "
            "desktop-app credentials JSON from Google Cloud"
        )
    credentials = None
    failure: GmailError | None = None
    try:
        credentials = flow.run_local_server(
            host="localhost",
            bind_addr=bind_addr,
            port=port,
            open_browser=open_browser,
            access_type="offline",
            prompt="consent",
        )
    except Warning:
        # oauthlib raises a bare Warning (carrying the token) when the granted scope differs
        # from the requested one; only the fact is kept.
        failure = GmailAuthError(
            "Google granted different permissions than the gmail.readonly we asked for; "
            "token not saved"
        )
    except OAuth2Error as exc:
        failure = GmailAuthError(f"Google refused the authorisation ({exc.error}); token not saved")
    except requests.RequestException:
        failure = GmailApiError("cannot reach Google to finish the authorisation")
    if failure is not None or credentials is None:
        raise failure or GmailAuthError("the authorisation did not finish")
    if not credentials.refresh_token:
        raise GmailAuthError(
            "Google returned no refresh token; remove the app's access in your Google account "
            "and run `jobagent gmail auth` again"
        )
    # `scopes` is what we asked for; what the user actually granted is `granted_scopes`.
    granted = credentials.granted_scopes
    if granted is None:
        granted = credentials.scopes
    if set(granted or ()) != set(SCOPES):
        raise GmailAuthError("Google granted scopes other than gmail.readonly; token not saved")
    store.put(TOKEN_KEY, credentials.to_json().encode("utf-8"))


def token_scopes(store: FileStore) -> set[str]:
    """The scopes recorded in the stored token (the ones requested at sign-in; Google's library
    refuses a sign-in that was granted something else), for a check that the token can only read
    mail. Raises GmailAuthError when there is no readable token."""
    try:
        data = json.loads(store.get(TOKEN_KEY))
        scopes = data.get("scopes")
    except (FileStoreError, ValueError, AttributeError):
        scopes = None
    if not isinstance(scopes, list) or not all(isinstance(x, str) for x in scopes):
        raise GmailAuthError("there is no usable Gmail token; run `jobagent gmail auth`")
    return set(scopes)


# --- reading mail --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AlertEmail:
    message_id: str
    sender_domain: str
    received_at: datetime  # Gmail's internalDate, UTC
    raw: bytes  # the RFC 822 message, stored as .eml by the import


@dataclass(frozen=True, slots=True)
class SkippedEmail:
    message_id: str
    reason: str  # sender_not_allowed | not_found | malformed
    sender_domain: str | None = None  # the domain only, never the full address


@dataclass(frozen=True, slots=True)
class FetchResult:
    emails: list[AlertEmail] = field(default_factory=list)
    skipped: list[SkippedEmail] = field(default_factory=list)
    already_processed: int = 0


class GmailClient:
    def __init__(
        self,
        service: Any,
        *,
        label: str = "job-alerts",
        newer_than_days: int = 3,
        allowed_domains: Collection[str] = ("linkedin.com", "indeed.com"),
        require_dkim: bool = True,
    ) -> None:
        if not allowed_domains:
            raise ValueError("allowed_domains is empty")
        # The label goes into a Gmail search string: a plain name only, never operators.
        if not isinstance(label, str) or not GMAIL_LABEL.fullmatch(label):
            raise ValueError("label must be letters, digits, '-' or '_'")
        if isinstance(newer_than_days, bool) or not isinstance(newer_than_days, int):
            raise ValueError("newer_than_days must be an integer from 1 to 30")
        if not 1 <= newer_than_days <= 30:
            raise ValueError("newer_than_days must be an integer from 1 to 30")
        self._service = service
        self.query = f"label:{label} newer_than:{newer_than_days}d"
        self._allowed = tuple(d.lower() for d in allowed_domains)
        # The From header is trivially forged; Gmail's DKIM verdict is not.
        self._require_dkim = require_dkim

    def list_message_ids(self, *, max_messages: int = MAX_MESSAGES) -> list[str]:
        """Ids of all messages under the label in the window, newest first."""
        ids: list[str] = []
        page_token: str | None = None
        seen_tokens: set[str] = set()
        # Enough pages for max_messages plus one more, so a server that keeps answering
        # with empty pages and fresh tokens cannot keep us here.
        for _ in range(max_messages // PAGE_SIZE + 2):
            request = (
                self._service.users()
                .messages()
                .list(userId="me", q=self.query, maxResults=PAGE_SIZE, pageToken=page_token)
            )
            page = _execute(request)
            listed = page.get("messages", ())
            if isinstance(listed, list):
                ids.extend(m["id"] for m in listed if isinstance(m, dict) and "id" in m)
            if len(ids) > max_messages:
                raise GmailApiError(f"more than {max_messages} messages match; narrow the window")
            page_token = page.get("nextPageToken")
            if not page_token:
                return ids
            if not isinstance(page_token, str) or page_token in seen_tokens:
                raise GmailApiError("Gmail repeated a page token; stopping the listing")
            seen_tokens.add(page_token)
        raise GmailApiError("Gmail returned too many result pages; stopping the listing")

    def fetch_alerts(self, *, skip: Collection[str] = ()) -> FetchResult:
        """Download the allow-listed messages whose ids are not in ``skip``."""
        return self.fetch_ids(self.list_message_ids(), skip=skip)

    def fetch_ids(self, ids: Sequence[str], *, skip: Collection[str] = ()) -> FetchResult:
        """Like ``fetch_alerts`` for ids already listed (the import lists first to learn which
        messages it has seen before)."""
        result = FetchResult()
        for message_id in ids:
            if message_id in skip:
                result = FetchResult(result.emails, result.skipped, result.already_processed + 1)
                continue
            fetched = self._fetch_one(message_id)
            (result.emails if isinstance(fetched, AlertEmail) else result.skipped).append(fetched)
        return result

    def _fetch_one(self, message_id: str) -> AlertEmail | SkippedEmail:
        """One message, or the reason it was skipped. A message that cannot be read or does
        not look right never stops the others."""
        messages = self._service.users().messages()
        try:
            meta = _execute(
                messages.get(
                    userId="me",
                    id=message_id,
                    format="metadata",
                    metadataHeaders=["From", "Authentication-Results"],
                )
            )
        except _NotFound:
            return SkippedEmail(message_id, "not_found")
        except _Unreadable:
            return SkippedEmail(message_id, "malformed")
        senders = _from_headers(meta)
        if senders is None:
            return SkippedEmail(message_id, "malformed")
        domain = sender_domain(senders[0]) if len(senders) == 1 else None
        if not is_allowed_domain(domain, self._allowed):
            return SkippedEmail(message_id, "sender_not_allowed", domain)
        if self._require_dkim and not any(
            is_allowed_domain(signer, self._allowed)
            for signer in dkim_pass_domains(_header_values(meta, "authentication-results"))
        ):
            # the message claims an allowed sender but Gmail did not verify a signature of one
            return SkippedEmail(message_id, "dkim_not_passed", domain)
        received = _received_at(meta.get("internalDate"))
        if received is None or domain is None:
            return SkippedEmail(message_id, "malformed", domain)
        try:
            raw_message = _execute(messages.get(userId="me", id=message_id, format="raw"))
        except _NotFound:
            return SkippedEmail(message_id, "not_found", domain)
        except _Unreadable:
            return SkippedEmail(message_id, "malformed", domain)
        raw = _decode_raw(raw_message.get("raw"))
        if raw is None:
            return SkippedEmail(message_id, "malformed", domain)
        return AlertEmail(message_id, domain, received, raw)


class _NotFound(GmailApiError):
    """The message disappeared between listing and reading (404)."""

    def __init__(self) -> None:
        super().__init__("Gmail API returned HTTP 404", 404)


class _Unreadable(GmailApiError):
    """Gmail answered 200 with something that is not a JSON object."""

    def __init__(self) -> None:
        super().__init__("Gmail returned a response that is not a JSON object")


def _header_values(meta: dict[str, Any], name: str) -> list[str]:
    """Values of the named headers (any case), in message order; [] if absent or malformed."""
    headers = (
        (meta.get("payload") or {}).get("headers")
        if isinstance(meta.get("payload"), dict)
        else None
    )
    if not isinstance(headers, list):
        return []
    return [
        h["value"]
        for h in headers
        if isinstance(h, dict)
        and isinstance(h.get("name"), str)
        and h["name"].lower() == name
        and isinstance(h.get("value"), str)
    ]


def _from_headers(meta: dict[str, Any]) -> list[str] | None:
    """Values of the From headers of a metadata response; None if the shape is wrong."""
    payload = meta.get("payload", {})
    if not isinstance(payload, dict):
        return None
    headers = payload.get("headers", [])
    if not isinstance(headers, list):
        return None
    return [
        h["value"]
        for h in headers
        if isinstance(h, dict)
        and isinstance(h.get("name"), str)
        and h["name"].lower() == "from"
        and isinstance(h.get("value"), str)
    ]


def _execute(request: Any) -> dict[str, Any]:
    """Run one API request, turning every failure into a GmailError without leaking bodies."""
    import httplib2
    from google.auth.exceptions import RefreshError, TransportError
    from googleapiclient.errors import HttpError

    failure: Exception | None = None
    try:
        result = request.execute(num_retries=API_RETRIES)
        if isinstance(result, dict):
            return result
        failure = _Unreadable()
    except HttpError as exc:
        status = exc.resp.status
        if status == 404:
            failure = _NotFound()
        elif status == 401:
            failure = GmailAuthError("Gmail rejected the token (401); run `jobagent gmail auth`")
        else:
            failure = GmailApiError(f"Gmail API returned HTTP {status}", status)
    except RefreshError as exc:
        if _token_was_rejected(exc):
            failure = GmailAuthError(
                "the Gmail token was refused (expired or revoked); run `jobagent gmail auth`"
            )
        else:
            # The token endpoint failed (5xx, an HTML error page, a proxy): the token itself
            # may be fine, so do not send the user through authorisation again.
            failure = GmailApiError("Google could not refresh the token right now; try again later")
    except (TransportError, httplib2.HttpLib2Error, OSError) as exc:
        failure = GmailApiError(f"cannot reach Gmail ({type(exc).__name__})")
    except ValueError:  # the body is not JSON
        failure = _Unreadable()
    except (TypeError, KeyError, AttributeError) as exc:
        if not _raised_in_token_refresh(exc):
            raise
        # google-auth crashes on an unreadable 200 answer from the token endpoint
        failure = GmailApiError(
            "Google's token endpoint sent an unreadable answer; try again later"
        )
    raise failure


_SERVER_SIDE_ERRORS = frozenset({"server_error", "temporarily_unavailable", "internal_failure"})


def _token_was_rejected(exc: "RefreshError") -> bool:
    """True only when the token endpoint answered with a JSON OAuth error that blames the
    credentials (invalid_grant, invalid_client ...). Anything else, including a non-JSON body
    of any status, a retryable failure and a server_error, is trouble on Google's side."""
    if getattr(exc, "retryable", False):
        return False
    for arg in exc.args:
        if isinstance(arg, dict) and isinstance(arg.get("error"), str):
            return arg["error"] not in _SERVER_SIDE_ERRORS
    return False


def _raised_in_token_refresh(exc: BaseException) -> bool:
    tb = exc.__traceback__
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    return tb is not None and "google/oauth2" in tb.tb_frame.f_code.co_filename.replace("\\", "/")


def _received_at(internal_date: object) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(str(internal_date)) / 1000, tz=UTC)
    except (ValueError, OverflowError, OSError):
        return None


def _decode_raw(value: object) -> bytes | None:
    """The base64url ``raw`` field as bytes; None for anything that is not strict base64url."""
    if not isinstance(value, str) or not value:
        return None
    standard = value.replace("-", "+").replace("_", "/")
    try:
        data = base64.b64decode(standard + "=" * (-len(standard) % 4), validate=True)
    except (binascii.Error, ValueError):
        return None
    return data or None


def __getattr__(name: str) -> Any:
    """``InstalledAppFlow`` stays reachable as a module attribute (tests replace it) without
    importing google_auth_oauthlib when the module is loaded."""
    if name == "InstalledAppFlow":
        from google_auth_oauthlib.flow import InstalledAppFlow

        return InstalledAppFlow
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
