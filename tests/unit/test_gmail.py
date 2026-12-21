# ruff: noqa: E501  (header tables read best on one line)
"""Gmail client against a scripted Gmail API (Task 22). Fake mail only; no network."""

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httplib2
import pytest
from gmail_http import (
    ALERT_FROM,
    auth_results,
    calls,
    message_list,
    metadata,
    millis,
    raw,
    raw_message,
    reply,
    service,
)
from google.auth.exceptions import RefreshError
from google_auth_oauthlib.flow import InstalledAppFlow

from jobagent.ingest import gmail as gmail_module
from jobagent.ingest.gmail import (
    SCOPES,
    TOKEN_KEY,
    GmailApiError,
    GmailAuthError,
    GmailClient,
    GmailConfigError,
    build_service,
    credentials_from_token,
    is_allowed_domain,
    load_credentials,
    run_auth_flow,
    sender_domain,
)
from jobagent.settings import GmailSettings
from jobagent.storage.files import LocalFileStore

READONLY = "https://www.googleapis.com/auth/gmail.readonly"
SECRET = "SECRET-REFRESH-TOKEN-123"


def client(svc, **kwargs) -> GmailClient:
    return GmailClient(svc, **kwargs)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    """googleapiclient backs off between retries; do not actually wait."""
    monkeypatch.setattr("time.sleep", lambda seconds: None)


def token_info(**overrides) -> dict:
    info = {
        "token": "ya29.access",
        "refresh_token": SECRET,
        "client_id": "client-id.apps.example",
        "client_secret": "client-secret",
        "token_uri": "https://oauth2.googleapis.com/token",
        "scopes": [READONLY],
    }
    info.update(overrides)
    return {k: v for k, v in info.items() if v is not ...}


# --- scope ---------------------------------------------------------------------------------


def test_only_the_readonly_scope_is_requested():
    assert SCOPES == (READONLY,)


def test_no_source_file_mentions_another_gmail_scope():
    root = Path(gmail_module.__file__).parents[1]
    forbidden = (
        "gmail.modify",
        "gmail.send",
        "gmail.compose",
        "gmail.insert",
        "gmail.labels",
        "gmail.settings",
        "gmail.metadata",
        "mail.google.com",
    )
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for word in forbidden:
            assert word not in text, (path.name, word)


def test_credentials_carry_only_the_readonly_scope():
    credentials = credentials_from_token(json.dumps(token_info()))

    assert list(credentials.scopes) == [READONLY]
    assert credentials.refresh_token == SECRET


def test_token_without_a_scopes_field_is_accepted_and_limited_to_readonly():
    credentials = credentials_from_token(json.dumps(token_info(scopes=...)))

    assert list(credentials.scopes) == [READONLY]


@pytest.mark.parametrize(
    "scopes",
    [
        [READONLY, "https://www.googleapis.com/auth/gmail.modify"],
        ["https://mail.google.com/"],
        ["https://www.googleapis.com/auth/gmail.send"],
        [],
        READONLY,
    ],
)
def test_token_with_other_scopes_is_refused(scopes):
    with pytest.raises(GmailAuthError, match="scopes other than gmail.readonly"):
        credentials_from_token(json.dumps(token_info(scopes=scopes)))


# --- credentials ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw_token", "message"),
    [
        (f"not json {SECRET}", "not valid JSON"),
        ("", "not valid JSON"),
        (b"\xff\xfe", "not valid JSON"),
        (json.dumps([SECRET]), "not a JSON object"),
        (json.dumps("x"), "not a JSON object"),
        (json.dumps(token_info(refresh_token=...)), "lacks refresh_token"),
        (json.dumps(token_info(refresh_token="")), "lacks refresh_token"),
        (
            json.dumps(token_info(client_id=..., client_secret=...)),
            "lacks client_id, client_secret",
        ),
    ],
)
def test_bad_tokens_raise_an_auth_error_without_the_token_text(raw_token, message):
    with pytest.raises(GmailAuthError, match=message) as caught:
        credentials_from_token(raw_token)

    assert SECRET not in str(caught.value)
    assert "jobagent gmail auth" in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def test_environment_token_wins_over_the_stored_one(tmp_path):
    store = LocalFileStore(tmp_path)
    store.put(TOKEN_KEY, json.dumps(token_info(refresh_token="from-file")).encode())

    credentials = load_credentials(
        token_json=json.dumps(token_info(refresh_token="from-env")), store=store
    )

    assert credentials.refresh_token == "from-env"


def test_stored_token_is_used_when_no_environment_token(tmp_path):
    store = LocalFileStore(tmp_path)
    store.put(TOKEN_KEY, json.dumps(token_info(refresh_token="from-file")).encode())

    assert load_credentials(token_json=None, store=store).refresh_token == "from-file"
    assert load_credentials(token_json="", store=store).refresh_token == "from-file"


def test_missing_token_says_to_authorise(tmp_path):
    with pytest.raises(GmailAuthError, match="no Gmail token yet; run `jobagent gmail auth`") as c:
        load_credentials(token_json=None, store=LocalFileStore(tmp_path))

    assert c.value.__context__ is None


def test_build_service_needs_no_network():
    credentials = credentials_from_token(json.dumps(token_info()))

    assert build_service(credentials).users() is not None


# --- sender allow-list ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "domain"),
    [
        ("jobalerts-noreply@linkedin.com", "linkedin.com"),
        ("LinkedIn <jobalerts-noreply@linkedin.com>", "linkedin.com"),
        ('"Indeed Job Alerts" <alert@Indeed.COM>', "indeed.com"),
        ("alert@mail.indeed.com", "mail.indeed.com"),
        ("a@e.linkedin.com.", "e.linkedin.com"),
        ("A <a@例え.jp>", "xn--r8jz45g.jp"),
        # not exactly one address
        ("a@linkedin.com, b@evil.example", None),
        ("", None),
        ("LinkedIn", None),
        ("<>", None),
        ("a@b@linkedin.com", None),
        ("@linkedin.com", "linkedin.com"),
    ],
)
def test_sender_domain(header, domain):
    assert sender_domain(header) == domain


def test_a_display_name_cannot_pose_as_the_domain():
    assert sender_domain('"jobs@linkedin.com" <x@evil.example>') == "evil.example"


@pytest.mark.parametrize(
    ("domain", "allowed"),
    [
        ("linkedin.com", True),
        ("e.linkedin.com", True),
        ("mail.alerts.indeed.com", True),
        ("indeed.com", True),
        ("notlinkedin.com", False),
        ("linkedin.com.evil.example", False),
        ("evil-indeed.com", False),
        ("xindeed.com", False),
        ("com", False),
        ("linkedin.co", False),
        ("", False),
        (None, False),
    ],
)
def test_allow_list_matches_the_domain_or_its_subdomains(domain, allowed):
    assert is_allowed_domain(domain, ("linkedin.com", "indeed.com")) is allowed


