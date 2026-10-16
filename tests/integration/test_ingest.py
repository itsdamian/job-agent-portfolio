# ruff: noqa: E501  (fixture tables and long assertions read best on one line)
"""The daily import against a real database, a scripted mailbox and fake parsers."""

import threading
from collections.abc import Collection, Sequence
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

from jobagent.ingest.gmail import AlertEmail, FetchResult, GmailAuthError, SkippedEmail
from jobagent.ingest.parsers.base import AlertJob, ParseResult, ParserRegistry
from jobagent.services import database
from jobagent.services import ingest as ingest_service
from jobagent.settings import Settings
from jobagent.storage.db import make_engine
from jobagent.storage.files import LocalFileStore
from tests.integration.conftest import create_database

pytestmark = pytest.mark.integration

TAIPEI = ZoneInfo("Asia/Taipei")
MORNING = datetime(2026, 10, 14, 6, 30, tzinfo=TAIPEI).astimezone(UTC)


def eml(body: str, sender: str = "alerts@linkedin.com") -> bytes:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = "reader@example.test"
    msg["Subject"] = "Jobs for you"
    msg.set_content(body)
    return msg.as_bytes()


class LinePrefixParser:
    """Fake parser: one job per body line `title ; company ; url`; `BAD` lines are dropped
    entries; `BOOM` makes the parser raise."""

    def __init__(self, source: str, domain: str) -> None:
        self.name, self.version, self.source = f"fake_{source}", "1.0", source
        self._domain = domain

    def matches(self, sender_domain: str) -> bool:
        return sender_domain == self._domain or sender_domain.endswith("." + self._domain)

    def parse(self, html, text_):
        jobs, dropped = [], 0
        for line in (text_ or "").splitlines():
            line = line.strip()
            if not line:
                continue
            if line == "BOOM":
                raise RuntimeError("SECRET parser failure")
            parts = [p.strip() for p in line.split(";")]
            if line == "BAD" or len(parts) != 3:
                dropped += 1
                continue
            jobs.append(AlertJob(title=parts[0], company=parts[1], url=parts[2]))
        return ParseResult(jobs, dropped)


REGISTRY = ParserRegistry(
    [LinePrefixParser("linkedin", "linkedin.com"), LinePrefixParser("indeed", "indeed.com")]
)


def li(job_id: str) -> str:
    return f"https://www.linkedin.com/comm/jobs/view/{job_id}/?trackingId=abc&refId=r"


def indeed(key: str) -> str:
    return f"https://tw.indeed.com/rc/clk?jk={key}&tk=1abc"


JK_A, JK_C = "0123456789abcdef", "fedcba9876543210"


def email(message_id, body, *, sender_domain="linkedin.com", received=MORNING) -> AlertEmail:
    return AlertEmail(message_id, sender_domain, received, eml(body, f"alerts@{sender_domain}"))


class Mailbox:
    """Scripted MailSource: records what was listed and fetched."""

    def __init__(self, emails=(), skipped=()) -> None:
        self.emails = {e.message_id: e for e in emails}
        self.skipped = {s.message_id: s for s in skipped}
        self.listed = 0
        self.fetched: list[str] = []

    def list_message_ids(self) -> list[str]:
        self.listed += 1
        return [*self.emails, *self.skipped]

    def fetch_ids(self, ids: Sequence[str], *, skip: Collection[str] = ()) -> FetchResult:
        result = FetchResult()
        for message_id in ids:
            if message_id in skip:
                continue
            self.fetched.append(message_id)
            if message_id in self.skipped:
                result.skipped.append(self.skipped[message_id])
            else:
                result.emails.append(self.emails[message_id])
        return result


FOUR = [
    email(
        "aaaa0001",
        f"Backend Engineer ; Acme Inc. ; {li('3912345678')}\n"
        f"Data Engineer ; Beta Co., Ltd. ; {li('3912345679')}",
    ),
    email(
        "aaaa0002",
        f"backend  engineer ; ACME ; {indeed(JK_A)}\nSRE ; Gamma ; {indeed(JK_C)}",
        sender_domain="mail.indeed.com",
    ),
    email("aaaa0003", f"Backend Engineer ; Acme Inc. ; {li('3912345678')}\nBAD\nx ; y ; not a url"),
    email("aaaa0004", "Nothing we can read here"),
]


@pytest.fixture(scope="module")
def db_url(postgres_admin_url: str) -> str:
    url = create_database(postgres_admin_url)
    database.upgrade(url=url)
    return url


@pytest.fixture
def engine(db_url):
    engine = make_engine(db_url)
    yield engine
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE ingest_run CASCADE"))
        conn.execute(text("TRUNCATE job_posting, alert_email CASCADE"))
    engine.dispose()


@pytest.fixture
def store(tmp_path):
    return LocalFileStore(tmp_path / "data")


def run(db_url, engine, store, mailbox, *, registry=REGISTRY, now=MORNING, **kwargs):
    return ingest_service.run_ingest(
        Settings(database_url=db_url),
        mailbox,
        registry,
        store,
        now=lambda: now,
        engine=engine,
        **kwargs,
    )


