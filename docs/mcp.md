# MCP server

`jobagent mcp` lets Claude Code, Claude Desktop or any MCP client use this project's tools: search the
experience database, read the daily list, assess a posting, draft and approve a resume, record an
application. It uses the same services, the same budget and the same privacy rules as the web app.

## It opens no port

The server speaks MCP over **standard input and output (stdio)**. The client starts the process and
talks to it through pipes, so there is nothing to connect to from another machine, and nothing to
bind to an address. (`tests/integration/test_mcp.py` starts the real command and checks that the
process has no listening socket.) Because the protocol owns standard output, logs go to standard
error.

The server needs the same settings as the rest of the project (`JOBAGENT_DATABASE_URL` and the API
keys you use). It reads them **from the environment only** (it does not load a `.env` itself): put
them in the client's `env` block as in the examples below, or start it with
`uv run --env-file .env jobagent mcp`. `docker compose run` passes through what the `app` service
declares from your `.env`.

If it cannot start (invalid settings, the database is down) it prints one line starting with
`Error:` to standard error and exits with code 1: no traceback, no connection string.

## Set it up

### Claude Code

From a clone of this repository (Postgres running, `uv sync` done):

```bash
claude mcp add jobagent -- uv run --directory /absolute/path/to/job-agent jobagent mcp
```

or in a project's `.mcp.json`:

```json
{
  "mcpServers": {
    "jobagent": {
      "command": "uv",
      "args": ["run", "--directory", "/absolute/path/to/job-agent", "jobagent", "mcp"],
      "env": { "JOBAGENT_DATABASE_URL": "postgresql://jobagent:PASSWORD@127.0.0.1:5432/jobagent" }
    }
  }
}
```

### Claude Desktop

Edit `claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`):

```json
{
  "mcpServers": {
    "jobagent": {
      "command": "uv",
      "args": ["run", "--directory", "/absolute/path/to/job-agent", "jobagent", "mcp"],
      "env": { "JOBAGENT_DATABASE_URL": "postgresql://jobagent:PASSWORD@127.0.0.1:5432/jobagent" }
    }
  }
}
```

### With Docker instead of `uv`

```bash
docker compose run --rm -T app jobagent mcp
```

`-T` is required: without it Docker allocates a terminal and corrupts the protocol. Three of the
tools (`search_experience`, `parse_job`, `evaluate_fit`) need the embedder service, which `docker
compose run app` does not start by itself: run `docker compose up -d embedder` first (or use the
embedder's own `JOBAGENT_EMBEDDER_URL`). Use that command
as the `command`/`args` of either config above (`"command": "docker"`, `"args": ["compose", "-f",
"/absolute/path/to/job-agent/docker-compose.yml", "run", "--rm", "-T", "app", "jobagent", "mcp"]`).

## Try it without your own data

Set `JOBAGENT_DEMO_MODE=true`, import the demo experience (`jobagent experience import
seed/demo/experience.yaml`) and ask:

> What have I done with Kafka?  → `search_experience`
> Which postings came in today, best first? → `list_daily_jobs`

A real session, run against a throwaway database with only the demo data (the output is trimmed):

```text
tools: search_experience, parse_job, evaluate_fit, generate_resume, approve_resume,
       log_application, gap_report, ingest_job_alerts, list_daily_jobs

list_daily_jobs {"days": 1}
  86  Northwind Logistics   Backend Engineer   "Python, FastAPI and Kafka experience matches."
  78  Harbor Cloud Services Platform Engineer  "Kubernetes and Terraform work matches."

search_experience {"query": "event streaming with Kafka", "k": 2}
  dfc-kafka-events   Introduced Kafka to stream shipment status events between 6 services, ...
  plh-kafka-outbox   Implemented the transactional outbox pattern with Kafka and PostgreSQL ...
```

## The nine tools

| Tool | What it does | Writes | Spends tokens |
|---|---|---|---|
| `search_experience` | keyword and meaning search of the experience items | nothing | no (a local embedding call) |
| `list_daily_jobs` | postings of the last N days, best first-pass score first | nothing | no |
| `gap_report` | what postings ask for that the experience does not show | nothing | no |
| `parse_job` | parse a full job description into checked requirements; with `company` and `title` it creates the posting | `job_posting` (creates it, marks it a candidate, stores the text), `job_requirement` (replaces the posting's requirements and its earlier assessments when the text changes), `budget_reservation`, `llm_call` | yes |
| `evaluate_fit` | assess the fit, return the gap matrix | `fit_assessment`, `requirement_match`, `budget_reservation`, `llm_call` | yes |
| `generate_resume` | draft a one-page resume, stop before approval | `resume_version` (a draft), the resume graph's checkpoint tables, `budget_reservation`, `llm_call` | yes |
| `approve_resume` | **irreversible**: approve a draft that passed every check, freeze the PDF and DOCX | `resume_version` (approved: can never change or be deleted), checkpoint tables, three files in `snapshots/` | no |
| `log_application` | record that you applied (the AI score of that day is frozen with it) | `application` (going back to `preparing` clears the date and the score) | no |
| `ingest_job_alerts` | import Gmail job alerts now and screen them | `alert_email`, `job_posting`, `job_screening`, `ingest_run`, `llm_call`, raw email files under the data folder | small model for the reasons |

Rules the tools share with the web app: a posting must be a candidate before it is assessed or drafted
(`parse_job` makes the posting you name a candidate; a posting you dismissed stays dismissed until you
put it back in the web app); a posting that already has a *different* job description is only
replaced when `replace_jd=true`; `evaluate_fit` needs a parsed posting and `generate_resume` an
assessment, and are refused (before any money is set aside) when they do not have one; a request
refused for budget leaves no empty posting behind; `approve_resume` is an error, not a result, when
the draft cannot be approved yet.

Every tool says this in its own description, and carries MCP annotations: the three read-only tools
are marked `readOnlyHint`; none of the others deletes anything (`destructiveHint` is false). A client
that asks before running a writing tool will ask for exactly the ones in the table.

## Money

The tools that call the model go through the same daily budget as the web app
(`JOBAGENT_DAILY_LLM_BUDGET_USD`, default 3). When a posting would be the 4th prepared today
(`JOBAGENT_PREPARE_CONFIRM_AFTER`), the tool refuses with the estimated cost and asks the client to
call it again with `confirm=true`: the model should tell you the estimate and ask. Passing the
daily limit is refused outright. More work on a posting already counted today is not a new run, so
repeating work on one posting is stopped only by the daily limit.

`ingest_job_alerts` is not reserved per call: the screening reasons use the small model and a day's
import costs cents. It is refused once today's budget is used up, and only one import runs at a time
(the web app's import button and the scheduled import take the same lock).

## Privacy

With `JOBAGENT_DEMO_MODE=true` no tool returns an experience item marked `private`, and an assessment
made with private items in view is not shown. Without it, the tools see everything the web app sees:
only connect a client you trust to your real data, and remember its answers go to whichever model
that client uses.

## Errors

A failed tool returns a short message (`the language model call failed (LLMConnectionError)`, `no job
posting with id 7`, `this would pass today's budget ...`). Messages from the tools never contain a
key, a file path or a host name; anything unexpected is reported by its type only, and the detail
goes to the log on standard error. One exception to "short": when a client sends an argument of the
wrong type, the SDK's own validation message quotes that argument back (it is the client's own
input, not a secret).

## In Claude Code

Claude Code calling two tools against a throwaway database with only invented data (2026-12-28).
The image is the text of a real interactive session, rendered to PNG; the banner and input box are
cut off.

![Claude Code calling search_experience and list_daily_jobs](images/mcp-claude-code.png)