def test_client_requires_a_non_empty_allow_list():
    svc, _ = service()
    with pytest.raises(ValueError, match="allowed_domains"):
        client(svc, allowed_domains=())


# --- listing -------------------------------------------------------------------------------


def test_default_query_is_the_job_alerts_label_in_the_last_three_days():
    svc, http = service(message_list(["m1", "m2"]))

    ids = client(svc).list_message_ids()

    assert ids == ["m1", "m2"]
    ((method, path, query),) = calls(http)
    assert (method, path) == ("GET", "/gmail/v1/users/me/messages")
    assert query["q"] == "label:job-alerts newer_than:3d"
    assert query["maxResults"] == "100"
    assert "pageToken" not in query
    assert "includeSpamTrash" not in query  # trash and spam stay excluded


def test_label_and_window_are_configurable():
    svc, http = service(message_list([]))

    client(svc, label="my-jobs", newer_than_days=7).list_message_ids()

    assert calls(http)[0][2]["q"] == "label:my-jobs newer_than:7d"


def test_pagination_follows_next_page_tokens():
    svc, http = service(
        message_list(["m1", "m2"], next_token="PAGE2"),
        message_list(["m3"], next_token="PAGE3"),
        message_list(["m4"]),
    )

    assert client(svc).list_message_ids() == ["m1", "m2", "m3", "m4"]

    queries = [q for _, _, q in calls(http)]
    assert [q.get("pageToken") for q in queries] == [None, "PAGE2", "PAGE3"]
    assert {q["q"] for q in queries} == {"label:job-alerts newer_than:3d"}


def test_no_messages_gives_an_empty_list():
    svc, _ = service(message_list([]))

    assert client(svc).list_message_ids() == []


def test_too_many_matches_is_an_error_not_a_silent_cut():
    svc, _ = service(message_list(["a", "b", "c"], next_token="P2"))

    with pytest.raises(GmailApiError, match="more than 2 messages"):
        client(svc).list_message_ids(max_messages=2)


# --- fetching ------------------------------------------------------------------------------


def test_allowed_sender_is_fetched_as_raw_after_a_metadata_check():
    when = datetime(2026, 10, 14, 5, 30, tzinfo=UTC)
    eml = raw_message()
    svc, http = service(message_list(["m1"]), metadata(ALERT_FROM, millis(when)), raw(eml))

    result = client(svc).fetch_alerts()

    ((email,),) = [result.emails]
    assert (email.message_id, email.sender_domain, email.raw) == ("m1", "linkedin.com", eml)
    assert email.received_at == when
    assert email.received_at.tzinfo is UTC
    assert result.skipped == [] and result.already_processed == 0
    sent = calls(http)
    assert [(m, p.rsplit("/", 1)[-1]) for m, p, _ in sent] == [
        ("GET", "messages"),
        ("GET", "m1"),
        ("GET", "m1"),
    ]
    assert sent[1][2]["format"] == "metadata"
    assert sent[1][2]["metadataHeaders"] == "From"
    assert sent[2][2]["format"] == "raw"


def test_unknown_sender_is_skipped_and_its_body_is_never_downloaded():
    svc, http = service(
        message_list(["m1", "m2"]),
        metadata("Promo <deals@notlinkedin.com>"),
        metadata("alert@indeed.com"),
        raw(raw_message(sender="alert@indeed.com")),
    )

    result = client(svc).fetch_alerts()

    assert [e.message_id for e in result.emails] == ["m2"]
    assert result.skipped[0].message_id == "m1"
    assert result.skipped[0].reason == "sender_not_allowed"
    assert result.skipped[0].sender_domain == "notlinkedin.com"
    formats = [q.get("format") for _, _, q in calls(http)[1:]]
    assert formats == ["metadata", "metadata", "raw"]  # exactly one raw download


def test_skipped_records_keep_the_domain_only_never_the_address():
    svc, _ = service(message_list(["m1"]), metadata("Secret Person <someone@evil.example>"))

    (skipped,) = client(svc).fetch_alerts().skipped

    assert "someone" not in repr(skipped)
    assert "Secret" not in repr(skipped)
    assert skipped.sender_domain == "evil.example"


@pytest.mark.parametrize(
    "sender",
    [None, "", "no address here", "a@linkedin.com, b@evil.example"],
)
def test_missing_or_ambiguous_from_is_not_allowed(sender):
    svc, http = service(message_list(["m1"]), metadata(sender))

    result = client(svc).fetch_alerts()

    assert result.emails == []
    assert result.skipped[0].reason == "sender_not_allowed"
    assert len(calls(http)) == 2  # list + metadata only


def test_two_from_headers_are_not_allowed():
    two = reply(
        {
            "id": "x",
            "internalDate": "1760000000000",
            "payload": {
                "headers": [
                    {"name": "From", "value": "a@linkedin.com"},
                    {"name": "from", "value": "b@linkedin.com"},
                ]
            },
        }
    )
    svc, _ = service(message_list(["m1"]), two)

    assert client(svc).fetch_alerts().skipped[0].reason == "sender_not_allowed"


def test_header_name_case_does_not_matter():
    lower = reply(
        {
            "internalDate": "1760000000000",
            "payload": {
                "headers": [
                    {"name": "AUTHENTICATION-RESULTS", "value": auth_results()},
                    {"name": "FROM", "value": "a@linkedin.com"},
                ]
            },
        }
    )
    svc, _ = service(message_list(["m1"]), lower, raw(raw_message()))

    assert [e.message_id for e in client(svc).fetch_alerts().emails] == ["m1"]


def test_processed_ids_are_not_fetched_again():
    svc, http = service(message_list(["old1", "new1", "old2"]), metadata(ALERT_FROM), raw(b"x"))

    result = client(svc).fetch_alerts(skip={"old1", "old2"})

    assert [e.message_id for e in result.emails] == ["new1"]
    assert result.already_processed == 2
    assert len(calls(http)) == 3  # list, metadata and raw for new1 only


def test_message_deleted_after_listing_is_skipped():
    gone = reply({"error": {"code": 404, "message": "Requested entity was not found."}}, 404)
    svc, _ = service(message_list(["m1", "m2"]), gone, metadata(ALERT_FROM), gone)

    result = client(svc).fetch_alerts()

    assert [(s.message_id, s.reason) for s in result.skipped] == [
        ("m1", "not_found"),
        ("m2", "not_found"),
    ]
    assert result.emails == []


@pytest.mark.parametrize("internal", [None, "", "abc", "99999999999999999999999"])
def test_unusable_received_time_marks_the_message_malformed(internal):
    svc, _ = service(message_list(["m1"]), metadata(ALERT_FROM, internal))

    result = client(svc).fetch_alerts()

    assert [(s.reason, s.sender_domain) for s in result.skipped] == [("malformed", "linkedin.com")]


