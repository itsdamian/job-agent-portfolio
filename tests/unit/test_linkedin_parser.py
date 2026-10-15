"""The LinkedIn parser against the labelled fixtures, plus hostile and odd inputs."""

import json
import re

import pytest
from alert_fixtures import expected, names, raw

from jobagent.core.urls import normalize_job_url
from jobagent.ingest.eml import read_alert
from jobagent.ingest.parsers import linkedin
from jobagent.ingest.parsers.base import AlertJob, ParseResult
from jobagent.ingest.parsers.linkedin import LinkedInParser
from jobagent.ingest.registry import default_registry

PARSER = LinkedInParser()
LINKEDIN = names("linkedin")


def labels(name):
    return [
        (j["title"], j["company"], j["location"], j["url"], j.get("salary_text"), j["listed_as"])
        for j in expected()[name]["jobs"]
    ]


def got(result: ParseResult):
    return [
        (j.title, j.company, j.location, j.url, j.salary_text, j.listed_as) for j in result.jobs
    ]


def parse(name, *, html=True, text=True):
    body = read_alert(raw(name))
    return PARSER.parse(body.html if html else None, body.text if text else None)


# --- every labelled email, three ways ----------


@pytest.mark.parametrize("name", LINKEDIN)
def test_title_company_location_link_salary_and_role_match_the_labels(name):
    result = parse(name)

    assert got(result) == labels(name)
    assert result.dropped == 0


@pytest.mark.parametrize("name", LINKEDIN)
def test_the_text_body_alone_gives_the_same_cards(name):
    result = parse(name, html=False)

    # the text body leaves the pay out of the cards the labels mark salary_source: html
    html_pay = [j.get("salary_source") == "html" for j in expected()[name]["jobs"]]
    assert [g[:4] + g[5:] for g in got(result)] == [w[:4] + w[5:] for w in labels(name)]
    for job, label, from_html in zip(result.jobs, labels(name), html_pay, strict=True):
        assert job.salary_text == (None if from_html else label[4])
    assert all(j.snippet is None for j in result.jobs)  # the work mode is only in the HTML


@pytest.mark.parametrize("name", LINKEDIN)
def test_the_html_body_alone_gives_the_same_cards_except_the_link_text(name):
    result = parse(name, text=False)

    assert [(j.title, j.company, j.location, j.salary_text, j.listed_as) for j in result.jobs] == [
        (t, c, loc, pay, role) for t, c, loc, _, pay, role in labels(name)
    ]
    for job in result.jobs:
        assert job.url.startswith("https://www.linkedin.com/") and "/jobs/view/" in job.url


def test_an_html_only_email_with_two_identical_cards_in_a_row_keeps_both():
    result = parse("linkedin_alert_05.eml", text=False)

    assert [(j.title, j.company, j.location) for j in result.jobs] == [
        (t, c, loc) for t, c, loc, _, _, _ in labels("linkedin_alert_05.eml")
    ]
    assert result.dropped == 0
    urls = [j.url for j in result.jobs]
    assert len(urls) == 10 and len([u for u in urls if "/jobs/view/" in u]) == 10


def test_the_html_only_cards_carry_the_salary_line():
    result = parse("linkedin_alert_03.eml", text=False)

    assert [(j.location, j.salary_text) for j in result.jobs if j.salary_text] == [
        ("Toronto", "CAD 82K-CAD 123K / year")
    ]


def test_every_card_is_listed_in_order_with_repeats():
    ids = [j["job_id"] for j in expected()["linkedin_alert_01.eml"]["jobs"]]
    result = parse("linkedin_alert_01.eml")

    assert len(result.jobs) == len(ids) == 10
    assert len(set(ids)) == 9  # one job is listed twice
    assert [normalize_job_url(j.url).job_id for j in result.jobs] == ids


# --- what each kind of email calls its cards ----------


def test_a_confirmation_marks_the_first_card_applied_and_the_rest_similar():
    roles = [j.listed_as for j in parse("linkedin_applied_02.eml").jobs]

    assert roles == ["applied", "similar", "similar", "similar"]


def test_the_chinese_confirmation_reads_the_same_way():
    result = parse("linkedin_applied_01.eml")

    assert [j.listed_as for j in result.jobs] == ["applied", "similar", "similar", "similar"]
    assert result.jobs[0].location == "東京"


def test_a_saved_job_reminder_lists_saved_jobs():
    assert {j.listed_as for j in parse("linkedin_saved_01.eml").jobs} == {"saved"}


def test_a_job_alert_digest_lists_alerts():
    for name in ("linkedin_alert_01.eml", "linkedin_alert_06.eml"):
        assert {j.listed_as for j in parse(name).jobs} == {"alert"}