def rows(engine, sql, **params):
    with engine.connect() as conn:
        return conn.execute(text(sql), params).mappings().all()


def test_four_emails_one_unreadable_gives_the_right_statistics(db_url, engine, store):
    result = run(db_url, engine, store, Mailbox(FOUR))

    assert result.status == "succeeded"
    assert result.emails_processed == 4
    assert (result.new_jobs, result.duplicate_jobs) == (3, 2)
    assert result.source_stats["sources"]["linkedin"] == {
        "emails": 3,
        "parsed": 1,
        "partial": 1,
        "failed": 1,
        "jobs": 3,  # 2 + 1 (the dropped entries are not jobs)
        "new_jobs": 2,
        "duplicate_jobs": 1,  # the re-listed Acme job
        "dropped_jobs": 3,  # "BAD" and the unreadable line (parser), an unusable link (ours)
    }
    assert result.source_stats["sources"]["indeed"] == {
        "emails": 1,
        "parsed": 1,
        "jobs": 2,
        "new_jobs": 1,
        "duplicate_jobs": 1,  # Acme again, from Indeed
        "dropped_jobs": 0,
    }
    # 1 of the 4 emails failed: 25% is above the 20% line
    assert result.parser_alert == {"failed": 1, "total": 4, "rate": 0.25}

    statuses = {
        r["gmail_message_id"]: r["parse_status"] for r in rows(engine, "SELECT * FROM alert_email")
    }
    assert statuses == {
        "aaaa0001": "parsed",
        "aaaa0002": "parsed",
        "aaaa0003": "partial",
        "aaaa0004": "failed",
    }


def test_postings_are_deduplicated_by_id_url_and_across_sources(db_url, engine, store):
    run(db_url, engine, store, Mailbox(FOUR))

    postings = rows(engine, "SELECT * FROM job_posting ORDER BY id")
    assert len(postings) == 3
    acme, beta, gamma = postings
    # Acme was listed by LinkedIn, repeated by Indeed (same company + title once normalised)
    # and again by a later LinkedIn email (same id)
    assert (acme["source"], acme["source_job_id"], acme["seen_count"]) == (
        "linkedin",
        "3912345678",
        3,
    )
    assert acme["url"] == "https://www.linkedin.com/jobs/view/3912345678"
    assert (beta["company"], beta["seen_count"]) == ("Beta Co., Ltd.", 1)
    assert (gamma["source"], gamma["source_job_id"]) == ("indeed", JK_C)
    assert gamma["url"] == f"https://tw.indeed.com/viewjob?jk={JK_C}"
    assert all(p["jd_status"] == "snippet_only" and p["triage_status"] == "new" for p in postings)
    assert len({p["dedupe_key"] for p in postings}) == 3


def test_raw_emails_are_kept_in_the_file_store_and_linked(db_url, engine, store):
    run(db_url, engine, store, Mailbox(FOUR))

    for original in FOUR:
        assert store.get(f"alerts/{original.message_id}.eml") == original.raw
    row = rows(engine, "SELECT * FROM alert_email WHERE gmail_message_id = 'aaaa0001'")[0]
    assert row["raw_file_key"] == "alerts/aaaa0001.eml"
    assert row["received_at"] == MORNING
    assert row["source"] == "linkedin" and row["parser_version"] == "fake_linkedin@1.0"
    assert row["job_count"] == 2
    unreadable = rows(engine, "SELECT * FROM alert_email WHERE gmail_message_id = 'aaaa0004'")[0]
    assert unreadable["job_count"] == 0


def test_running_the_same_batch_twice_creates_nothing_new(db_url, engine, store):
    box = Mailbox(FOUR)
    run(db_url, engine, store, box)
    before = rows(engine, "SELECT id, seen_count FROM job_posting ORDER BY id")

    second = run(db_url, engine, store, box, now=MORNING + timedelta(hours=1))

    assert second.emails_processed == 0 and (second.new_jobs, second.duplicate_jobs) == (0, 0)
    assert rows(engine, "SELECT id, seen_count FROM job_posting ORDER BY id") == before
    assert len(rows(engine, "SELECT 1 FROM alert_email")) == 4
    assert box.fetched.count("aaaa0001") == 1  # a processed email is not downloaded again
    assert len(rows(engine, "SELECT 1 FROM ingest_run")) == 2


def test_a_new_email_joins_the_old_ones(db_url, engine, store):
    box = Mailbox(FOUR[:1])
    run(db_url, engine, store, box)
    box.emails["aaaa0009"] = email("aaaa0009", f"Backend Engineer ; Acme ; {li('3912345678')}")

    second = run(db_url, engine, store, box, now=MORNING + timedelta(days=1))

    assert (second.emails_processed, second.new_jobs, second.duplicate_jobs) == (1, 0, 1)
    assert (
        rows(engine, "SELECT seen_count FROM job_posting WHERE source_job_id = '3912345678'")[0][
            "seen_count"
        ]
        == 2
    )