@pytest.mark.parametrize("payload", [{}, {"raw": ""}, {"raw": "!!!not base64!!!"}, {"raw": 5}])
def test_unusable_raw_marks_the_message_malformed(payload):
    svc, _ = service(message_list(["m1"]), metadata(ALERT_FROM), reply(payload))

    assert client(svc).fetch_alerts().skipped[0].reason == "malformed"


def test_one_bad_message_does_not_stop_the_others():
    svc, _ = service(
        message_list(["bad", "good"]),
        metadata(ALERT_FROM),
        reply({"raw": "!!!"}),
        metadata(ALERT_FROM),
        raw(raw_message()),
    )

    result = client(svc).fetch_alerts()

    assert [e.message_id for e in result.emails] == ["good"]
    assert [s.message_id for s in result.skipped] == ["bad"]


def test_every_request_is_a_read():
    svc, http = service(
        message_list(["m1", "m2"], next_token="P2"),
        message_list(["m3"]),
        metadata(ALERT_FROM),
        raw(raw_message()),
        metadata("x@evil.example"),
        metadata(ALERT_FROM),
        raw(raw_message()),
    )

    client(svc).fetch_alerts()

    sent = calls(http)
    assert {method for method, _, _ in sent} == {"GET"}
    for _, path, _ in sent:
        assert path.startswith("/gmail/v1/users/me/messages")
        assert not path.endswith(("modify", "send", "trash", "untrash", "batchModify", "import"))


# --- API and token failures ----------------------------------------------------------------


def test_401_asks_for_re_authorisation():
    svc, _ = service(reply({"error": {"message": f"Invalid token {SECRET}"}}, 401))

    with pytest.raises(GmailAuthError, match="jobagent gmail auth") as caught:
        client(svc).list_message_ids()

    assert SECRET not in str(caught.value)
    assert caught.value.__context__ is None


def test_server_errors_are_retried_then_reported_without_the_body():
    boom = reply({"error": {"message": f"leaky {SECRET}"}}, 500)
    svc, http = service(boom, boom, boom, boom)

    with pytest.raises(GmailApiError) as caught:
        client(svc).list_message_ids()

    assert caught.value.status == 500
    assert str(caught.value) == "Gmail API returned HTTP 500"
    assert len(calls(http)) == 4  # first try + 3 retries
    assert caught.value.__context__ is None


def test_rate_limit_is_retried_and_then_succeeds():
    limited = reply({"error": {"errors": [{"reason": "rateLimitExceeded"}], "code": 429}}, 429)
    svc, http = service(limited, message_list(["m1"]))

    assert client(svc).list_message_ids() == ["m1"]
    assert len(calls(http)) == 2


def test_forbidden_is_an_api_error_with_the_status():
    svc, _ = service(reply({"error": {"message": "insufficient scope"}}, 403))

    with pytest.raises(GmailApiError) as caught:
        client(svc).list_message_ids()

    assert caught.value.status == 403


class _FailingHttp:
    def __init__(self, error: BaseException) -> None:
        self.error = error
        self.calls = 0

    def request(self, *args, **kwargs):
        self.calls += 1
        raise self.error


def _service_failing_with(error: BaseException):
    from googleapiclient.discovery import build

    http = _FailingHttp(error)
    return build("gmail", "v1", http=http, cache_discovery=False)


def test_expired_or_revoked_refresh_token_asks_for_re_authorisation():
    svc = _service_failing_with(
        RefreshError(f"invalid_grant: revoked {SECRET}", {"error": "invalid_grant"})
    )

    with pytest.raises(
        GmailAuthError, match=r"\(expired or revoked\); run `jobagent gmail auth`"
    ) as c:
        client(svc).list_message_ids()

    assert SECRET not in str(c.value)
    assert c.value.__context__ is None


@pytest.mark.parametrize(
    "error", [httplib2.ServerNotFoundError("dns SECRET-HOST"), ConnectionResetError("SECRET-HOST")]
)
def test_network_failures_are_api_errors(error):
    svc = _service_failing_with(error)

    with pytest.raises(GmailApiError, match="cannot reach Gmail") as caught:
        client(svc).list_message_ids()

    assert "SECRET-HOST" not in str(caught.value)
    assert caught.value.status is None
    assert caught.value.__context__ is None


# --- OAuth flow ----------------------------------------------------------------------------

CLIENT_CONFIG = {
    "installed": {
        "client_id": "client-id.apps.example",
        "client_secret": "client-secret",
        "auth_uri": "https://accounts.example/o/oauth2/auth",
        "token_uri": "https://oauth2.example/token",
        "redirect_uris": ["http://localhost"],
    }
}


class _RealShapeFlow(InstalledAppFlow):
    """The real library flow with only the browser, local server and HTTP exchange replaced.

    ``run_local_server`` feeds a token-endpoint answer through the same oauthlib code that
    ``fetch_token`` uses, then returns ``self.credentials`` built by the real
    ``credentials_from_session``: so ``scopes`` is what was requested, ``granted_scopes`` is
    what the answer says, and a changed scope raises oauthlib's own Warning.
    """

    token_answer: dict = {}
    run_kwargs: dict = {}

    def run_local_server(self, **kwargs):
        type(self).run_kwargs = kwargs
        session = self.oauth2session
        session._client.parse_request_body_response(
            json.dumps(self.token_answer), scope=session.scope
        )
        session.token = session._client.token
        return self.credentials


def token_answer(**overrides) -> dict:
    answer = {
        "access_token": "ya29.new",
        "refresh_token": SECRET,
        "token_type": "Bearer",
        "expires_in": 3600,
        "scope": READONLY,
    }
    answer.update(overrides)
    return {k: v for k, v in answer.items() if v is not ...}


@pytest.fixture
def client_file(tmp_path, monkeypatch):
    path = tmp_path / "client_secret.json"
    path.write_text(json.dumps(CLIENT_CONFIG))
    monkeypatch.setattr(gmail_module, "InstalledAppFlow", _RealShapeFlow)
    _RealShapeFlow.token_answer = token_answer()
    return str(path)


def test_the_real_library_reports_requested_and_granted_scopes_separately(client_file):
    flow = _RealShapeFlow.from_client_secrets_file(client_file, scopes=[READONLY])
    flow.run_local_server()
    credentials = flow.credentials

    # the shape the old check misread: `scopes` is what we asked for
    assert list(credentials.scopes) == [READONLY]
    assert list(credentials.granted_scopes) == [READONLY]


def test_auth_flow_asks_for_readonly_only_and_stores_the_token(client_file, tmp_path):
    store = LocalFileStore(tmp_path / "data")

    run_auth_flow(client_file, store)

    assert _RealShapeFlow.run_kwargs["access_type"] == "offline"
    assert _RealShapeFlow.run_kwargs["prompt"] == "consent"  # makes Google return a refresh token
    saved = json.loads(store.get(TOKEN_KEY))
    assert saved["refresh_token"] == SECRET
    assert saved["scopes"] == [READONLY]


