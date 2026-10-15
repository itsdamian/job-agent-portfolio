"""Link normalisation and job-ID extraction (Task 16). Table driven; no network."""

# ruff: noqa: E501  (the case table reads best with whole URLs on a line)

import ast
import base64
import gzip
import json
import socket
import zlib
from pathlib import Path
from urllib.parse import quote

import pytest

from jobagent.core import urls
from jobagent.core.urls import InvalidJobUrlError, JobUrl, normalize_job_url

LI_ID = "3912345678"
JK = "0123456789abcdef"
LI = f"https://www.linkedin.com/jobs/view/{LI_ID}"
IN_TW = f"https://tw.indeed.com/viewjob?jk={JK}"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Any attempt to open a connection fails the test: normalising must stay offline."""

    def refuse(*args, **kwargs):
        raise AssertionError("normalize_job_url tried to use the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def enc(url: str) -> str:
    return quote(url, safe="")


def known(url: str, source: str, job_id: str, normalized: str):
    return pytest.param(url, JobUrl(normalized, source, job_id), id=f"{source}-{url[:50]}")


def opaque(url: str, normalized: str, source: str | None):
    return pytest.param(url, JobUrl(normalized, source, None), id=f"noid-{url[:50]}")


INNER_LI = enc(f"https://www.linkedin.com/comm/jobs/view/{LI_ID}?trackingId=x")
INNER_IN = enc(f"https://tw.indeed.com/viewjob?jk={JK}&tk=1abc")

CASES = [
    # --- LinkedIn -------------------------------------------------------------------
    known(
        f"https://www.linkedin.com/comm/jobs/view/{LI_ID}/?trackingId=abc%3D%3D&refId=r1"
        "&midToken=m&midSig=s&trk=eml-job_alert_digest-job_card-0&trkEmail=eml-x&lipi=urn%3Ali",
        "linkedin",
        LI_ID,
        LI,
    ),
    known(f"https://www.linkedin.com/jobs/view/{LI_ID}/", "linkedin", LI_ID, LI),
    known(f"https://www.linkedin.com/jobs/view/{LI_ID}", "linkedin", LI_ID, LI),
    known(f"HTTPS://WWW.LINKEDIN.COM/jobs/view/{LI_ID}/?utm_source=x", "linkedin", LI_ID, LI),
    known(f"http://linkedin.com/jobs/view/{LI_ID}", "linkedin", LI_ID, LI),
    known(f"https://tw.linkedin.com/jobs/view/{LI_ID}?refId=1", "linkedin", LI_ID, LI),
    known(
        f"https://www.linkedin.com/jobs/view/senior-backend-engineer-at-acme-{LI_ID}?refId=1",
        "linkedin",
        LI_ID,
        LI,
    ),
    known(
        f"https://www.linkedin.com/jobs/view/senior-backend-engineer-at-acme-{LI_ID}/?x=1#frag",
        "linkedin",
        LI_ID,
        LI,
    ),
    known(
        f"https://www.linkedin.com/jobs/collections/recommended/?currentJobId={LI_ID}&utm_x=1",
        "linkedin",
        LI_ID,
        LI,
    ),
    known(f"https://www.linkedin.com:443/jobs/view/{LI_ID}", "linkedin", LI_ID, LI),
    known(f"https://user:hunter2@www.linkedin.com/jobs/view/{LI_ID}", "linkedin", LI_ID, LI),
    # wrappers: ID inside an encoded inner link (once, twice, three times)
    known(f"https://www.linkedin.com/e/v2?e=abc&url={INNER_LI}", "linkedin", LI_ID, LI),
    known(f"https://www.linkedin.com/e/v2?url={enc(INNER_LI)}", "linkedin", LI_ID, LI),
    known(f"https://www.linkedin.com/e/v2?url={enc(enc(INNER_LI))}", "linkedin", LI_ID, LI),
    known(f"https://email.example-tracker.com/c?u={INNER_LI}&x=1", "linkedin", LI_ID, LI),
    # --- Indeed ---------------------------------------------------------------------
    known(f"{IN_TW}&tk=1abc&from=ja&utm_source=x&vjs=3", "indeed", JK, IN_TW),
    known(f"https://tw.indeed.com/rc/clk?jk={JK}&fccid=aa&vjs=3", "indeed", JK, IN_TW),
    known(f"https://tw.indeed.com/viewjob?jk={JK.upper()}", "indeed", JK, IN_TW),
    known(
        f"https://www.indeed.com/viewjob?jk={JK}",
        "indeed",
        JK,
        f"https://www.indeed.com/viewjob?jk={JK}",
    ),
    known(
        f"https://www.indeed.co.uk/rc/clk?jk={JK}",
        "indeed",
        JK,
        f"https://www.indeed.co.uk/viewjob?jk={JK}",
    ),
    known(
        f"https://uk.indeed.com/viewjob?jk={JK}",
        "indeed",
        JK,
        f"https://uk.indeed.com/viewjob?jk={JK}",
    ),
    known(
        f"https://indeed.com.br/viewjob?jk={JK}",
        "indeed",
        JK,
        f"https://indeed.com.br/viewjob?jk={JK}",
    ),
    known(
        f"https://m.indeed.com/viewjob?jk={JK}",
        "indeed",
        JK,
        f"https://www.indeed.com/viewjob?jk={JK}",
    ),
    known(
        f"https://cts.indeed.com/v3/H4sIAAAA?jk={JK}&tk=1",
        "indeed",
        JK,
        f"https://www.indeed.com/viewjob?jk={JK}",
    ),
    known(f"https://tw.indeed.com/jobs?q=python&vjk={JK}", "indeed", JK, IN_TW),
    known(f"https://tw.indeed.com/jobs?q=python&jk={JK}&vjk={'a' * 16}", "indeed", JK, IN_TW),
    # wrappers: jk only inside an encoded inner link
    known(f"https://cts.indeed.com/v3/H4sI?redirect={INNER_IN}", "indeed", JK, IN_TW),
    known(f"https://click.indeed.com/?url={enc(INNER_IN)}", "indeed", JK, IN_TW),
    known(f"https://click.indeed.com/?url={enc(enc(INNER_IN))}&x=1", "indeed", JK, IN_TW),
    known(f"https://links.example-tracker.com/track?a=1&target={INNER_IN}", "indeed", JK, IN_TW),
    known(
        f"https://tw.indeed.com/rc/clk?x=1&redirect={enc(f'https://tw.indeed.com/viewjob?jk={JK}')}",
        "indeed",
        JK,
        IN_TW,
    ),
    # --- links without a usable ID --------------------------------------------------
    opaque(
        "https://www.linkedin.com/jobs/search/?keywords=python&utm_medium=email&trk=abc",
        "https://www.linkedin.com/jobs/search?keywords=python",
        "linkedin",
    ),
    opaque(  # too short to be a job ID
        "https://www.linkedin.com/jobs/view/12345",
        "https://www.linkedin.com/jobs/view/12345",
        "linkedin",
    ),
    opaque(  # a slug ending in a year is not an ID
        "https://www.linkedin.com/jobs/view/backend-engineer-2024",
        "https://www.linkedin.com/jobs/view/backend-engineer-2024",
        "linkedin",
    ),
    opaque(  # opaque click wrapper: the ID is not in the URL and we never follow redirects
        "https://tw.indeed.com/pagead/clk?mo=r&ad=-6NYlbfkN0&utm_source=x",
        "https://tw.indeed.com/pagead/clk?ad=-6NYlbfkN0&mo=r",
        "indeed",
    ),
    opaque(
        "https://cts.indeed.com/v3/H4sIAAAAAAAA", "https://cts.indeed.com/v3/H4sIAAAAAAAA", "indeed"
    ),
    opaque(
        "https://tw.indeed.com/viewjob?jk=xyz", "https://tw.indeed.com/viewjob?jk=xyz", "indeed"
    ),
    opaque(  # 15 hex characters
        f"https://tw.indeed.com/viewjob?jk={JK[:15]}",
        f"https://tw.indeed.com/viewjob?jk={JK[:15]}",
        "indeed",
    ),
    opaque(  # 17 hex characters
        f"https://tw.indeed.com/viewjob?jk={JK}0",
        f"https://tw.indeed.com/viewjob?jk={JK}0",
        "indeed",
    ),
    opaque(
        f"https://tw.indeed.com/viewjob?jk={JK}g",
        f"https://tw.indeed.com/viewjob?jk={JK}g",
        "indeed",
    ),
    # --- sites we have no parser for ------------------------------------------------
    opaque(
        "https://jobs.example.com/openings/42/?utm_source=a&ref=b&refId=c#apply",
        "https://jobs.example.com/openings/42?ref=b",
        None,
    ),
    opaque("https://Jobs.Example.com:8443/a/b/", "https://jobs.example.com:8443/a/b", None),
    opaque("http://jobs.example.com:80/a", "http://jobs.example.com/a", None),
    opaque("https://example.com", "https://example.com", None),
    opaque("https://example.com/", "https://example.com/", None),
    opaque("https://example.com/?b=2&a=1", "https://example.com/?a=1&b=2", None),
    opaque("https://example.com/?a=1&b=2", "https://example.com/?a=1&b=2", None),
    opaque(
        "https://example.com/job?id=7&gclid=g&fbclid=f&mc_cid=m",
        "https://example.com/job?id=7",
        None,
    ),
    opaque("  https://example.com/a \n", "https://example.com/a", None),
    opaque("https://example.com./a", "https://example.com/a", None),
    opaque("https://user:pw@example.com/a", "https://example.com/a", None),
    # --- look-alike hosts must not be taken for the real sites ----------------------
    opaque(
        f"https://notlinkedin.com/jobs/view/{LI_ID}",
        f"https://notlinkedin.com/jobs/view/{LI_ID}",
        None,
    ),
    opaque(
        f"https://linkedin.com.evil.example/jobs/view/{LI_ID}",
        f"https://linkedin.com.evil.example/jobs/view/{LI_ID}",
        None,
    ),
    opaque(
        f"https://evil.example/linkedin.com/jobs/view/{LI_ID}",
        f"https://evil.example/linkedin.com/jobs/view/{LI_ID}",
        None,
    ),
    opaque(
        f"https://notindeed.com/viewjob?jk={JK}", f"https://notindeed.com/viewjob?jk={JK}", None
    ),
    opaque(
        f"https://indeed.com.evil.example/viewjob?jk={JK}",
        f"https://indeed.com.evil.example/viewjob?jk={JK}",
        None,
    ),
    opaque(  # jk on a non-Indeed host is not a job key
        f"https://evil.example/?jk={JK}", f"https://evil.example/?jk={JK}", None
    ),
    opaque(  # inner link that is not Indeed carries a jk-looking value
        f"https://cts.indeed.com/v3/H4sI?redirect={enc(f'https://evil.example/?jk={JK}')}",
        f"https://cts.indeed.com/v3/H4sI?redirect={enc(f'https://evil.example/?jk={JK}')}",
        "indeed",
    ),
]


@pytest.mark.parametrize(("raw", "expected"), CASES)
def test_normalize(raw, expected):
    assert normalize_job_url(raw) == expected


@pytest.mark.parametrize(("raw", "expected"), CASES)
def test_normalising_twice_changes_nothing(raw, expected):
    once = normalize_job_url(raw)
    assert normalize_job_url(once.url) == once


def test_param_order_does_not_matter_without_an_id():
    a = normalize_job_url("https://jobs.example.com/x?b=2&a=1&utm_source=z")
    b = normalize_job_url("https://jobs.example.com/x?a=1&b=2")
    assert a == b


def test_same_job_from_different_links_gets_one_identity():
    links = [
        f"https://www.linkedin.com/comm/jobs/view/{LI_ID}/?trackingId=1&refId=2",
        f"https://www.linkedin.com/jobs/view/some-title-at-acme-{LI_ID}",
        f"https://www.linkedin.com/e/v2?url={INNER_LI}",
        f"https://tw.linkedin.com/jobs/collections/recommended/?currentJobId={LI_ID}",
    ]
    assert {normalize_job_url(link) for link in links} == {JobUrl(LI, "linkedin", LI_ID)}


def test_outer_id_wins_over_a_nested_one():
    other = "f" * 16
    inner = enc(f"https://tw.indeed.com/viewjob?jk={other}")

    result = normalize_job_url(f"https://cts.indeed.com/v3/x?jk={JK}&redirect={inner}")

    assert result.job_id == JK


def test_first_nested_link_with_an_id_wins():
    first = "a" * 16
    inner_a = enc(f"https://tw.indeed.com/viewjob?jk={first}")
    inner_b = enc(f"https://tw.indeed.com/viewjob?jk={JK}")

    result = normalize_job_url(f"https://click.example.com/?one={inner_a}&two={inner_b}")

    assert result.job_id == first


def test_nesting_beyond_the_limit_is_opaque():
    link = f"https://tw.indeed.com/viewjob?jk={JK}"
    for _ in range(urls.MAX_DEPTH):
        link = f"https://click.example.com/?u={enc(link)}"
    assert normalize_job_url(link).job_id == JK  # exactly at the limit

    too_deep = f"https://click.example.com/?u={enc(link)}"
    assert normalize_job_url(too_deep).job_id is None


def test_nested_junk_values_are_ignored():
    link = f"https://click.example.com/?a=http%3A%2F%2F&b=https%3A%2F%2F%5Bbad&c=x&u={INNER_IN}"

    assert normalize_job_url(link).job_id == JK


def test_credentials_never_survive():
    for raw in (
        f"https://user:hunter2@www.linkedin.com/jobs/view/{LI_ID}",
        "https://user:hunter2@example.com/a?x=1",
        f"https://click.example.com/?u={enc('https://user:hunter2@tw.indeed.com/viewjob?jk=' + JK)}",
    ):
        assert "hunter2" not in normalize_job_url(raw).url


def test_a_tracking_token_does_not_leak_into_the_normalised_link():
    raw = (
        f"https://www.linkedin.com/comm/jobs/view/{LI_ID}?trackingId=SECRET-TOKEN&midSig=SECRET-SIG"
    )

    assert "SECRET" not in normalize_job_url(raw).url


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "not a url",
        "example.com/job",
        "//example.com/job",
        "/jobs/view/3912345678",
        "ftp://example.com/job",
        "javascript:alert(1)",
        "data:text/html,<b>x</b>",
        "file:///etc/passwd",
        "mailto:a@b.example",
        "https://",
        "https:///path",
        "https://[::1/job",
        "https://example.com:99999/job",
        "https://example.com:abc/job",
        "https://exa mple.com/job",
        "https://example.com/a\nb",
        "https://example.com/\x00",
        "https://" + "a" * 70 + ".example.com/job",  # label longer than 63 characters
        "https://example.com/" + "a" * urls.MAX_URL_LENGTH,
    ],
)
def test_unusable_links_raise_without_echoing_them(raw):
    with pytest.raises(InvalidJobUrlError) as caught:
        normalize_job_url(raw)

    message = str(caught.value)
    assert message
    assert raw.strip()[:12] not in message or not raw.strip()
    assert isinstance(caught.value, ValueError)


def test_error_message_has_no_url_content():
    with pytest.raises(InvalidJobUrlError) as caught:
        normalize_job_url("ftp://user:hunter2@example.com/secret-path?token=SECRET")

    assert "hunter2" not in str(caught.value)
    assert "SECRET" not in str(caught.value)
    assert "secret-path" not in str(caught.value)


def test_non_string_is_a_type_error():
    with pytest.raises(TypeError):
        normalize_job_url(None)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        normalize_job_url(b"https://example.com")  # type: ignore[arg-type]


def test_too_many_query_fields_are_treated_as_opaque():
    query = "&".join(f"p{i}=1" for i in range(500))

    result = normalize_job_url(f"https://example.com/a?{query}&jk={JK}")

    assert result == JobUrl("https://example.com/a", None, None)


def test_unicode_host_is_converted_to_ascii():
    assert normalize_job_url("https://例え.jp/a").url == "https://xn--r8jz45g.jp/a"


# --- the module stays offline by construction ---------------------------------------------


def test_module_imports_nothing_that_can_open_a_connection():
    source = Path(urls.__file__).read_text(encoding="utf-8")
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    assert imported <= {
        "base64",
        "binascii",
        "dataclasses",
        "json",
        "re",
        "typing",
        "urllib.parse",
        "zlib",
    }


# --- Indeed's cts.indeed.com/v3/<token>/<signature> links (Task 16b) -----------------------

# A real alert-mail token with every personal value replaced: gzip + base64url of
# {"u": "<link with jk=0123456789abcdef>", "m": {...}}.
CTS_TOKEN = (
    "H4sIAAAAAAAC_12P2wqCQBCG32WhvSoP2VGQCCqobnuB3XE8rbqyrVmI795KINrPzM3_MYe_JTXxSaJ19fRtWzdW"
    "WoaIoQWysBXYkItDJgLHXXqr9Wa72zMOIUY0UrIIkOWo9CJiAqkWgcumopwHl-P9PO6ZdzJF3wJ-jKqs6kf5VGRO"
    "CuK3hAHIutTX0PzoOoMMZnF8k_wPuAZAnoJ4JErWcWKgVjUO7qdCY71SbDLZ3-hTGGOUw5ha9Dv_spCu-wJCLombKgEAAA"
)
CTS_SIGNATURE = "Zm9vYmFyYmF6cXV4MTIzNDU2Nzg5MGFiY2RlZmdoaWo"
CTS_JK = "0123456789abcdef"


def cts(payload, *, signature=CTS_SIGNATURE) -> str:
    """A cts link whose token is gzip + base64url of ``payload`` (any JSON value or bytes)."""
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    token = base64.urlsafe_b64encode(gzip.compress(raw, mtime=0)).decode().rstrip("=")
    return f"https://cts.indeed.com/v3/{token}/{signature}"


def test_a_real_shaped_token_yields_the_job_key():
    # the fixture really is what it claims to be
    padded = CTS_TOKEN.replace("\n", "") + "=" * (-len(CTS_TOKEN) % 4)
    decoded = json.loads(gzip.decompress(base64.urlsafe_b64decode(padded)))
    assert decoded["u"].startswith("https://tw.indeed.com/rc/clk?jk=" + CTS_JK)

    assert normalize_job_url(f"https://cts.indeed.com/v3/{CTS_TOKEN}/{CTS_SIGNATURE}") == JobUrl(
        f"https://tw.indeed.com/viewjob?jk={CTS_JK}", "indeed", CTS_JK
    )


def test_the_same_job_in_two_emails_gets_one_identity():
    first = normalize_job_url(cts({"u": f"https://tw.indeed.com/rc/clk?jk={JK}&tk=aaa"}))
    second = normalize_job_url(
        cts({"u": f"https://tw.indeed.com/rc/clk?tk=bbb&jk={JK.upper()}"}, signature="other")
    )

    assert first == second == JobUrl(f"https://tw.indeed.com/viewjob?jk={JK}", "indeed", JK)


@pytest.mark.parametrize(
    ("inner", "expected_url"),
    [
        (f"https://tw.indeed.com/rc/clk?jk={JK}", f"https://tw.indeed.com/viewjob?jk={JK}"),
        (f"https://www.indeed.com/viewjob?jk={JK}", f"https://www.indeed.com/viewjob?jk={JK}"),
        (f"https://tw.indeed.com/viewjob?vjk={JK}", f"https://tw.indeed.com/viewjob?jk={JK}"),
        (f"https://cts.indeed.com/x?jk={JK}", f"https://www.indeed.com/viewjob?jk={JK}"),
    ],
)
def test_the_inner_link_is_read_like_any_indeed_link(inner, expected_url):
    assert normalize_job_url(cts({"u": inner})) == JobUrl(expected_url, "indeed", JK)


def test_a_token_may_nest_another_wrapper():
    inner = f"https://cts.indeed.com/v3/{cts({'u': f'https://tw.indeed.com/rc/clk?jk={JK}'}).split('/v3/')[1]}"

    assert normalize_job_url(cts({"u": inner})).job_id == JK


def test_the_standard_base64_alphabet_and_missing_padding_are_both_handled():
    raw = gzip.compress(
        json.dumps({"u": f"https://tw.indeed.com/rc/clk?jk={JK}"}).encode(), mtime=0
    )
    padded = base64.urlsafe_b64encode(raw).decode()
    unpadded = padded.rstrip("=")

    for token in (padded, unpadded):
        assert normalize_job_url(f"https://cts.indeed.com/v3/{token}/sig").job_id == JK


@pytest.mark.parametrize(
    "payload",
    [
        {"u": "https://tw.indeed.com/legal"},  # a link with no job key (footer, opt-out)
        {"u": "https://tw.indeed.com/pagead/clk?mo=r&ad=-6NYlbfkN0"},
        {"m": {"jk": JK}},  # no "u"
        {"u": 12345},
        {"u": None},
        ["https://tw.indeed.com/rc/clk?jk=" + JK],
        "https://tw.indeed.com/rc/clk?jk=" + JK,
        {"u": "not a url"},
        {"u": "javascript:alert(1)"},
        {"u": f"https://evil.example/rc/clk?jk={JK}"},  # the key counts only on an Indeed host
        {"u": f"https://indeed.com.evil.example/rc/clk?jk={JK}"},
        {"u": f"https://tw.indeed.com/rc/clk?jk={JK[:-1]}"},  # 15 characters
        {"u": f"https://tw.indeed.com/rc/clk?jk={'z' * 16}"},  # not hex
        {"u": "https://tw.indeed.com/rc/clk?jk=" + JK + "\u0000"},  # control character
    ],
)
def test_a_token_without_a_usable_job_key_falls_back_to_the_link_key(payload):
    raw = cts(payload)

    result = normalize_job_url(raw)

    assert result.job_id is None and result.source == "indeed"
    assert result.url.startswith("https://cts.indeed.com/v3/")


def test_a_corrupt_token_does_not_raise_and_falls_back():
    for token in ("H4sI", "H4sIAAAA", "!!!!", "A", "AAAA" * 100, "H4sIAAAAAAAC_12P"):
        result = normalize_job_url(f"https://cts.indeed.com/v3/{token}/sig")
        assert result.job_id is None


def test_a_token_that_is_not_gzip_falls_back():
    plain = base64.urlsafe_b64encode(json.dumps({"u": f"https://tw.indeed.com/?jk={JK}"}).encode())
    zlibbed = base64.urlsafe_b64encode(
        zlib.compress(json.dumps({"u": f"https://tw.indeed.com/?jk={JK}"}).encode())
    )

    for token in (plain, zlibbed):
        assert normalize_job_url(f"https://cts.indeed.com/v3/{token.decode()}/sig").job_id is None


def test_a_gzip_that_is_not_utf8_json_falls_back():
    for body in (b"\xff\xfe\x00garbage", b"{not json", b"", b"null"):
        assert normalize_job_url(cts(body)).job_id is None


def test_a_zip_bomb_under_the_token_length_limit_is_refused_by_the_size_limit():
    bomb = b'{"u":"https://tw.indeed.com/rc/clk?jk=' + JK.encode() + b'"}' + b" " * (200 * 1024)
    token = base64.urlsafe_b64encode(gzip.compress(bomb, mtime=0)).decode().rstrip("=")
    assert len(token) < urls.MAX_CTS_TOKEN_LENGTH  # it is the decompressed size that is too big

    assert normalize_job_url(f"https://cts.indeed.com/v3/{token}/sig").job_id is None


def test_a_token_just_under_the_decoded_size_limit_still_works():
    padding = " " * (urls.MAX_CTS_DECODED_BYTES - 200)
    raw = json.dumps({"u": f"https://tw.indeed.com/rc/clk?jk={JK}"}).encode() + padding.encode()
    assert len(raw) < urls.MAX_CTS_DECODED_BYTES

    assert normalize_job_url(cts(raw)).job_id == JK


def test_an_overlong_token_is_refused_before_decoding(monkeypatch):
    calls = []
    real = base64.urlsafe_b64decode
    monkeypatch.setattr(base64, "urlsafe_b64decode", lambda *a: calls.append(a) or real(*a))
    token = "A" * (urls.MAX_CTS_TOKEN_LENGTH + 1)

    result = normalize_job_url(f"https://cts.indeed.com/v3/{token}/sig")

    assert result.job_id is None and calls == []


def test_deeply_nested_tokens_stop_at_the_depth_limit():
    link = f"https://tw.indeed.com/rc/clk?jk={JK}"
    for _ in range(urls.MAX_DEPTH + 1):
        link = cts({"u": link})

    assert normalize_job_url(link).job_id is None


def test_only_the_cts_host_is_decoded():
    token = cts({"u": f"https://tw.indeed.com/rc/clk?jk={JK}"}).split("/v3/")[1]

    for host in (
        "tw.indeed.com",
        "evil.example",
        "cts.indeed.com.evil.example",
        "click.indeed.com",
    ):
        assert normalize_job_url(f"https://{host}/v3/{token}").job_id is None


def test_the_decoded_link_never_leaks_into_the_normalised_one():
    link = cts({"u": f"https://tw.indeed.com/rc/clk?jk={JK}&tk=SECRETTRACKER&from=SECRETFROM"})

    result = normalize_job_url(link)

    assert "SECRET" not in result.url and result.url == f"https://tw.indeed.com/viewjob?jk={JK}"


def test_a_failed_decode_error_paths_do_not_echo_the_token():
    # an unusable link raises without the link; a bad token is not an error at all
    with pytest.raises(InvalidJobUrlError) as caught:
        normalize_job_url("https://cts.indeed.com/v3/H4sIAAAA /sig")
    assert "H4sI" not in str(caught.value)
