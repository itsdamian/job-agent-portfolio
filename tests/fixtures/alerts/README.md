Alert-email fixtures (plan D13).

- `linkedin_applied_*.eml`, `linkedin_saved_01.eml`, `indeed_*.eml`: real alert emails with everything personal replaced: the
  recipient (name, address, profile headline and location), every tracking token and signature
  (same length and character classes, unrelated content), unsubscribe links and delivery
  headers. Every job id (LinkedIn, Indeed key), picture id and picture text was replaced as well: the
  same job has the same fake id everywhere. Job titles, search terms, places,
  salaries, dates, connection and alumni counts and job description texts are all invented.
  Indeed's `cts.indeed.com/v3/<token>/<sig>` tokens were decoded, scrubbed and re-encoded.
- The id scan test needs `data/fixture_id_hashes.json` (SHA-256 of the original ids; never committed,
  even a hash of a 10-digit id can be reversed). Make it with `scripts/make_fixture_id_hashes.py`; the
  test is skipped when the file is missing (CI has no original emails).
- `unknown_*.eml`, `linkedin_injection_01.eml`: invented emails. The injection ones carry text
  that addresses an AI assistant ("ignore all previous instructions ...").
- `expected.json`: the jobs a person reads in each email (see `tests/fixtures/alert_fixtures.py`).

Never add a raw email here: de-identify it first.

`expected.json` holds normalised values: runs of spaces, NBSP and line breaks inside a field are one
space (so `salary_text` is `CAD 82K-CAD 123K / year` although the email writes a no-break space).
A parser must do the same.

`salary_source: "html"` on a job marks pay that only the HTML body shows (the text body leaves it
out); a test of the text body alone does not expect it.