def test_stored_token_round_trips_into_credentials(client_file, tmp_path):
    store = LocalFileStore(tmp_path / "data")
    run_auth_flow(client_file, store)

    credentials = load_credentials(token_json=None, store=store)

    assert credentials.refresh_token == SECRET
    assert list(credentials.scopes) == [READONLY]


def test_an_answer_without_a_scope_falls_back_to_the_requested_scope(client_file, tmp_path):
    _RealShapeFlow.token_answer = token_answer(scope=...)
    store = LocalFileStore(tmp_path / "data")

    run_auth_flow(client_file, store)

    assert store.exists(TOKEN_KEY)


def test_auth_flow_without_a_refresh_token_stores_nothing(client_file, tmp_path):
    _RealShapeFlow.token_answer = token_answer(refresh_token=...)
    store = LocalFileStore(tmp_path / "data")

    with pytest.raises(GmailAuthError, match="no refresh token"):
        run_auth_flow(client_file, store)

    assert not store.exists(TOKEN_KEY)


@pytest.mark.parametrize(
    "scope",
    [
        f"{READONLY} https://www.googleapis.com/auth/gmail.modify",
        "https://mail.google.com/",
        "https://www.googleapis.com/auth/gmail.send",
    ],
)
def test_a_changed_grant_is_refused_without_a_traceback_or_the_token(client_file, tmp_path, scope):
    # oauthlib raises a bare Warning whose .token holds the refresh token
    _RealShapeFlow.token_answer = token_answer(scope=scope)
    store = LocalFileStore(tmp_path / "data")

    with pytest.raises(GmailAuthError, match="different permissions") as caught:
        run_auth_flow(client_file, store)

    assert not store.exists(TOKEN_KEY)
    assert SECRET not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def test_a_narrower_grant_is_refused_too(client_file, tmp_path):
    # asking for readonly and being granted nothing listed
    _RealShapeFlow.token_answer = token_answer(scope="openid")
    store = LocalFileStore(tmp_path / "data")

    with pytest.raises(GmailAuthError):
        run_auth_flow(client_file, store)

    assert not store.exists(TOKEN_KEY)


def test_granted_scopes_are_checked_even_when_the_requested_ones_look_right(tmp_path):
    """Direct check of the rule: credentials.scopes alone never decides."""

    class Creds:
        refresh_token = SECRET
        scopes = [READONLY]  # requested
        granted_scopes = [READONLY, "https://www.googleapis.com/auth/gmail.send"]

        def to_json(self):
            return "{}"

    class Flow:
        @classmethod
        def from_client_secrets_file(cls, path, scopes):
            return cls()

        def run_local_server(self, **kwargs):
            return Creds()

    import jobagent.ingest.gmail as module

    original = module.InstalledAppFlow
    module.InstalledAppFlow = Flow
    try:
        store = LocalFileStore(tmp_path)
        with pytest.raises(GmailAuthError, match="other than gmail.readonly"):
            run_auth_flow("client.json", store)
        assert not store.exists(TOKEN_KEY)
    finally:
        module.InstalledAppFlow = original


def test_user_declining_consent_is_a_one_line_auth_error(client_file, tmp_path, monkeypatch):
    from oauthlib.oauth2.rfc6749.errors import AccessDeniedError

    def declined(self, **kwargs):
        raise AccessDeniedError(description="the user said SECRET-DETAIL")

    monkeypatch.setattr(_RealShapeFlow, "run_local_server", declined)
    store = LocalFileStore(tmp_path / "data")

    with pytest.raises(GmailAuthError, match=r"refused the authorisation \(access_denied\)") as c:
        run_auth_flow(client_file, store)

    assert "SECRET-DETAIL" not in str(c.value)
    assert c.value.__context__ is None
    assert not store.exists(TOKEN_KEY)


def test_network_failure_during_authorisation_is_an_api_error(client_file, tmp_path, monkeypatch):
    import requests

    def offline(self, **kwargs):
        raise requests.ConnectionError("dns failure SECRET-HOST")

    monkeypatch.setattr(_RealShapeFlow, "run_local_server", offline)

    with pytest.raises(GmailApiError, match="cannot reach Google") as caught:
        run_auth_flow(client_file, LocalFileStore(tmp_path / "data"))

    assert "SECRET-HOST" not in str(caught.value)
    assert caught.value.__context__ is None


def test_missing_client_file_is_a_config_error_naming_the_variable(tmp_path):
    with pytest.raises(GmailConfigError, match="JOBAGENT_GMAIL_CLIENT_SECRET_FILE") as caught:
        run_auth_flow(str(tmp_path / "nope.json"), LocalFileStore(tmp_path))

    assert str(tmp_path) not in str(caught.value)
    assert caught.value.__context__ is None


def test_garbage_client_file_is_a_config_error(tmp_path):
    bad = tmp_path / "client.json"
    bad.write_text('{"unexpected": true}')

    with pytest.raises(GmailConfigError):
        run_auth_flow(str(bad), LocalFileStore(tmp_path))


# --- malformed answers must not stop the batch (QA fix) -----------------------------------


def _with_metadata(payload):
    return reply(payload)


@pytest.mark.parametrize(
    "meta",
    [
        {"internalDate": "1760000000000", "payload": None},
        {"internalDate": "1760000000000", "payload": "text"},
        {"internalDate": "1760000000000", "payload": ["x"]},
        {"internalDate": "1760000000000", "payload": {"headers": "From: a@linkedin.com"}},
        {"internalDate": "1760000000000", "payload": {"headers": None}},
        {"internalDate": "1760000000000", "payload": {"headers": {"name": "From"}}},
        ["not", "an", "object"],
        "just a string",
        42,
    ],
)
def test_odd_metadata_skips_only_that_message(meta):
    svc, _ = service(
        message_list(["bad", "good"]),
        reply(meta),
        metadata(ALERT_FROM),
        raw(raw_message()),
    )

    result = client(svc).fetch_alerts()

    assert [e.message_id for e in result.emails] == ["good"]
    assert [(s.message_id, s.reason) for s in result.skipped] == [("bad", "malformed")]


def test_junk_header_entries_are_ignored_not_fatal():
    odd = reply(
        {
            "internalDate": "1760000000000",
            "payload": {
                "headers": [
                    "junk",
                    None,
                    {"name": "Authentication-Results", "value": auth_results()},
                    {"name": None, "value": "x"},
                    {"name": "From"},
                    {"name": "From", "value": 5},
                    {"name": "From", "value": "a@linkedin.com"},
                ]
            },
        }
    )
    svc, _ = service(message_list(["m1"]), odd, raw(raw_message()))

    assert [e.message_id for e in client(svc).fetch_alerts().emails] == ["m1"]