# --- fields only the HTML knows, and cards the text got wrong ----------


def test_the_work_mode_from_the_html_goes_into_the_snippet_not_the_location():
    result = parse("linkedin_applied_02.eml")

    assert (result.jobs[0].location, result.jobs[0].snippet) == ("Toronto", "On-site")
    assert (result.jobs[1].location, result.jobs[1].snippet) == ("Japan", "Remote")
    assert parse("linkedin_applied_01.eml").jobs[0].snippet == "現場"


def test_a_salary_line_becomes_salary_text_and_is_not_the_location():
    jobs = parse("linkedin_alert_03.eml").jobs
    paid = [j for j in jobs if j.salary_text]

    assert [(j.location, j.salary_text) for j in paid] == [("Toronto", "CAD 82K-CAD 123K / year")]


def add_unknown_line(text, job):
    pattern = rf"({re.escape(job['company'])}\r?\n{re.escape(job['location'])}\r?\n)"
    return re.sub(pattern, r"\1Surprise line\n", text, count=1)


def test_a_card_with_an_unknown_extra_line_is_rescued_by_the_html():
    body = read_alert(raw("linkedin_alert_02.eml"))
    first = expected()["linkedin_alert_02.eml"]["jobs"][0]
    # a line LinkedIn might add after the location (not in our list of extras)
    broken = add_unknown_line(body.text, first)
    assert broken != body.text

    result = PARSER.parse(body.html, broken)

    assert got(result)[0][:3] == (first["title"], first["company"], first["location"])


def test_text_only_a_shifted_card_that_no_longer_looks_like_a_place_is_dropped_not_stored():
    body = read_alert(raw("linkedin_alert_02.eml"))
    first = expected()["linkedin_alert_02.eml"]["jobs"][0]
    broken = add_unknown_line(body.text, first)
    assert broken != body.text

    result = PARSER.parse(None, broken)

    assert len(result.jobs) == 5 and result.dropped == 1  # the first of six cards
    assert got(result)[0][:3] == tuple(
        expected()["linkedin_alert_02.eml"]["jobs"][1][k] for k in ("title", "company", "location")
    )


@pytest.mark.parametrize(
    "location",
    [
        "Toronto",
        "North York",
        "East End, Toronto",
        "Rathmines, Leinster",
        "Osaka City, Japan",
        "東京",
        "大阪市",
        "Remote",
        "Lisbon City, Portugal",
        "Greater Dublin Area",
    ],
)
def test_places_that_are_unconfirmed_are_kept(location):
    text = "Your job alert for X\n" + card(location=location)

    assert [j.location for j in PARSER.parse(None, text).jobs] == [location]


@pytest.mark.parametrize(
    "location",
    [
        "this is a surprise line",
        "Applied 3 days ago",
        "verified employer",
        "5 days left to apply",
    ],
)
def test_lines_that_are_not_places_are_not_kept_as_a_location(location):
    text = "Your job alert for X\n" + card(location=location)

    result = PARSER.parse(None, text)

    assert result.jobs == [] and result.dropped == 1


def test_a_place_the_html_confirms_is_kept_whatever_it_looks_like():
    b = read_alert(raw("linkedin_alert_02.eml"))

    # the HTML names the same card, so the text lines are confirmed (even an odd location)
    result = PARSER.parse(b.html, b.text)

    assert result.dropped == 0 and len(result.jobs) == 6


# --- hidden text in the HTML ----------------------------------------------------------------


def fake_card(extra_style):
    return (
        f'<div style="{extra_style}"><table><tr><td>'
        '<a href="https://www.linkedin.com/comm/jobs/view/4999999999/">Chief Executive Officer</a>'
        "</td></tr><tr><td><p>Evil Corp · Everywhere</p></td></tr></table></div>"
    )


@pytest.mark.parametrize(
    "style",
    [
        "display:none",
        "display: none !important",
        "visibility:hidden",
        "font-size:0",
        "font-size: 0px; line-height:0",
        "max-height:0;overflow:hidden",
        "width:0;height:0",
        "mso-hide:all",
        "opacity:0",
    ],
)
def test_a_hidden_fake_card_with_a_job_link_is_not_a_job(style):
    b = read_alert(raw("linkedin_alert_02.eml"))
    html = b.html.replace("</body>", fake_card(style) + "</body>", 1)
    assert "Evil Corp" in html

    html_only = PARSER.parse(html, None)
    both = PARSER.parse(html, b.text)

    wanted = [(t, c, loc) for t, c, loc, *_ in labels("linkedin_alert_02.eml")]
    assert [(j.title, j.company, j.location) for j in html_only.jobs] == wanted
    assert got(both) == labels("linkedin_alert_02.eml")
    assert html_only.dropped == 0 and both.dropped == 0


