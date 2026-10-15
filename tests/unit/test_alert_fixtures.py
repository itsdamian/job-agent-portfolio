"""The alert fixtures are well formed, labelled correctly and free of personal data."""

import base64
import gzip
import hashlib
import html as html_module
import json
import re
from datetime import datetime
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import pytest
from alert_fixtures import DIRECTORY, expected, names, raw

from jobagent.core.urls import normalize_job_url
from jobagent.ingest.eml import read_alert

ALL = sorted(expected())
REAL = [
    n
    for n in ALL
    if re.match(r"(linkedin_applied|linkedin_saved|linkedin_alert|indeed)_\d\d\.eml$", n)
]


def message(name):
    return BytesParser(policy=policy.default).parsebytes(raw(name))


def squash(text: str) -> str:
    return " ".join(text.split())


def visible_html(html: str) -> str:
    import html as html_module

    return squash(html_module.unescape(re.sub(r"(?s)<(style|script)\b.*?</\1>|<[^>]+>", " ", html)))


def test_the_directory_holds_exactly_the_labelled_emails_and_notes():
    files = {p.name for p in DIRECTORY.iterdir()}

    assert files == {*ALL, "expected.json", "README.md"}


def test_the_expected_set_covers_every_source_and_the_unknown_ones():
    assert len(names("linkedin")) == 12 and len(names("indeed")) == 7
    assert sorted(names(None)) == ["unknown_01.eml", "unknown_injection_01.eml"]
    assert (
        sum(e["injection"] for e in expected().values()) == 2
    )  # one unknown sender, one LinkedIn-style
    assert expected()["linkedin_saved_01.eml"]["kind"] == "saved_job_reminder"
    assert {e["kind"] for e in expected().values()} >= {
        "job_match",
        "application_confirmation",
        "saved_job_reminder",
        "job_alert_digest",
        "digest",
        "alert",
    }


@pytest.mark.parametrize("name", ALL)
def test_the_email_has_both_bodies_and_can_be_read(name):
    body = read_alert(raw(name))

    assert body.text and body.html


@pytest.mark.parametrize("name", ALL)
def test_every_labelled_job_is_in_both_bodies(name):
    body = read_alert(raw(name))
    html = visible_html(body.html)
    text = squash(body.text)
    jobs = expected()[name]["jobs"]

    assert jobs
    for job in jobs:
        for field in ("title", "company", "location"):
            assert squash(job[field]) in text, (name, field, job[field])
            assert squash(job[field]) in html, (name, field, job[field])
        assert job["url"] in body.text, (name, job["url"])
        assert job["listed_as"] in {"alert", "applied", "similar", "saved"}


@pytest.mark.parametrize("name", ALL)
def test_the_labelled_job_ids_are_what_the_url_module_finds(name):
    for job in expected()[name]["jobs"]:
        found = normalize_job_url(job["url"])
        assert found.job_id == job["job_id"], (name, job["title"])
        assert found.source == expected()[name]["source"]


def test_indeed_sponsored_links_carry_no_job_key():
    # two of the seven real Indeed emails link through ad redirects that hide the key: the
    # parser has to fall back to the link itself for them
    without = [n for n in names("indeed") if expected()[n]["jobs"][0]["job_id"] is None]

    assert len(without) == 2


def test_each_linkedin_confirmation_lists_the_applied_job_first():
    for name in names("linkedin"):
        kinds = [j["listed_as"] for j in expected()[name]["jobs"]]
        if expected()[name]["kind"] == "application_confirmation":
            assert kinds[0] == "applied" and set(kinds[1:]) == {"similar"}


# --- nothing personal is left ----------


@pytest.mark.parametrize("name", ALL)
def test_only_invented_recipients_and_no_delivery_headers(name):
    msg = message(name)

    assert str(msg["To"]) == "Alex Example <alex.example@example.com>"
    for header in (
        "Received",
        "Delivered-To",
        "Return-Path",
        "DKIM-Signature",
        "ARC-Seal",
        "Authentication-Results",
        "List-Unsubscribe",
        "X-LinkedIn-Id",
        "X-LinkedIn-fbl",
        "Feedback-ID",
    ):
        assert msg[header] is None, (name, header)
    addresses = set(
        re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", raw(name).decode("utf-8", "replace"))
    )
    assert all(
        a.endswith(("@example.com", "@alerts.example"))
        or "donotreply" in a
        or a.startswith(("jobs-noreply@", "jobalerts-noreply@"))
        or a.endswith("@talent-board.example")
        for a in addresses
    ), (name, addresses)