@pytest.mark.parametrize("body", ["<html>oops</html>", "", "not json at all", "[1, 2]", "null"])
def test_non_json_metadata_or_raw_skips_only_that_message(body):
    svc, _ = service(
        message_list(["bad1", "bad2", "good"]),
        reply(body),
        metadata(ALERT_FROM),
        reply(body),
        metadata(ALERT_FROM),
        raw(raw_message()),
    )

    result = client(svc).fetch_alerts()

    assert [e.message_id for e in result.emails] == ["good"]
    assert [(s.message_id, s.reason, s.sender_domain) for s in result.skipped] == [
        ("bad1", "malformed", None),
        ("bad2", "malformed", "linkedin.com"),
    ]


@pytest.mark.parametrize("body", ["<html>oops</html>", "not json", "[1, 2]", "null", '"text"'])
def test_non_json_list_response_is_a_typed_api_error(body):
    svc, _ = service(reply(body))

    with pytest.raises(GmailApiError, match="not a JSON object") as caught:
        client(svc).list_message_ids()

    assert caught.value.__context__ is None


def test_list_404_is_a_typed_api_error_not_an_internal_one():
    svc, _ = service(reply({"error": {"code": 404, "message": "SECRET-BODY"}}, 404))

    with pytest.raises(GmailApiError) as caught:
        client(svc).list_message_ids()

    assert caught.value.status == 404
    assert "SECRET-BODY" not in str(caught.value)
    assert type(caught.value).__name__ in {"_NotFound", "GmailApiError"}


def test_odd_message_entries_in_a_list_page_are_ignored():
    page = reply(
        {"messages": ["x", None, {"threadId": "t"}, {"id": "m1"}], "resultSizeEstimate": 1}
    )
    svc, _ = service(page)

    assert client(svc).list_message_ids() == ["m1"]


def test_an_endless_stream_of_empty_pages_stops():
    pages = [message_list([], next_token=f"T{i}") for i in range(50)]
    svc, http = service(*pages)

    with pytest.raises(GmailApiError, match="too many result pages"):
        client(svc).list_message_ids(max_messages=250)

    assert len(calls(http)) == 250 // 100 + 2


def test_a_repeated_page_token_stops_the_listing():
    svc, http = service(
        message_list([], next_token="SAME"),
        message_list([], next_token="SAME"),
        message_list([], next_token="SAME"),
    )

    with pytest.raises(GmailApiError, match="repeated a page token"):
        client(svc).list_message_ids()

    assert len(calls(http)) == 2


# --- the client validates its own inputs --------------------------------------------------


@pytest.mark.parametrize(
    "label", ["", "job alerts", 'x" OR in:anywhere', "-in:inbox", "a:b", "x" * 65, "label:x", None]
)
def test_client_rejects_labels_that_could_change_the_search(label):
    svc, _ = service()
    with pytest.raises(ValueError, match="label"):
        client(svc, label=label)


@pytest.mark.parametrize("days", [0, -1, 31, 2.5, "3", None, True])
def test_client_rejects_bad_windows(days):
    svc, _ = service()
    with pytest.raises(ValueError, match="newer_than_days"):
        client(svc, newer_than_days=days)


# --- token endpoint trouble is not a revoked token ----------------------------------------


def test_token_endpoint_5xx_says_try_later_not_re_authorise():
    svc = _service_failing_with(RefreshError("Bad Gateway SECRET-BODY", retryable=True))

    with pytest.raises(GmailApiError, match="try again later") as caught:
        client(svc).list_message_ids()

    assert not isinstance(caught.value, GmailAuthError)
    assert "re-authoris" not in str(caught.value) and "gmail auth" not in str(caught.value)
    assert "SECRET-BODY" not in str(caught.value)
    assert caught.value.__context__ is None


def test_a_non_retryable_refresh_error_still_asks_for_re_authorisation():
    svc = _service_failing_with(
        RefreshError("invalid_grant: expired", {"error": "invalid_grant"}, retryable=False)
    )

    with pytest.raises(GmailAuthError, match="jobagent gmail auth"):
        client(svc).list_message_ids()


# --- DKIM: the sender header alone proves nothing -----------------------------------------------

from jobagent.ingest.gmail import dkim_pass_domains  # noqa: E402


@pytest.mark.parametrize(
    ("headers", "domains"),
    [
        ([auth_results("linkedin.com")], {"linkedin.com"}),
        ([auth_results("e.linkedin.com")], {"e.linkedin.com"}),
        # header.d is preferred over the identity when both are written
        (
            [
                "mx.google.com; dkim=pass header.i=@mail.linkedin.com header.d=linkedin.com header.s=x"
            ],
            {"linkedin.com"},
        ),
        (["mx.google.com; dkim=pass header.d=Indeed.com"], {"indeed.com"}),
        (["mx.google.com; dkim=pass header.i=news@indeed.com"], {"indeed.com"}),
        # several signatures: every passing one counts
        (
            [
                "mx.google.com; dkim=pass header.i=@sendgrid.net header.s=s1;"
                " dkim=pass header.i=@linkedin.com header.s=s2; spf=pass"
            ],
            {"sendgrid.net", "linkedin.com"},
        ),
        # only passes count
        (["mx.google.com; dkim=fail header.i=@linkedin.com"], set()),
        (["mx.google.com; dkim=neutral header.i=@linkedin.com"], set()),
        (["mx.google.com; dkim=none"], set()),
        (
            [
                "mx.google.com; spf=pass smtp.mailfrom=a@linkedin.com; dmarc=pass header.from=linkedin.com"
            ],
            set(),
        ),
        (["mx.google.com; dkim=pass"], set()),  # no domain named
        (["mx.google.com; DKIM=PASS HEADER.D=linkedin.com"], {"linkedin.com"}),
        # comments are ignored, also ones that look like results
        (
            ["mx.google.com; dkim=fail (dkim=pass header.d=linkedin.com) header.i=@evil.example"],
            set(),
        ),
        (["mx.google.com; dkim=pass (good signature) header.d=linkedin.com"], {"linkedin.com"}),
        # whose verdict: only Gmail's
        (["evil.example; dkim=pass header.d=linkedin.com"], set()),
        (["mx.google.com.evil.example; dkim=pass header.d=linkedin.com"], set()),
        (["dkim=pass header.d=linkedin.com"], set()),
        ([""], set()),
        ([], set()),
    ],
)
def test_dkim_pass_domains(headers, domains):
    assert dkim_pass_domains(headers) == domains


def test_only_the_topmost_authentication_results_header_counts():
    gmail_says_fail = "mx.google.com; dkim=fail header.i=@linkedin.com"
    planted_by_the_sender = "mx.google.com; dkim=pass header.d=linkedin.com"

    assert dkim_pass_domains([gmail_says_fail, planted_by_the_sender]) == set()
    assert (
        dkim_pass_domains([planted_by_the_sender.replace("pass", "fail"), planted_by_the_sender])
        == set()
    )
    real = auth_results("linkedin.com")
    assert dkim_pass_domains([real, "mx.google.com; dkim=pass header.d=evil.example"]) == {
        "linkedin.com"
    }