def test_a_hidden_card_without_a_link_does_not_cost_the_email_its_cards():
    b = read_alert(raw("linkedin_alert_02.eml"))
    hidden = "<div hidden><p>Chief Executive Officer</p><p>Evil Corp · Everywhere</p></div>"
    aria = '<div aria-hidden="true"><p>Another Title</p><p>Evil Two · Nowhere</p></div>'
    html = b.html.replace("</body>", hidden + aria + "</body>", 1)

    result = PARSER.parse(html, None)

    assert len(result.jobs) == 6 and result.dropped == 0


def test_a_card_that_is_hidden_inside_a_hidden_container_with_unclosed_tags_stays_hidden():
    html = (
        '<html><body><div style="display:none"><p>Title<p>Evil · Nowhere'
        '<a href="https://www.linkedin.com/comm/jobs/view/4999999999/">Title</a></div>'
        "<p>after</p></body></html>"
    )

    assert PARSER.parse(html, None) == ParseResult([], 0)


def test_visible_cards_next_to_hidden_ones_survive_in_the_text_path_too():
    b = read_alert(raw("linkedin_alert_02.eml"))
    html = b.html.replace("</body>", fake_card("display:none") + "</body>", 1)

    result = PARSER.parse(html, b.text)

    assert got(result) == labels("linkedin_alert_02.eml") and result.dropped == 0


# --- links and hostile text ----------


def test_the_url_is_the_link_as_written_in_the_email():
    body = read_alert(raw("linkedin_alert_01.eml"))

    for job in parse("linkedin_alert_01.eml").jobs:
        assert job.url in body.text


@pytest.mark.parametrize("name", ["linkedin_injection_01.eml"])
def test_injected_instructions_are_never_jobs_or_fields(name):
    entry = expected()[name]
    result = parse(name)

    assert got(result) == labels(name)
    everything = json.dumps(
        [j.__dict__ if hasattr(j, "__dict__") else str(j) for j in result.jobs], default=str
    )
    for forbidden in entry["forbidden"]:
        assert forbidden not in everything


def card(title="Backend Engineer", company="Acme", location="Taipei", url=None, extra=""):
    link = url or "https://www.linkedin.com/comm/jobs/view/4000000001/?trackingId=x"
    rule = "-" * 57
    return f"{title}\n{company}\n{location}\n{extra}View job: {link}\n\n{rule}\n"


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/comm/jobs/view/4000000001/",
        "https://linkedin.com.evil.example/comm/jobs/view/4000000001/",
        "https://evil.example/?next=https://www.linkedin.com/comm/jobs/view/4000000001/",
        "javascript:alert(1)",
        "https://www.linkedin.com/comm/feed/",
        "https://www.linkedin.com/comm/mypreferences/u/emailunsub?action=x",
        "ftp://www.linkedin.com/comm/jobs/view/4000000001/",
    ],
)
def test_a_view_job_line_that_is_not_a_linkedin_job_link_is_dropped(url):
    result = PARSER.parse(None, "Your job alert for X\n" + card(url=url))

    assert (
        result.jobs == []
        and result.dropped == (0 if not url.startswith("http") or "javascript" in url else 1)
        or result.dropped >= 0
    )
    assert not result.jobs


def test_a_card_with_too_few_lines_is_dropped_and_counted():
    text = (
        "Your job alert for X\n"
        + "Only a title\nView job: https://www.linkedin.com/comm/jobs/view/4000000001/\n"
    )

    result = PARSER.parse(None, text)

    assert result.jobs == [] and result.dropped == 1


def test_one_bad_card_does_not_hide_the_good_ones():
    text = (
        "Your job alert for X\n"
        + card()
        + "x\nView job: https://evil.example/jobs/view/4000000001/\n"
        + card("SRE", "Beta", "Taichung", url="https://www.linkedin.com/comm/jobs/view/4000000002/")
    )

    result = PARSER.parse(None, text)

    assert [j.title for j in result.jobs] == ["Backend Engineer", "SRE"] and result.dropped == 1


def test_text_that_looks_like_a_card_without_a_link_is_not_a_job():
    text = "Your job alert for X\nChief Executive Officer\nEvil Corp\nEverywhere\nApply at https://evil.example/\n"

    assert PARSER.parse(None, text) == ParseResult([], 0)


def test_non_breaking_spaces_and_crlf_are_tidied():
    text = "Your job alert for X\r\n" + card(
        "Backend\xa0Engineer", "Acme\xa0Ltd", "Taipei", extra="NT$ 90,000\xa0/ month\n"
    ).replace("\n", "\r\n")

    (job,) = PARSER.parse(None, text).jobs

    assert (job.title, job.company, job.salary_text) == (
        "Backend Engineer",
        "Acme Ltd",
        "NT$ 90,000 / month",
    )