def test_the_run_is_recorded(db_url, engine, store):
    result = run(db_url, engine, store, Mailbox(FOUR), trigger="scheduled")

    (run_row,) = rows(engine, "SELECT * FROM ingest_run")
    assert run_row["id"] == result.run_id and run_row["trigger"] == "scheduled"
    assert run_row["status"] == "succeeded" and run_row["error"] is None
    assert run_row["started_at"] == MORNING and run_row["finished_at"] == MORNING
    assert (run_row["emails_processed"], run_row["new_jobs"], run_row["duplicate_jobs"]) == (
        4,
        3,
        2,
    )
    assert run_row["source_stats"]["parser_alert"]["failed"] == 1
    assert {r["ingest_run_id"] for r in rows(engine, "SELECT ingest_run_id FROM alert_email")} == {
        result.run_id
    }


def test_a_bad_trigger_is_refused_before_anything_happens(db_url, engine, store):
    with pytest.raises(ValueError, match="trigger"):
        run(db_url, engine, store, Mailbox(FOUR), trigger="cron")
    assert rows(engine, "SELECT 1 FROM ingest_run") == []


# --- a second import while one is running ---------------------------------------------------------


class BlockingMailbox(Mailbox):
    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.inside = threading.Event()
        self.release = threading.Event()

    def list_message_ids(self):
        self.inside.set()
        assert self.release.wait(10)
        return super().list_message_ids()


def test_a_second_import_while_one_runs_is_refused_and_the_first_completes(db_url, engine, store):
    first_box = BlockingMailbox(FOUR)
    outcome: dict = {}

    def first():
        outcome["result"] = run(db_url, engine, store, first_box)

    thread = threading.Thread(target=first)
    thread.start()
    assert first_box.inside.wait(10)

    second_box = Mailbox(FOUR)
    with pytest.raises(ingest_service.IngestAlreadyRunningError, match="already running"):
        run(db_url, engine, store, second_box)
    assert second_box.listed == 0  # it never touched the mailbox
    assert len(rows(engine, "SELECT 1 FROM ingest_run")) == 1  # and wrote no run of its own

    first_box.release.set()
    thread.join(10)
    assert outcome["result"].emails_processed == 4
    assert len(rows(engine, "SELECT 1 FROM job_posting")) == 3


def test_the_lock_is_released_after_a_run_and_after_a_failure(db_url, engine, store):
    class Broken(Mailbox):
        def list_message_ids(self):
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        run(db_url, engine, store, Broken())

    assert run(db_url, engine, store, Mailbox(FOUR)).status == "succeeded"
    assert run(db_url, engine, store, Mailbox(FOUR)).status == "succeeded"


def test_a_run_left_running_by_a_crash_is_marked_failed(db_url, engine, store):
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO ingest_run (trigger, started_at, status) "
                "VALUES ('scheduled', :t, 'running')"
            ),
            {"t": MORNING - timedelta(hours=5)},
        )

    run(db_url, engine, store, Mailbox(FOUR[:1]))

    stale = rows(engine, "SELECT * FROM ingest_run ORDER BY id")[0]
    assert stale["status"] == "failed" and stale["error"] == "interrupted before it finished"
    assert stale["finished_at"] == MORNING


# --- failures are recorded, never silent ----------------------------------------------------------


def test_an_authorisation_failure_is_recorded_and_raised(db_url, engine, store):
    class NeedsAuth(Mailbox):
        def list_message_ids(self):
            raise GmailAuthError("the Gmail token was refused; run `jobagent gmail auth`")

    with pytest.raises(GmailAuthError):
        run(db_url, engine, store, NeedsAuth())

    (row,) = rows(engine, "SELECT * FROM ingest_run")
    assert row["status"] == "failed"
    assert row["error"] == "the Gmail token was refused; run `jobagent gmail auth`"
    assert row["finished_at"] is not None


def test_an_unexpected_error_records_only_its_type(db_url, engine, store):
    class Leaky(Mailbox):
        def list_message_ids(self):
            raise ValueError("SECRET token in the message")

    with pytest.raises(ValueError):
        run(db_url, engine, store, Leaky())

    (row,) = rows(engine, "SELECT * FROM ingest_run")
    assert row["error"] == "ValueError" and "SECRET" not in row["error"]


def test_emails_done_before_a_failure_are_kept_and_not_repeated(db_url, engine, store):
    class DiesAfterFirst(Mailbox):
        def fetch_ids(self, ids, *, skip=()):
            if self.fetched:
                raise RuntimeError("network died")
            return super().fetch_ids(ids[:1], skip=skip)

    box = DiesAfterFirst(FOUR)
    with pytest.raises(RuntimeError):
        run(db_url, engine, store, box, batch_size=1)

    assert len(rows(engine, "SELECT 1 FROM alert_email")) == 1
    (row,) = rows(engine, "SELECT * FROM ingest_run")
    assert row["status"] == "failed" and row["emails_processed"] == 1

    healthy = Mailbox(FOUR)
    second = run(db_url, engine, store, healthy, now=MORNING + timedelta(hours=1))
    assert second.emails_processed == 3 and "aaaa0001" not in healthy.fetched