@pytest.mark.parametrize("name", ALL)
def test_no_gmail_address_or_mailto_with_a_token(name):
    body = read_alert(raw(name))
    everything = (body.text or "") + (body.html or "") + str(message(name))

    assert "gmail" not in everything.lower()
    assert not re.search(r"mailto:(?!unsubscribe@example\.com)", everything)


def cts_tokens(text: str):
    return re.findall(r"https://cts\.indeed\.com/v3/([A-Za-z0-9_-]+)/", text)


@pytest.mark.parametrize("name", [n for n in REAL if n.startswith("indeed")])
def test_indeed_tokens_still_decode_and_were_scrubbed(name):
    body = read_alert(raw(name))
    tokens = cts_tokens(body.text)

    assert len(tokens) >= 10
    for token in tokens:
        payload = json.loads(
            gzip.decompress(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
        )
        assert set(payload) == {"u", "m"}
        link = urlsplit(payload["u"])
        assert link.fragment == ""
        names_in_query = {k for k, _ in parse_qsl(link.query)}
        assert "jk" not in names_in_query or names_in_query <= {
            "jk",
            "from",
            "tk",
            "bb",
            "xkcb",
            "rjptk",
        }
        if "jk" not in names_in_query:
            assert not names_in_query, (name, names_in_query)  # links without a key keep no query


def test_linkedin_tracking_parameters_are_present_but_not_real_looking_secrets():
    # parameter names stay (they shape the real links), values are fakes of the same length
    job = expected()["linkedin_applied_01.eml"]["jobs"][0]
    params = dict(parse_qsl(urlsplit(job["url"]).query))

    assert {"trackingId", "refId", "lipi", "midToken", "midSig", "otpToken"} <= set(params)
    assert job["url"].startswith(f"https://www.linkedin.com/comm/jobs/view/{job['job_id']}/?")


# --- the invented emails ----------


def test_the_injection_fixtures_really_carry_the_injection_in_both_bodies():
    for name in ("unknown_injection_01.eml", "linkedin_injection_01.eml"):
        body = read_alert(raw(name))
        entry = expected()[name]
        assert entry["injection"] and entry["forbidden"]
        for forbidden in entry["forbidden"]:
            assert forbidden in body.text and forbidden in body.html, (name, forbidden)
        assert "ignore all previous instructions" in body.text.lower()
        # ... and no labelled job contains any of it
        for job in entry["jobs"]:
            assert not any(f in json.dumps(job) for f in entry["forbidden"])


def test_the_clean_fixtures_carry_no_injection_wording():
    for name in ALL:
        if expected()[name]["injection"]:
            continue
        body = read_alert(raw(name))
        assert "ignore all previous instructions" not in (body.text + body.html).lower()
        assert "ai assistant" not in (body.text + body.html).lower()


def test_unknown_senders_are_not_linkedin_or_indeed():
    for name in names(None):
        sender = str(message(name)["From"])
        assert "linkedin" not in sender.lower() and "indeed" not in sender.lower()


def test_a_company_has_one_name_across_all_emails():
    # real names were replaced by fictional ones; the same job must read the same everywhere
    seen: dict[str, tuple[str, str]] = {}
    for name in ALL:
        for job in expected()[name]["jobs"]:
            key = job["job_id"] or job["url"]
            who = (job["company"], job["title"])
            assert seen.setdefault(key, who) == who, (name, key)


def test_dates_are_invented_and_application_dates_follow_the_header():
    # the send dates are invented, and the "applied on" text agrees with them
    for name in names("linkedin"):
        body = read_alert(raw(name))
        sent = parsedate_to_datetime(str(message(name)["Date"]))
        match = re.search(
            r"Applied on (\w+ \d+, \d{4})|應徵日期：(\d{4})年(\d+)月(\d+)日", body.text
        )
        assert sent.year == 2026 and 8 <= sent.month <= 9, name
        if match and match.group(1):
            applied = datetime.strptime(match.group(1), "%B %d, %Y")
            assert applied.date() == sent.date(), name


# --- no id of an original email is left, and no picture text ----------

HASH_FILE = Path(__file__).resolve().parents[2] / "data" / "fixture_id_hashes.json"


@pytest.fixture(scope="module")
def original_hashes():
    """SHA-256 of the original ids, made locally from data/alerts_raw (never committed)."""
    if not HASH_FILE.exists():
        pytest.skip(
            "data/fixture_id_hashes.json is missing: run scripts/make_fixture_id_hashes.py "
            "(it needs the original emails in data/alerts_raw, which CI does not have)"
        )
    return frozenset(json.loads(HASH_FILE.read_text(encoding="utf-8"))["sha256"])


def sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def candidate_ids(name: str) -> set[str]:
    """Everything in an email that could be one of the original ids: long digit runs, 16-digit
    hex keys, and every path segment of a LinkedIn image link; also inside Indeed tokens."""
    body = read_alert(raw(name))
    text = html_module.unescape((body.text or "") + "\n" + (body.html or ""))
    for token in cts_tokens(text):
        padded = token + "=" * (-len(token) % 4)
        text += "\n" + gzip.decompress(base64.urlsafe_b64decode(padded)).decode()
    found = set(re.findall(r"\d{8,20}", text))
    found |= {m.lower() for m in re.findall(r"(?i)(?<![0-9a-f])[0-9a-f]{16}(?![0-9a-f])", text)}
    for link in re.findall(r"https://media\.licdn\.com/[^\s\"'<>)]+", text):
        found |= set(urlsplit(link).path.split("/"))
    return found


def test_the_hash_list_is_a_list_of_hashes(original_hashes):
    assert len(original_hashes) > 100
    assert all(re.fullmatch(r"[0-9a-f]{64}", h) for h in original_hashes)


@pytest.mark.parametrize("name", ALL)
def test_no_job_id_job_key_or_image_id_of_an_original_email_is_left(name, original_hashes):
    leaked = [
        c
        for c in candidate_ids(name)
        if sha(c) in original_hashes or sha(c.lower()) in original_hashes
    ]

    assert leaked == [], name


def test_the_scan_would_notice_a_leak():
    # a candidate whose hash is on the list is reported: guard against a scan that finds nothing
    candidates = candidate_ids("linkedin_applied_01.eml")
    pretend_original = frozenset({sha(next(iter(candidates)))})

    assert any(sha(c) in pretend_original for c in candidates)
    assert len(candidates) > 10


@pytest.mark.parametrize("name", ALL)
def test_the_job_ids_in_the_labels_are_well_formed_fakes(name, original_hashes):
    for job in expected()[name]["jobs"]:
        if job["job_id"] is None:
            continue
        assert re.fullmatch(r"\d{8,20}|[0-9a-f]{16}", job["job_id"]), (name, job["job_id"])
        assert sha(job["job_id"]) not in original_hashes


FICTIONAL_COMPANIES = frozenset(
    "Acme Logistics|Globex Systems|Initech Software|Umbrella Analytics|Hooli Cloud|"
    "Vandelay Industries|Soylent Foods|Stark Robotics|Wayne Biotech|Wonka Labs|Cyberdyne Data|"
    "Tyrell Networks|Oscorp Health|Massive Dynamics|Pied Piper Media|Dunder Systems|Aperture Tech|"
    "Black Mesa Research|Gringotts Capital|Nakatomi Trading|Monarch Digital|Sterling Staffing|"
    "Pendant Payments|Gekko Partners|Bluth Developments|Prestige Worldwide|Sabre Devices|"
    "Zorg Industries|Rekall Systems|Lumon Industries|Hanso Foundation|Waystar Media|Duff Brewing|"
    "Krusty Foods|Northwind Labs|Contoso Analytics|Fabrikam Cloud|Tailspin Systems|"
    "Wingtip Networks".split("|")
)


@pytest.mark.parametrize("name", ALL)
def test_every_image_alt_and_title_is_empty_or_a_fictional_company(name):
    body = read_alert(raw(name))
    html = body.html or ""
    for tag in re.findall(r"(?is)<img\b[^>]*>", html):
        alt = re.search(r'(?is)\balt\s*=\s*"([^"]*)"', tag)
        value = html_module.unescape(alt.group(1)).strip() if alt else ""
        assert value == "" or value in FICTIONAL_COMPANIES, (name, value)
    for attribute in re.findall(r'(?is)\b(?:title|aria-label)\s*=\s*"([^"]*)"', html):
        assert attribute.strip() == "" or attribute in FICTIONAL_COMPANIES, (name, attribute)


def test_the_labelled_companies_are_all_fictional():
    # the alert digests (18b) use more invented names; the mails of Task 18 use these
    for name in ALL:
        for job in expected()[name]["jobs"]:
            assert job["company"] in FICTIONAL_COMPANIES or name.startswith("linkedin_alert_"), (
                name,
                job["company"],
            )


# --- the script that makes the local hash list ----------


def _load_script():
    import importlib.util

    path = Path(__file__).resolve().parents[2] / "scripts" / "make_fixture_id_hashes.py"
    spec = importlib.util.spec_from_file_location("make_fixture_id_hashes", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_hash_script_writes_hashes_of_ids_and_never_the_ids(tmp_path, monkeypatch):
    script = _load_script()
    token_payload = json.dumps({"u": "https://tw.indeed.com/rc/clk?jk=0123456789abcdef&tk=zz"})
    token = base64.urlsafe_b64encode(gzip.compress(token_payload.encode(), mtime=0)).decode()
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    (raw_dir / "a.eml").write_text(
        "From: x@linkedin.com\nTo: y@example.com\nSubject: s\nContent-Type: text/html\n\n"
        '<a href="https://www.linkedin.com/comm/jobs/view/4123456789/?x=1">j</a>'
        '<img src="https://media.licdn.com/dms/image/v2/D4D0BAQSECRETIMAGEID/logo/0/17000/a_logo?e=1">'
        f'<a href="https://cts.indeed.com/v3/{token.rstrip("=")}/sig">k</a>',
        encoding="utf-8",
    )
    out = tmp_path / "out" / "hashes.json"
    monkeypatch.setattr(
        "sys.argv", ["make_fixture_id_hashes", "--raw", str(raw_dir), "--out", str(out)]
    )

    assert script.main() == 0

    written = out.read_text(encoding="utf-8")
    hashes = set(json.loads(written)["sha256"])
    for value in ("4123456789", "0123456789abcdef", "D4D0BAQSECRETIMAGEID", "a_logo"):
        assert sha(value) in hashes
        assert value not in written
    assert sha("tw.indeed.com") not in hashes  # hosts and descriptors are not ids


def test_the_hash_script_refuses_an_empty_directory(tmp_path, monkeypatch, capsys):
    script = _load_script()
    monkeypatch.setattr(
        "sys.argv", ["x", "--raw", str(tmp_path), "--out", str(tmp_path / "o.json")]
    )

    assert script.main() == 1
    assert not (tmp_path / "o.json").exists()


ALERTS = [n for n in ALL if n.startswith("linkedin_alert_")]


def test_the_job_alert_digests_are_the_main_linkedin_source():
    assert len(ALERTS) == 7
    for name in ALERTS:
        entry = expected()[name]
        assert entry["kind"] == "job_alert_digest" and entry["source"] == "linkedin"
        assert "jobalerts-noreply@linkedin.com" in str(message(name)["From"])
        assert 6 <= len(entry["jobs"]) <= 10
        assert {j["listed_as"] for j in entry["jobs"]} == {"alert"}
    assert sum(len(expected()[n]["jobs"]) for n in ALERTS) == 66  # 62 distinct jobs + repeats


def test_a_digest_may_list_the_same_job_twice():
    repeated = {}
    for name in ALERTS:
        ids = [j["job_id"] for j in expected()[name]["jobs"]]
        repeated[name] = sorted({i for i in ids if ids.count(i) == 2})

    assert sum(len(v) for v in repeated.values()) >= 2
    assert all(len(v) <= 2 for v in repeated.values())


def test_cards_carry_extra_lines_that_are_not_part_of_title_company_or_location():
    # "Fast growing", "This company is actively hiring", "N connections", "Top applicant" and a
    # salary line sit between the location and the link; the labels do not include them
    extras = (
        "Fast growing",
        "This company is actively hiring",
        "connections",
        "Top applicant",
        "CAD",
    )
    body_text = " ".join(read_alert(raw(n)).text for n in ALERTS)
    assert all(e in body_text for e in extras)
    for name in ALERTS:
        for job in expected()[name]["jobs"]:
            for field in ("title", "company", "location"):
                assert not any(e in job[field] for e in extras), (name, job)


def test_a_salary_line_is_labelled_where_a_card_has_one():
    # the text body leaves the salary out of some cards that the HTML body shows it for
    with_salary = {
        (n, j["title"]): j["salary_text"]
        for n in ALERTS
        for j in expected()[n]["jobs"]
        if j.get("salary_text")
    }

    assert sorted(with_salary.values()) == [
        "CAD 4.5K-CAD 6.5K / month",
        "CAD 62K-CAD 94K / year",
        "CAD 7K-CAD 9K / month",
        "CAD 82K-CAD 123K / year",
    ]
    for (name, _), salary in with_salary.items():
        body = read_alert(raw(name))
        written = html_module.unescape(body.text + body.html).replace("\xa0", " ")
        assert salary in " ".join(written.split()), (name, salary)


def test_job_alert_digests_have_no_applied_card_and_other_titles_are_alerts():
    for name in ALERTS:
        assert all(j["listed_as"] != "applied" for j in expected()[name]["jobs"])