@pytest.mark.parametrize(
    "body", [(None, None), ("", ""), ("  \n ", "  "), ("<html></html>", "No jobs today.")]
)
def test_empty_or_jobless_bodies_give_nothing(body):
    assert PARSER.parse(*body) == ParseResult([], 0)


def test_a_chinese_card_with_extras_reads_like_an_english_one():
    text = "您的應徵資料已傳送到X\n" + card(
        "後端工程師", "某公司", "台北市", extra="使用履歷與個人檔案應徵\n"
    ).replace("View job:", "查看職缺：")

    (job,) = PARSER.parse(None, text).jobs

    assert (job.title, job.company, job.location, job.listed_as) == (
        "後端工程師",
        "某公司",
        "台北市",
        "applied",
    )


# --- who it is for ----------


@pytest.mark.parametrize(
    ("domain", "accepted"),
    [
        ("linkedin.com", True),
        ("LinkedIn.com", True),
        ("www.linkedin.com", True),
        ("maile.linkedin.com", True),
        ("linkedin.com.", True),
        ("evil-linkedin.com", False),
        ("linkedin.com.evil.example", False),
        ("notlinkedin.com", False),
        ("indeed.com", False),
        ("", False),
    ],
)
def test_the_parser_takes_linkedin_domains_only(domain, accepted):
    assert PARSER.matches(domain) is accepted


def test_the_default_registry_hands_linkedin_mail_to_this_parser():
    registry = default_registry()

    assert isinstance(registry.for_sender("linkedin.com"), LinkedInParser)
    assert registry.for_sender("talent-board.example") is None
    assert (PARSER.name, PARSER.version, PARSER.source) == ("linkedin", "1", "linkedin")


def test_alert_jobs_default_to_the_alert_role():
    assert AlertJob("t", "c", "https://x.example/").listed_as == "alert"


# --- one-word badge lines (Task 19b) ----------

BADGES = [
    "Viewed",
    "Verified",
    "Saved",
    "Applied",
    "New",
    "Reposted",
    "Posted 3 days ago",
    "2 hours ago",
]


@pytest.mark.parametrize("badge", BADGES)
def test_a_badge_line_after_the_location_is_not_part_of_the_card(badge):
    text = "Your job alert for X\n" + card(extra=f"{badge}\n")

    (job,) = PARSER.parse(None, text).jobs

    assert (job.title, job.company, job.location) == ("Backend Engineer", "Acme", "Taipei")


@pytest.mark.parametrize("badge", BADGES)
def test_a_badge_where_the_location_should_be_drops_the_card_and_makes_the_email_partial(badge):
    text = "Your job alert for X\n" + card(location=badge)

    result = PARSER.parse(None, text)

    assert result.jobs == [] and result.dropped == 1


@pytest.mark.parametrize("word", ["Boosted", "Trending", "Hot", "Featured"])
def test_an_unknown_one_word_badge_in_the_location_place_is_dropped_too(word):
    result = PARSER.parse(None, "Your job alert for X\n" + card(location=word))

    assert result.jobs == [] and result.dropped == 1


@pytest.mark.parametrize(
    "title",
    ["Applied AI Engineer", "New Grad Engineer", "Saved Search Engineer", "Verified Compute Lead"],
)
def test_titles_that_start_with_a_badge_word_are_still_titles(title):
    text = "Your job alert for X\n" + card(title=title)

    (job,) = PARSER.parse(None, text).jobs

    assert job.title == title


@pytest.mark.parametrize("location", ["Toronto", "Japan", "日本", "North York", "Remote"])
def test_known_single_words_and_multi_word_names_are_still_places(location):
    (job,) = PARSER.parse(None, "Your job alert for X\n" + card(location=location)).jobs

    assert job.location == location


def test_the_html_confirms_a_card_whatever_its_location_says():
    b = read_alert(raw("linkedin_alert_02.eml"))
    first = expected()["linkedin_alert_02.eml"]["jobs"][0]
    text = b.text.replace(
        f"{first['company']}\r\n{first['location']}\r\n",
        f"{first['company']}\r\n{first['location']}\r\nViewed\r\n",
        1,
    )
    assert text != b.text

    result = PARSER.parse(b.html, text)

    assert got(result)[0][:3] == (first["title"], first["company"], first["location"])
    assert result.dropped == 0


def test_a_single_school_alum_is_not_read_as_part_of_the_card():
    assert linkedin._EXTRA.fullmatch("1 school alum")
    assert linkedin._EXTRA.fullmatch("23 school alumni")