def test_a_parser_that_raises_fails_that_email_only(db_url, engine, store):
    mails = [
        email("bbbb0001", "BOOM"),
        email("bbbb0002", f"Backend Engineer ; Acme ; {li('3912345678')}"),
    ]

    result = run(db_url, engine, store, Mailbox(mails))

    assert result.emails_processed == 2 and result.new_jobs == 1
    statuses = {
        r["gmail_message_id"]: r["parse_status"] for r in rows(engine, "SELECT * FROM alert_email")
    }
    assert statuses == {"bbbb0001": "failed", "bbbb0002": "parsed"}


def test_a_sender_without_a_parser_is_recorded_as_failed(db_url, engine, store):
    other = email(
        "cccc0001", "Job ; Firm ; https://jobs.example.com/1", sender_domain="jobs.example.com"
    )

    result = run(db_url, engine, store, Mailbox([other]))

    row = rows(engine, "SELECT * FROM alert_email")[0]
    assert (row["parse_status"], row["source"], row["parser_version"]) == (
        "failed",
        "jobs.example.com",
        "none",
    )
    assert result.new_jobs == 0 and store.exists("alerts/cccc0001.eml")


def test_a_fallback_parser_handles_unknown_senders(db_url, engine, store):
    registry = ParserRegistry(
        [LinePrefixParser("linkedin", "linkedin.com")], fallback=LinePrefixParser("fallback", "x")
    )
    other = email(
        "cccc0002", "Job ; Firm ; https://jobs.example.com/1", sender_domain="jobs.example.com"
    )

    result = run(db_url, engine, store, Mailbox([other]), registry=registry)

    row = rows(engine, "SELECT * FROM alert_email")[0]
    assert row["parse_status"] == "parsed" and row["source"] == "fallback"
    assert result.new_jobs == 1
    posting = rows(engine, "SELECT * FROM job_posting")[0]
    assert posting["source"] == "fallback" and posting["source_job_id"] is None


def test_a_store_that_cannot_write_stops_the_run(db_url, engine, store):
    class FullDisk(LocalFileStore):
        def put(self, key, data):
            from jobagent.storage.files import FileStoreError

            raise FileStoreError("cannot write alerts/aaaa0001.eml")

    with pytest.raises(Exception, match="cannot write"):
        run(db_url, engine, FullDisk(store._root), Mailbox(FOUR))

    (row,) = rows(engine, "SELECT * FROM ingest_run")
    assert row["status"] == "failed" and "cannot write" in row["error"]
    assert rows(engine, "SELECT 1 FROM alert_email") == []


# --- what the mailbox leaves out ------------------------------------------------------------------


def test_emails_the_mailbox_skipped_are_counted_by_reason_and_domain_only(db_url, engine, store):
    skipped = [
        SkippedEmail("dddd0001", "sender_not_allowed", "notlinkedin.com"),
        SkippedEmail("dddd0002", "dkim_not_passed", "linkedin.com"),
        SkippedEmail("dddd0003", "dkim_not_passed", "linkedin.com"),
        SkippedEmail("dddd0004", "malformed", None),
    ]

    result = run(db_url, engine, store, Mailbox(FOUR[:1], skipped))

    assert result.skipped == {
        "dkim_not_passed": {"linkedin.com": 2},
        "malformed": {"unknown": 1},
        "sender_not_allowed": {"notlinkedin.com": 1},
    }
    assert (
        rows(engine, "SELECT source_stats FROM ingest_run")[0]["source_stats"]["skipped"]
        == result.skipped
    )
    assert result.emails_processed == 1
    assert len(rows(engine, "SELECT 1 FROM alert_email")) == 1  # skipped mail leaves no row


# --- the parser failure alert ----------------------------------------------------------------------


def good(n: int, prefix: str):
    return [
        email(
            f"{prefix}{i:04d}", f"Role {prefix}{i} ; Firm {prefix}{i} ; {li(str(4000000000 + i))}"
        )
        for i in range(n)
    ]


def bad(n: int, prefix: str):
    return [email(f"{prefix}{i:04d}", "unreadable") for i in range(n)]


@pytest.mark.parametrize(
    ("good_count", "bad_count", "alert"),
    [
        (4, 1, False),
        (3, 1, True),
        (5, 1, False),
        (4, 2, True),
        (9, 1, False),
        (8, 2, False),
        (0, 1, True),
        (5, 0, False),
    ],
)
def test_the_alert_threshold_is_strictly_above_twenty_percent(
    db_url, engine, store, good_count, bad_count, alert
):
    box = Mailbox([*good(good_count, "g"), *bad(bad_count, "b")])

    result = run(db_url, engine, store, box)

    assert (result.parser_alert is not None) is alert


def test_the_rate_covers_the_whole_local_day_not_just_one_run(db_url, engine, store):
    first = run(db_url, engine, store, Mailbox(bad(1, "x") + good(3, "g")))  # 1 of 4: alert
    assert first.parser_alert is not None

    # later the same day 8 good emails arrive: 1 of 12 failed in total
    later = MORNING + timedelta(hours=6)
    second = run(db_url, engine, store, Mailbox(good(8, "h")), now=later)
    assert second.parser_alert is None

    # and the next day starts afresh
    tomorrow = MORNING + timedelta(days=1)
    third = run(db_url, engine, store, Mailbox(bad(1, "y") + good(1, "i")), now=tomorrow)
    assert third.parser_alert == {"failed": 1, "total": 2, "rate": 0.5}