def fetched(auth, sender=ALERT_FROM, **kwargs):
    svc, http = service(message_list(["m1"]), metadata(sender, auth=auth), raw(raw_message()))
    return client(svc, **kwargs).fetch_alerts(), http


def test_a_dkim_pass_for_the_senders_domain_is_downloaded():
    result, _ = fetched(auth_results("linkedin.com"))

    assert [e.message_id for e in result.emails] == ["m1"]


def test_a_subdomain_signature_of_an_allowed_domain_is_accepted():
    result, _ = fetched(auth_results("e.linkedin.com"))

    assert len(result.emails) == 1


def test_one_allowed_signature_among_others_is_enough():
    header = (
        "mx.google.com; dkim=pass header.i=@sendgrid.net header.s=a;"
        " dkim=pass header.i=@linkedin.com header.s=b"
    )
    result, _ = fetched(header)

    assert len(result.emails) == 1


@pytest.mark.parametrize(
    "auth",
    [
        None,  # no Authentication-Results at all
        auth_results("linkedin.com", result="fail"),
        auth_results("linkedin.com", result="neutral"),
        auth_results("evil.example"),  # signed, but not by an allowed domain
        auth_results(
            "linkedin.com", server="evil.example"
        ),  # verdict from a server we do not trust
        "mx.google.com; spf=pass smtp.mailfrom=a@linkedin.com; dmarc=pass header.from=linkedin.com",
        "mx.google.com; dkim=pass header.i=@notlinkedin.com",
    ],
)
def test_a_claimed_sender_without_a_verified_signature_is_never_downloaded(auth):
    result, http = fetched(auth)

    assert result.emails == []
    (skipped,) = result.skipped
    assert (skipped.reason, skipped.sender_domain) == ("dkim_not_passed", "linkedin.com")
    assert len(calls(http)) == 2  # list and metadata: the body was not requested


def test_authentication_results_planted_further_down_the_headers_cannot_vouch_for_a_forgery():
    real = auth_results("evil.example")  # Gmail verified the forger's own domain
    planted = {"name": "Authentication-Results", "value": auth_results("linkedin.com")}
    svc, http = service(
        message_list(["m1"]), metadata(ALERT_FROM, auth=real, extra_headers=[planted])
    )

    result = client(svc).fetch_alerts()

    assert result.emails == [] and result.skipped[0].reason == "dkim_not_passed"
    assert len(calls(http)) == 2


def test_the_metadata_request_asks_for_the_authentication_results():
    _, http = fetched(auth_results())

    query = parse_qs(urlsplit(http.request_sequence[1][0]).query)
    assert query["metadataHeaders"] == ["From", "Authentication-Results"]


def test_dkim_checking_can_be_switched_off_for_trusted_setups():
    result, _ = fetched(None, require_dkim=False)

    assert len(result.emails) == 1


def test_the_dkim_flag_comes_from_the_settings(tmp_path):
    from jobagent.services import gmail as gmail_service

    LocalFileStore(tmp_path).put(TOKEN_KEY, json.dumps(token_info()).encode())
    on = gmail_service.build_gmail_client(GmailSettings(data_dir=tmp_path))
    off = gmail_service.build_gmail_client(
        GmailSettings(data_dir=tmp_path, gmail_require_dkim=False)
    )

    assert on._require_dkim is True and off._require_dkim is False


def test_fetch_ids_skips_what_the_caller_already_has():
    svc, http = service(metadata(ALERT_FROM), raw(raw_message()))

    result = client(svc).fetch_ids(["old", "new"], skip={"old"})

    assert [e.message_id for e in result.emails] == ["new"]
    assert result.already_processed == 1


# --- trouble at the token endpoint, through the real google-auth refresh -------------------------


def refreshing_service(*replies):
    """A service whose credentials need a refresh first: the first scripted answer is the
    token endpoint's, the rest are Gmail's. Real Credentials / AuthorizedHttp / _client code."""
    from google.oauth2.credentials import Credentials
    from google_auth_httplib2 import AuthorizedHttp
    from googleapiclient.discovery import build
    from googleapiclient.http import HttpMockSequence

    credentials = Credentials(
        token=None,
        refresh_token=SECRET,
        token_uri="https://token.example/token",
        client_id="id",
        client_secret="secret",
        scopes=[READONLY],
    )
    http = HttpMockSequence(list(replies))
    return build("gmail", "v1", http=AuthorizedHttp(credentials, http=http), cache_discovery=False)


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (502, "<html><h1>Bad Gateway</h1></html>"),  # not JSON: google-auth says retryable=False
        (500, "oops"),
        (503, '{"error": "server_error"}'),
        (403, "<html>proxy says no</html>"),
        (500, ""),
    ],
)
def test_a_failing_token_endpoint_says_try_later_not_re_authorise(status, body):
    # google-auth retries 5xx answers itself, so the endpoint keeps answering the same
    svc = refreshing_service(*[({"status": str(status)}, body)] * 6)

    with pytest.raises(GmailApiError, match="try again later") as caught:
        client(svc).list_message_ids()

    assert not isinstance(caught.value, GmailAuthError)
    assert "gmail auth" not in str(caught.value)
    assert SECRET not in str(caught.value) and "Bad Gateway" not in str(caught.value)
    assert caught.value.__context__ is None


@pytest.mark.parametrize(
    "body",
    [
        '{"error": "invalid_grant", "error_description": "Token has been expired or revoked."}',
        '{"error": "invalid_client"}',
        '{"error": "unauthorized_client"}',
    ],
)
def test_a_json_oauth_rejection_asks_for_re_authorisation(body):
    svc = refreshing_service(({"status": "400"}, body))

    with pytest.raises(GmailAuthError, match="jobagent gmail auth"):
        client(svc).list_message_ids()


def test_an_unreadable_200_from_the_token_endpoint_is_a_temporary_failure():
    svc = refreshing_service(({"status": "200"}, "this is not json"))

    with pytest.raises(GmailApiError, match="unreadable answer; try again later") as caught:
        client(svc).list_message_ids()

    assert caught.value.__context__ is None


def test_a_type_error_from_somewhere_else_is_not_hidden():
    svc = _service_failing_with(TypeError("bug in our own code"))

    with pytest.raises(TypeError, match="bug in our own code"):
        client(svc).list_message_ids()


def test_a_good_refresh_goes_on_to_the_api_call():
    token = '{"access_token": "ya29.new", "expires_in": 3600, "token_type": "Bearer"}'
    svc = refreshing_service(({"status": "200"}, token), message_list(["m1"]))

    assert client(svc).list_message_ids() == ["m1"]


# --- QA round: the sender controls parts of the header, so it is read as RFC 8601 reads it ------------