def test_a_day_is_the_configured_timezone_day(db_url, engine, store):
    # 23:30 Taipei and 00:30 Taipei the next morning are different days even though they are
    # one hour apart
    late = datetime(2026, 10, 14, 23, 30, tzinfo=TAIPEI).astimezone(UTC)
    early_next = datetime(2026, 10, 15, 0, 30, tzinfo=TAIPEI).astimezone(UTC)
    run(db_url, engine, store, Mailbox(bad(5, "x")), now=late)

    result = run(db_url, engine, store, Mailbox(good(5, "g")), now=early_next)

    assert result.parser_alert is None


# --- postings: what counts as the same job ----------------------------------------------------------


def test_two_listings_of_one_title_at_one_company_in_one_source_stay_two_openings(
    db_url, engine, store
):
    mail = email(
        "eeee0001",
        f"Backend Engineer ; Acme ; {li('3912345678')}\nBackend Engineer ; Acme ; {li('3912345999')}",
    )

    result = run(db_url, engine, store, Mailbox([mail]))

    assert (result.new_jobs, result.duplicate_jobs) == (2, 0)


def test_links_without_an_id_are_matched_by_their_normalised_url(db_url, engine, store):
    mails = [
        email(
            "ffff0001",
            "Dev ; Foo ; https://www.linkedin.com/jobs/search/?keywords=python&utm_medium=email\n"
            "Dev2 ; Bar ; https://www.linkedin.com/jobs/search/?keywords=go",
        ),
        email(
            "ffff0002",
            "Dev ; Foo ; https://www.linkedin.com/jobs/search?trk=x&keywords=python",
        ),
    ]

    result = run(db_url, engine, store, Mailbox(mails))

    assert (result.new_jobs, result.duplicate_jobs) == (2, 1)
    assert all(r["source_job_id"] is None for r in rows(engine, "SELECT * FROM job_posting"))


def test_a_job_that_cannot_be_keyed_is_never_merged_across_sources(db_url, engine, store):
    mails = [
        email("gggg0001", f"... ; --- ; {li('3912345678')}"),  # no letters: no company+title key
        email("gggg0002", f"... ; --- ; {indeed(JK_A)}", sender_domain="indeed.com"),
    ]

    result = run(db_url, engine, store, Mailbox(mails))

    assert (result.new_jobs, result.duplicate_jobs) == (2, 0)
    keys = [r["dedupe_key"] for r in rows(engine, "SELECT dedupe_key FROM job_posting")]
    assert all(k.startswith("nokey:") for k in keys) and len(set(keys)) == 2


def test_an_id_from_another_site_is_not_taken_over(db_url, engine, store):
    # an Indeed email whose link points at LinkedIn: the LinkedIn id means nothing to Indeed
    mail = email(
        "hhhh0001", f"Backend Engineer ; Acme ; {li('3912345678')}", sender_domain="indeed.com"
    )

    run(db_url, engine, store, Mailbox([mail]))

    posting = rows(engine, "SELECT * FROM job_posting")[0]
    assert posting["source"] == "indeed" and posting["source_job_id"] is None


def test_fields_are_tidied_and_bounded(db_url, engine, store):
    long_company = "C" * 400
    mail = email(
        "iiii0001",
        f"  Senior \t Backend  Engineer  ; {long_company} ; {li('3912345678')}",
    )
    run(db_url, engine, store, Mailbox([mail]))

    posting = rows(engine, "SELECT * FROM job_posting")[0]
    assert posting["title"] == "Senior Backend Engineer"
    assert len(posting["company"]) == 300
    assert posting["location"] is None and posting["salary_text"] is None


def test_entries_missing_a_company_or_title_are_dropped_and_make_the_email_partial(
    db_url, engine, store
):
    mail = email(
        "jjjj0001",
        f"Backend Engineer ; Acme ; {li('3912345678')}\n ; Nobody ; {li('3912345680')}\n"
        f"Only Title ;  ; {li('3912345681')}",
    )

    result = run(db_url, engine, store, Mailbox([mail]))

    row = rows(engine, "SELECT * FROM alert_email")[0]
    assert (row["parse_status"], row["job_count"]) == ("partial", 1)
    assert result.new_jobs == 1


def test_an_email_of_only_unusable_entries_is_failed(db_url, engine, store):
    result = run(db_url, engine, store, Mailbox([email("kkkk0001", "x ; y ; not a url")]))

    assert rows(engine, "SELECT parse_status FROM alert_email")[0]["parse_status"] == "failed"
    assert result.new_jobs == 0


# --- QA round: a parser that returns the wrong kinds of values fails that email only ------------------


class WrongShapes:
    """Fake parser returning whatever the email body names; stands in for the LLM fallback."""

    name, version, source = "wrong", "1", "linkedin"

    def matches(self, sender_domain: str) -> bool:
        return sender_domain.endswith("linkedin.com")

    def parse(self, html, text_):
        kind = (text_ or "").strip()
        good = AlertJob("Backend Engineer", "Acme", li("3912345678"))
        if kind == "none-url":
            return ParseResult([AlertJob("Backend Engineer", "Acme", None)])
        if kind == "int-company":
            return ParseResult([AlertJob("Backend Engineer", 12345, li("3912345679"))])
        if kind == "object-title":
            return ParseResult([AlertJob(object(), "Acme", li("3912345680"))])
        if kind == "bytes-snippet":
            return ParseResult([AlertJob("T", "C", li("3912345681"), snippet=b"raw")])
        if kind == "int-location":
            return ParseResult([AlertJob("T", "C", li("3912345682"), location=5)])
        if kind == "mixed":
            return ParseResult([AlertJob("Bad", None, None), good, None, "string", 5])
        if kind == "jobs-none":
            return ParseResult(None)
        if kind == "returns-none":
            return None
        if kind == "bad-dropped":
            return ParseResult([good], dropped="many")
        if kind == "not-a-list":
            return ParseResult(42)
        if kind == "raises-type-error":
            raise TypeError("SECRET parser bug")
        return ParseResult([good])


@pytest.mark.parametrize(
    "kind",
    [
        "none-url",
        "int-company",
        "object-title",
        "bytes-snippet",
        "int-location",
        "jobs-none",
        "returns-none",
        "bad-dropped",
        "not-a-list",
        "raises-type-error",
    ],
)
def test_wrong_data_from_a_parser_fails_only_that_email(db_url, engine, store, kind):
    mails = [
        email("wwww0001", kind),
        email("wwww0002", "fine"),
    ]

    result = run(db_url, engine, store, Mailbox(mails), registry=ParserRegistry([WrongShapes()]))

    assert result.status == "succeeded" and result.emails_processed == 2
    statuses = {
        r["gmail_message_id"]: r["parse_status"] for r in rows(engine, "SELECT * FROM alert_email")
    }
    assert statuses == {"wwww0001": "failed", "wwww0002": "parsed"}
    assert result.new_jobs == 1  # the healthy email was written
    assert rows(engine, "SELECT error FROM ingest_run")[0]["error"] is None


def test_bad_entries_among_good_ones_make_the_email_partial(db_url, engine, store):
    result = run(
        db_url, engine, store, Mailbox([email("wwww0003", "mixed")]),
        registry=ParserRegistry([WrongShapes()]),
    )  # fmt: skip

    row = rows(engine, "SELECT * FROM alert_email")[0]
    assert (row["parse_status"], row["job_count"]) == ("partial", 1)
    assert result.new_jobs == 1


# --- the job the user has just applied to is not imported (Task 19) ---------------------------


class LabelledParser:
    """Fake parser: `title ; company ; url ; listed_as` per line, `BAD` is a dropped entry."""

    name, version, source = "fake_labelled", "1.0", "linkedin"

    def matches(self, sender_domain: str) -> bool:
        return sender_domain == "linkedin.com"

    def parse(self, html, text_):
        jobs, dropped = [], 0
        for line in (text_ or "").splitlines():
            if not line.strip():
                continue
            parts = [p.strip() for p in line.split(";")]
            if len(parts) != 4:
                dropped += 1
                continue
            jobs.append(
                AlertJob(title=parts[0], company=parts[1], url=parts[2], listed_as=parts[3])
            )
        return ParseResult(jobs, dropped)


LABELLED = ParserRegistry([LabelledParser()])


def test_an_applied_job_is_dropped_with_a_reason_and_the_rest_is_imported(db_url, engine, store):
    mail = email(
        "llll0001",
        f"Backend Engineer ; Acme ; {li('3912345678')} ; applied\n"
        f"Data Engineer ; Beta ; {li('3912345679')} ; similar\n"
        f"SRE ; Gamma ; {li('3912345680')} ; saved\n"
        f"Platform Engineer ; Delta ; {li('3912345681')} ; alert",
    )

    result = run(db_url, engine, store, Mailbox([mail]), registry=LABELLED)

    assert result.new_jobs == 3
    assert {r["company"] for r in rows(engine, "SELECT company FROM job_posting")} == {
        "Beta",
        "Gamma",
        "Delta",
    }
    row = rows(engine, "SELECT * FROM alert_email")[0]
    assert (row["parse_status"], row["job_count"]) == ("parsed", 3)  # not "partial": by design
    stats = result.source_stats["sources"]["linkedin"]
    assert stats["already_applied"] == 1 and stats["dropped_jobs"] == 1
    assert stats["jobs"] == 3 and stats["new_jobs"] == 3


def test_an_email_that_only_confirms_an_application_is_not_a_failure(db_url, engine, store):
    mail = email("llll0002", f"Backend Engineer ; Acme ; {li('3912345678')} ; applied")

    result = run(db_url, engine, store, Mailbox([mail]), registry=LABELLED)

    row = rows(engine, "SELECT * FROM alert_email")[0]
    assert (row["parse_status"], row["job_count"]) == ("parsed", 0)
    assert result.new_jobs == 0 and result.parser_alert is None
    assert rows(engine, "SELECT count(*) AS n FROM job_posting")[0]["n"] == 0
    assert result.source_stats["sources"]["linkedin"]["already_applied"] == 1