@pytest.mark.parametrize(
    ("header", "domains"),
    [
        # the reported injection: a fake result hidden in the quoted smtp.mailfrom of an SPF result
        (
            'mx.google.com; dkim=pass header.i=@evil.example; spf=pass smtp.mailfrom="x;dkim=pass header.d=linkedin.com"@evil.example',
            {"evil.example"},
        ),
        (
            'mx.google.com; dkim=fail header.i=@evil.example; spf=pass smtp.mailfrom="x;dkim=pass header.d=linkedin.com"@evil.example',
            set(),
        ),
        # a ")" inside a quoted string does not end a comment (there is no comment here)
        (
            'mx.google.com; dkim=fail header.i=@evil.example; spf=pass smtp.mailfrom="x) dkim=pass header.d=linkedin.com (a"@evil.example',
            set(),
        ),
        # an escaped quote does not end the string
        (
            'mx.google.com; dkim=fail header.d=evil.example; spf=pass smtp.mailfrom="a\\";dkim=pass header.d=linkedin.com"@x.example',
            set(),
        ),
        # the method must start the result
        (["mx.google.com; x-dkim=pass header.d=linkedin.com"][0], set()),
        ("mx.google.com; dkimx=pass header.d=linkedin.com", set()),
        ("mx.google.com; notdkim=pass header.d=linkedin.com", set()),
        ("mx.google.com; spf=pass reason=dkim=pass header.d=linkedin.com", set()),
        # nested comments
        (
            "mx.google.com; dkim=fail (outer (inner) dkim=pass header.d=linkedin.com) header.i=@evil.example",
            set(),
        ),
        ("mx.google.com; dkim=pass (a (b) c) header.d=linkedin.com", {"linkedin.com"}),
        # a quote inside a comment is just a character
        ('mx.google.com; dkim=pass (an " odd comment) header.d=linkedin.com', {"linkedin.com"}),
        # a parenthesis inside a comment, escaped
        ("mx.google.com; dkim=pass (a \\) b) header.d=linkedin.com", {"linkedin.com"}),
        # open quotes / comments: nothing is believed
        ('mx.google.com; dkim=pass header.d=linkedin.com; spf=pass smtp.mailfrom="open', set()),
        ("mx.google.com; dkim=pass header.d=linkedin.com (never closed", set()),
        ("mx.google.com; dkim=pass header.d=linkedin.com\\", set()),
        # the signing domain is a plain token, never a quoted string or a path
        ('mx.google.com; dkim=pass header.d="linkedin.com"', set()),
        ("mx.google.com; dkim=pass header.d=linkedin.com/evil", set()),
        ("mx.google.com; dkim=pass header.d=-linkedin.com", set()),
        ("mx.google.com; dkim=pass header.d=linkedin", set()),
        ("mx.google.com; dkim=pass header.d=linkedin.com.", {"linkedin.com"}),
        # folding and spacing
        (
            "mx.google.com;\r\n dkim=pass\r\n header.i=@linkedin.com\r\n header.s=s1",
            {"linkedin.com"},
        ),
        ("mx.google.com ; dkim = pass header.d = linkedin.com", {"linkedin.com"}),
        # only the leading run of dkim results is read: a dkim result after another method
        # is not looked at (Gmail writes dkim first)
        (
            "mx.google.com; spf=pass smtp.mailfrom=a@x.example; dkim=pass header.i=@indeed.com",
            set(),
        ),
        ("mx.google.com; dkim=pass header.i=@indeed.com; dmarc=pass; arc=pass", {"indeed.com"}),
    ],
)
def test_dkim_header_is_read_like_rfc_8601(header, domains):
    assert dkim_pass_domains([header]) == domains


def test_the_reported_forgery_is_not_downloaded():
    forged = (
        "mx.google.com; dkim=pass header.i=@evil.example; "
        'spf=pass smtp.mailfrom="x;dkim=pass header.d=linkedin.com"@evil.example'
    )
    svc, http = service(message_list(["m1"]), metadata(ALERT_FROM, auth=forged), raw(raw_message()))

    result = client(svc).fetch_alerts()

    assert result.emails == [] and result.skipped[0].reason == "dkim_not_passed"
    assert len(calls(http)) == 2  # the body was never requested


# --- QA round 2: text after the dkim results is the sender's, so it is not read ------------------

# What Gmail really writes (checked against real alert emails: dkim first, header.i only).
REAL_LINKEDIN = (
    "mx.google.com; dkim=pass header.i=@maile.linkedin.com header.s=li1 header.b=AbCdEf12; "
    "dkim=pass header.i=@linkedin.com header.s=li2 header.b=GhIjKl34; "
    "spf=pass (google.com: domain of bounces@maile.linkedin.com designates 1.2.3.4 as permitted "
    "sender) smtp.mailfrom=bounces@maile.linkedin.com; "
    "dmarc=pass (p=REJECT sp=REJECT dis=NONE) header.from=linkedin.com"
)
REAL_INDEED = (
    "mx.google.com; dkim=pass header.i=@match.indeed.com header.s=indeed1 header.b=MnOpQr56; "
    "spf=pass (google.com: domain of bounce@match.indeed.com designates 5.6.7.8 as permitted "
    "sender) smtp.mailfrom=bounce@match.indeed.com; "
    "dmarc=pass (p=REJECT sp=REJECT dis=NONE) header.from=indeed.com"
)
INJECTED_SPF = (
    "mx.google.com; dkim=pass header.i=@evil.example; spf=pass (google.com: domain of "
    '"a)x;dkim=pass header.d=linkedin.com;("@evil.example designates 1.2.3.4) '
    'smtp.mailfrom="a)x;dkim=pass header.d=linkedin.com;("@evil.example'
)
INJECTED_DMARC = (
    "mx.google.com; dkim=pass header.i=@evil.example; spf=fail smtp.mailfrom=a@evil.example; "
    'dmarc=fail (p=NONE) header.from="a)x;dkim=pass header.d=linkedin.com;("@evil.example'
)


def test_the_real_linkedin_shape_passes_with_both_signing_domains():
    assert dkim_pass_domains([REAL_LINKEDIN]) == {"maile.linkedin.com", "linkedin.com"}


def test_the_real_indeed_shape_passes():
    assert dkim_pass_domains([REAL_INDEED]) == {"match.indeed.com"}


@pytest.mark.parametrize("header", [REAL_LINKEDIN, REAL_INDEED])
def test_real_headers_get_their_mail_downloaded(header):
    sender = (
        "LinkedIn <jobalerts-noreply@linkedin.com>" if "linkedin" in header else "alert@indeed.com"
    )
    svc, _ = service(message_list(["m1"]), metadata(sender, auth=header), raw(raw_message()))

    assert [e.message_id for e in client(svc).fetch_alerts().emails] == ["m1"]