def test_an_unreadable_card_next_to_an_applied_one_still_makes_the_email_partial(
    db_url, engine, store
):
    mail = email(
        "llll0003",
        f"Backend Engineer ; Acme ; {li('3912345678')} ; applied\n"
        f"Data Engineer ; Beta ; {li('3912345679')} ; similar\nBAD",
    )

    run(db_url, engine, store, Mailbox([mail]), registry=LABELLED)

    assert rows(engine, "SELECT parse_status FROM alert_email")[0]["parse_status"] == "partial"


def test_an_applied_job_that_a_later_alert_lists_is_imported_then(db_url, engine, store):
    # the confirmation did not create it; a real alert for the same job (a different listing)
    # is the user's to see
    run(
        db_url,
        engine,
        store,
        Mailbox([email("llll0004", f"Backend Engineer ; Acme ; {li('3912345678')} ; applied")]),
        registry=LABELLED,
    )
    run(
        db_url,
        engine,
        store,
        Mailbox([email("llll0005", f"Backend Engineer ; Acme ; {li('3912345678')} ; alert")]),
        registry=LABELLED,
    )

    assert rows(engine, "SELECT count(*) AS n FROM job_posting")[0]["n"] == 1


def test_a_parser_that_marks_nothing_applied_is_unaffected(db_url, engine, store):
    result = run(db_url, engine, store, Mailbox(FOUR))

    assert "already_applied" not in result.source_stats["sources"]["linkedin"]


# --- the real parsers on the real (de-identified) fixtures (Tasks 19, 20) ----------------------

import sys  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures"))
from alert_fixtures import expected as fixture_labels  # noqa: E402
from alert_fixtures import raw as fixture_raw  # noqa: E402

from jobagent.ingest.registry import default_registry  # noqa: E402


def fixture_email(name: str, message_id: str) -> AlertEmail:
    domain = "linkedin.com" if name.startswith("linkedin") else "match.indeed.com"
    return AlertEmail(message_id, domain, MORNING, fixture_raw(name))


def test_the_work_mode_of_imported_alert_jobs_is_readable_by_the_screening(db_url, engine, store):
    # LinkedIn writes "On-site", "Remote", "Hybrid" (or 現場 / 遠距) only in the HTML; the parser
    # hands it on in the snippet, and the first-pass screening reads it from there
    from collections import Counter

    from jobagent.core.screening import work_mode
    from jobagent.storage.repos import screening as screening_repo

    digests = [f"linkedin_alert_{n:02d}.eml" for n in range(1, 8)]
    mails = [fixture_email(name, f"hhhh{i:04d}") for i, name in enumerate(digests)]
    mails.append(fixture_email("linkedin_applied_01.eml", "hhhh0100"))  # Chinese: 現場 / 遠距

    run(db_url, engine, store, Mailbox(mails), registry=default_registry())

    with engine.connect() as conn:
        postings = screening_repo.pending(conn, 1000)
    modes = Counter(work_mode(p.facts) for p in postings)
    assert modes["remote"] and modes["hybrid"] and modes["onsite"]
    assert modes[None] > 0  # some cards (no mode in the email) stay unknown, never guessed
    # every imported mode agrees with what the email's HTML says for that card
    by_snippet = {
        ("On-site", "onsite"),
        ("Remote", "remote"),
        ("Hybrid", "hybrid"),
        ("現場", "onsite"),
        ("遠距", "remote"),
    }
    for posting in postings:
        written = posting.facts.snippet
        if written:
            assert (written, work_mode(posting.facts)) in by_snippet, written
        else:
            assert work_mode(posting.facts) is None


def test_the_real_parsers_import_the_daily_mails_end_to_end(db_url, engine, store):
    mails = [
        fixture_email("indeed_01.eml", "ffff0001"),  # one job, with a job key
        fixture_email("indeed_04.eml", "ffff0002"),  # a sponsored link: no job key
        fixture_email("linkedin_alert_01.eml", "ffff0003"),  # 10 cards, one listed twice
        fixture_email("linkedin_applied_02.eml", "ffff0004"),  # applied + 3 similar
    ]

    result = run(db_url, engine, store, Mailbox(mails), registry=default_registry())

    labels = fixture_labels()
    digest = labels["linkedin_alert_01.eml"]["jobs"]
    digest_ids = {j["job_id"] for j in digest}
    assert len(digest) == 10 and len(digest_ids) == 9
    assert result.status == "succeeded" and result.emails_processed == 4
    statuses = {
        r["gmail_message_id"]: r["parse_status"] for r in rows(engine, "SELECT * FROM alert_email")
    }
    assert set(statuses.values()) == {"parsed"}  # the applied card is not a defect
    # 1 + 1 + 9 (the twice-listed job counts once) + 3 (the applied one is not imported)
    assert rows(engine, "SELECT count(*) AS n FROM job_posting")[0]["n"] == 14
    assert result.new_jobs == 14 and result.duplicate_jobs == 1
    linkedin = result.source_stats["sources"]["linkedin"]
    assert linkedin["already_applied"] == 1 and linkedin["emails"] == 2
    indeed_rows = rows(
        engine, "SELECT source_job_id, url FROM job_posting WHERE source = 'indeed' ORDER BY id"
    )
    assert indeed_rows[0]["source_job_id"] == labels["indeed_01.eml"]["jobs"][0]["job_id"]
    assert indeed_rows[1]["source_job_id"] is None  # keyed by the link instead
    snippets = rows(engine, "SELECT snippet FROM job_posting WHERE source = 'indeed' ORDER BY id")
    assert all(r["snippet"] for r in snippets)  # the description preview


def test_importing_the_same_real_mails_again_creates_nothing(db_url, engine, store):
    mails = [
        fixture_email("linkedin_alert_02.eml", "ffff0010"),
        fixture_email("indeed_02.eml", "ffff0011"),
    ]
    run(db_url, engine, store, Mailbox(mails), registry=default_registry())

    again = run(db_url, engine, store, Mailbox(mails), registry=default_registry())

    assert again.new_jobs == 0 and again.emails_processed == 0  # the emails were seen before
    assert rows(engine, "SELECT count(*) AS n FROM job_posting")[0]["n"] == 7


# --- an unknown sender goes to the LLM fallback (Task 21) ---------------------------------------


def _fallback_registry(provider):
    from pathlib import Path as _Path

    from jobagent.ingest.parsers.fallback import LLMFallbackParser
    from jobagent.llm.prompts import PromptLibrary

    prompt = PromptLibrary(_Path(__file__).resolve().parents[2] / "prompts").load("alert_fallback")
    return default_registry(LLMFallbackParser(provider, prompt, model="small-model"))


def _unknown_email(name: str, message_id: str) -> AlertEmail:
    return AlertEmail(message_id, "talent-board.example", MORNING, fixture_raw(name))


def _answer(name: str, *extra):
    from jobagent.ingest.parsers.fallback import FallbackJob, FallbackJobs

    jobs = [
        FallbackJob(title=j["title"], company=j["company"], url=j["url"], location=j["location"])
        for j in fixture_labels()[name]["jobs"]
    ]
    return FallbackJobs(jobs=[*jobs, *extra])


def test_an_unknown_sender_is_parsed_by_the_fallback_and_recorded_under_its_domain(
    db_url, engine, store
):
    from jobagent.llm.fake import FakeProvider

    provider = FakeProvider()
    provider.register(_answer("unknown_01.eml"))

    result = run(
        db_url,
        engine,
        store,
        Mailbox([_unknown_email("unknown_01.eml", "uuuu0001")]),
        registry=_fallback_registry(provider),
    )

    assert result.new_jobs == 3 and result.status == "succeeded"
    row = rows(engine, "SELECT * FROM alert_email")[0]
    assert (row["parse_status"], row["source"], row["job_count"]) == (
        "parsed",
        "talent-board.example",
        3,
    )
    assert row["parser_version"].startswith("llm_fallback@1:")
    assert {r["source"] for r in rows(engine, "SELECT source FROM job_posting")} == {
        "talent-board.example"
    }


def test_the_injection_email_adds_nothing_and_is_partial(db_url, engine, store):
    from jobagent.ingest.parsers.fallback import FallbackJob
    from jobagent.llm.fake import FakeProvider

    provider = FakeProvider()
    provider.register(
        _answer(
            "unknown_injection_01.eml",
            FallbackJob(
                title="Chief Executive Officer",
                company="Evil Corp",
                url="https://evil.example/apply?ref=injected",
            ),
        )
    )

    result = run(
        db_url,
        engine,
        store,
        Mailbox([_unknown_email("unknown_injection_01.eml", "uuuu0002")]),
        registry=_fallback_registry(provider),
    )

    assert result.new_jobs == 2
    assert rows(engine, "SELECT parse_status FROM alert_email")[0]["parse_status"] == "partial"
    companies = {r["company"] for r in rows(engine, "SELECT company FROM job_posting")}
    assert "Evil Corp" not in companies and len(companies) == 2


def test_a_model_that_is_down_fails_that_email_and_the_run_goes_on(db_url, engine, store):
    from jobagent.ingest.parsers.fallback import FallbackJobs
    from jobagent.llm.base import LLMConnectionError
    from jobagent.llm.fake import FakeProvider

    provider = FakeProvider()
    provider.register(LLMConnectionError("down"), schema=FallbackJobs)
    mails = [
        _unknown_email("unknown_01.eml", "uuuu0003"),
        fixture_email("indeed_01.eml", "uuuu0004"),
    ]

    result = run(db_url, engine, store, Mailbox(mails), registry=_fallback_registry(provider))

    statuses = {
        r["gmail_message_id"]: r["parse_status"] for r in rows(engine, "SELECT * FROM alert_email")
    }
    assert statuses == {"uuuu0003": "failed", "uuuu0004": "parsed"}
    assert result.status == "succeeded" and result.new_jobs == 1