@pytest.mark.parametrize("header", [INJECTED_SPF, INJECTED_DMARC])
def test_a_fake_result_hidden_in_an_spf_or_dmarc_value_is_never_read(header):
    assert dkim_pass_domains([header]) == {"evil.example"}  # only the real (forger's) signature


@pytest.mark.parametrize("header", [INJECTED_SPF, INJECTED_DMARC])
def test_the_forgeries_are_not_downloaded(header):
    svc, http = service(message_list(["m1"]), metadata(ALERT_FROM, auth=header), raw(raw_message()))

    result = client(svc).fetch_alerts()

    assert result.emails == [] and result.skipped[0].reason == "dkim_not_passed"
    assert len(calls(http)) == 2


@pytest.mark.parametrize(
    "header",
    [
        # the forged segment would come first only if dkim were absent: nothing is read then
        'mx.google.com; spf=pass smtp.mailfrom="a)x;dkim=pass header.d=linkedin.com;("@evil.example',
        "mx.google.com; spf=pass; dkim=pass header.i=@linkedin.com",
        "mx.google.com; dmarc=pass header.from=linkedin.com; dkim=pass header.i=@linkedin.com",
        "mx.google.com; arc=pass; dkim=pass header.d=linkedin.com",
    ],
)
def test_nothing_after_the_first_other_method_is_read(header):
    assert dkim_pass_domains([header]) == set()


def test_a_failed_dkim_result_does_not_end_the_run_of_dkim_results():
    header = (
        "mx.google.com; dkim=fail header.i=@evil.example; "
        "dkim=pass header.i=@linkedin.com; spf=pass"
    )

    assert dkim_pass_domains([header]) == {"linkedin.com"}


@pytest.mark.parametrize(
    ("header", "domains"),
    [
        # identity below the signing domain: fine
        (
            "mx.google.com; dkim=pass header.d=linkedin.com header.i=@mail.linkedin.com",
            {"linkedin.com"},
        ),
        ("mx.google.com; dkim=pass header.d=linkedin.com header.i=@linkedin.com", {"linkedin.com"}),
        (
            "mx.google.com; dkim=pass header.d=linkedin.com header.i=news@linkedin.com",
            {"linkedin.com"},
        ),
        # identity outside it: the signature does not vouch for that identity
        ("mx.google.com; dkim=pass header.d=evil.example header.i=@linkedin.com", set()),
        ("mx.google.com; dkim=pass header.d=linkedin.com header.i=@evil.example", set()),
        ("mx.google.com; dkim=pass header.d=linkedin.com header.i=@notlinkedin.com", set()),
        ("mx.google.com; dkim=pass header.d=mail.linkedin.com header.i=@linkedin.com", set()),
        # an identity that is not a plain address
        ("mx.google.com; dkim=pass header.i=a;b@linkedin.com", set()),
        ("mx.google.com; dkim=pass header.i=x/y@linkedin.com", set()),
    ],
)
def test_identity_and_signing_domain_must_agree(header, domains):
    assert dkim_pass_domains([header]) == domains


# ---- container login: address, port, no browser, and the scope check (P9-4) ------------------


def test_the_login_server_address_port_and_browser_are_passed_through(client_file, tmp_path):
    store = LocalFileStore(tmp_path / "data")

    run_auth_flow(client_file, store, bind_addr="0.0.0.0", port=8765, open_browser=False)

    kwargs = _RealShapeFlow.run_kwargs
    assert kwargs["bind_addr"] == "0.0.0.0" and kwargs["port"] == 8765
    assert kwargs["open_browser"] is False
    assert kwargs["host"] == "localhost"  # Google only redirects a desktop client to localhost


def test_the_defaults_still_open_a_browser_on_a_free_local_port(client_file, tmp_path):
    run_auth_flow(client_file, LocalFileStore(tmp_path / "data"))

    kwargs = _RealShapeFlow.run_kwargs
    assert kwargs["bind_addr"] == "localhost" and kwargs["port"] == 0
    assert kwargs["open_browser"] is True


def _store_with(tmp_path, token: object) -> LocalFileStore:
    store = LocalFileStore(tmp_path / "data")
    store.put(TOKEN_KEY, json.dumps(token).encode() if not isinstance(token, bytes) else token)
    return store


def test_token_scopes_reports_what_the_stored_token_was_granted(tmp_path):
    from jobagent.ingest.gmail import token_scopes

    assert token_scopes(_store_with(tmp_path, {"scopes": [READONLY]})) == {READONLY}
    extra = {"scopes": [READONLY, "https://www.googleapis.com/auth/gmail.send"]}
    assert len(token_scopes(_store_with(tmp_path, extra))) == 2


@pytest.mark.parametrize(
    "token",
    [{}, {"scopes": "gmail.readonly"}, {"scopes": [1]}, b"not json", [1, 2]],
)
def test_token_scopes_refuses_a_missing_or_malformed_token(tmp_path, token):
    from jobagent.ingest.gmail import token_scopes

    with pytest.raises(GmailAuthError, match="no usable Gmail token"):
        token_scopes(_store_with(tmp_path, token))
    with pytest.raises(GmailAuthError):
        token_scopes(LocalFileStore(tmp_path / "empty"))  # no file at all


def test_the_check_passes_only_for_a_readonly_token(tmp_path):
    from jobagent.services import gmail as service
    from jobagent.settings import GmailSettings

    settings = GmailSettings(data_dir=tmp_path / "data")
    _store_with(tmp_path, {"scopes": [READONLY]})
    service.check_token_scopes(settings)  # no error

    _store_with(tmp_path, {"scopes": [READONLY, "https://mail.google.com/"]})
    with pytest.raises(GmailAuthError, match="other than gmail.readonly"):
        service.check_token_scopes(settings)
    _store_with(tmp_path, {"scopes": []})
    with pytest.raises(GmailAuthError):
        service.check_token_scopes(settings)


def test_the_cli_exposes_the_options_and_the_check_command(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from jobagent.cli.main import app

    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("COLUMNS", "200")
    runner = CliRunner()
    help_text = re.sub(
        r"\x1b\[[0-9;]*m", "", runner.invoke(app, ["gmail", "auth", "--help"]).output
    )
    for option in ("--host", "--port", "--no-browser"):
        assert option in help_text

    monkeypatch.setenv("JOBAGENT_DATA_DIR", str(tmp_path / "data"))
    assert runner.invoke(app, ["gmail", "check"]).exit_code == 1  # no token yet
    _store_with(tmp_path, {"scopes": [READONLY]})
    ok = runner.invoke(app, ["gmail", "check"])
    assert ok.exit_code == 0 and "gmail.readonly only" in ok.output
    _store_with(tmp_path, {"scopes": [READONLY, "https://mail.google.com/"]})
    bad = runner.invoke(app, ["gmail", "check"])
    assert bad.exit_code == 1 and "other than gmail.readonly" in bad.output
