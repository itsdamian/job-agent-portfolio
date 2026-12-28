# Setup

`scripts/setup.sh` takes a fresh clone to a running stack: it checks your computer, writes `.env`
(generating the secrets), helps with the Gmail sign-in, starts everything and waits until it is
healthy. It is safe to run again.

```bash
git clone <your fork> && cd job-agent
scripts/setup.sh
```

You need: **Docker** with Compose v2 (Docker Desktop, or Docker Engine plus the Compose plugin),
about **6 GiB of memory for Docker** and **10 GiB of free disk**, an **Anthropic API key** (optional:
without it the daily list and scores still work, the AI reasons, assessment and resumes stay off),
and a Google account with the job-alert emails if you want the daily import. The script runs in
macOS's own bash 3.2 as well as newer bashes; it needs nothing installed besides Docker.

The first start builds the images and downloads the embedding model (about 2.3 GB): expect 5 to 15
minutes. Later runs take seconds.

## What it does, in order

1. **Checks** Docker is installed and running, Compose is v2, no Compose project of the same name
   belongs to another folder (see below), Docker has enough memory (a 5 GiB setting passes with a
   warning, 6 GiB or more is comfortable) and the disk has room. Each failure says what is missing
   and what to do, and stops before anything is written. The ports (database 5432, web 8080,
   embedder 8001) are checked right after `.env` is written, before anything starts.
2. **Writes `.env`**: a random database password and API token, your time zone, the import time,
   the Gmail label and sender domains, your Anthropic key (typed hidden, never shown or logged)
   and the embedding model (see [Full and light embedding](#full-and-light-embedding)).
   Every question has a default; press Enter to take it. The file is created readable only by you,
   in a temporary file that replaces `.env` in one step, so Ctrl-C never leaves a half-written file.
3. **Builds** the app image.
4. **Connects Gmail (read-only)**: see below.
5. **Starts** the stack and waits until every service is healthy, then runs `jobagent config check`.
6. **Prints** the address and the commands to see status, logs and to stop it.

## Running it again

It only adds what is missing and never changes a value that is already in `.env`. The one exception
is the template's placeholder `POSTGRES_PASSWORD=change-me`, which is replaced by a random password;
if a database volume from an earlier run already exists, the script stops instead (a new password
would lock the app out of it) and says how to continue. It creates the data folder if needed and
writes into it only the Gmail token (and, if you gave `JOBAGENT_SETUP_GMAIL_CLIENT_SECRET` from
elsewhere, a copy of that file as `client_secret.json`); nothing already there is changed. Run it
again after fixing a failure, after changing a port in `.env`, or after you have put the Gmail files
in place. If nothing is missing, `.env` is not even rewritten.

## Without questions

```bash
scripts/setup.sh --yes        # also the default when there is no terminal
```

Answers come from the environment (all optional): `JOBAGENT_SETUP_ANTHROPIC_API_KEY`,
`JOBAGENT_SETUP_TIMEZONE`, `JOBAGENT_SETUP_INGEST_TIME`, `JOBAGENT_SETUP_GMAIL_LABEL`,
`JOBAGENT_SETUP_GMAIL_SENDER_DOMAINS`, `JOBAGENT_SETUP_GMAIL_CLIENT_SECRET` (a path),
`JOBAGENT_SETUP_AUTH_PORT`, `JOBAGENT_SETUP_EMBEDDING_MODE` (`full` or `light`). Other switches: `--skip-gmail`, `--reauth`, `--no-start`
(write `.env` and stop), and `JOBAGENT_SETUP_WAIT_SECONDS`, `JOBAGENT_SETUP_SKIP_RESOURCE_CHECK=1`.
A key passed in the environment lives in your shell's environment: the hidden prompt is safer.

Ports follow Docker Compose's rule: a variable in your environment beats `.env`.

## A second copy on the same computer

`docker-compose.yml` pins the project name `jobagent`, so a second clone would silently take over
the first one's containers and database volume. The script refuses when a project of that name
belongs to another folder. To run two copies, give the second its own name and ports in its own
`.env` (`cp .env.example .env`, then add `COMPOSE_PROJECT_NAME=jobagent2`, `WEB_HOST_PORT=8081`,
`POSTGRES_HOST_PORT=5433`, `EMBEDDER_HOST_PORT=8002`) and run `scripts/setup.sh`; every later
`docker compose` command in that folder then uses the new name. Moving or renaming a checkout makes
it look like another folder; run the setup from the new location after `docker compose down` in the
old one.

## Gmail (read-only)

The app reads one label of your mailbox with the `gmail.readonly` permission and nothing else.

1. In [Google Cloud Console](https://console.cloud.google.com/): create a project, enable the **Gmail
   API**, set up the OAuth consent screen (External, add yourself as a test user) and create an
   **OAuth client ID** of type **Desktop app**. Download the JSON.
2. Save it as `data/client_secret.json` (or give its path in `JOBAGENT_SETUP_GMAIL_CLIENT_SECRET`;
   it is copied there, because only the data folder is visible to the containers).
3. Run `scripts/setup.sh`. A container serves the sign-in page on `127.0.0.1:8765`; open the address
   it prints in your browser and allow read-only access. The script then checks the stored token has
   only `gmail.readonly` (`jobagent gmail check`).

If the sign-in does not finish (port busy, no browser on this machine, a remote server), the script
says so and the rest still starts. To finish later:

- **On this computer** (needs [uv](https://docs.astral.sh/uv/)):
  `uv sync && JOBAGENT_GMAIL_CLIENT_SECRET_FILE=data/client_secret.json uv run jobagent gmail auth`,
  then `scripts/setup.sh` again; it finds `data/gmail_token.json` and checks it.
- **On another computer**: do the same there and copy the resulting `gmail_token.json` into `data/`.
  It can read your mail: keep it private.

`jobagent gmail auth` has `--host` (where the sign-in page listens, `0.0.0.0` in a container),
`--port` and `--no-browser` for these cases.

## Switching it off, cleaning up

```bash
docker compose down            # stop; keeps ./data and the database volume
docker compose down -v         # also deletes the database and the downloaded model
```

## Full and light embedding

Experience search runs on a local model; no text is sent to a cloud embedding service.

| | full (default) | light |
|---|---|---|
| Model | `BAAI/bge-m3`, 1024 dimensions | `intfloat/multilingual-e5-small`, 384 dimensions |
| Container memory cap | 4 GiB | 1.5 GiB |
| Observed memory, idle to light use | 1 to 2.1 GiB | about 0.9 GiB |
| Observed peak, largest batches | not measured | about 1.4 GiB |
| Longest text read | 1024 tokens | 512 tokens (the model's limit) |

With less than about 5 GiB of memory for Docker, the setup stops before it asks the question:
run it with `JOBAGENT_SETUP_EMBEDDING_MODE=light`. `jobagent config check --features` does not yet
report a model mismatch; `jobagent embeddings status` does.

The observed figures come from one machine (Apple Silicon, Docker Desktop) with a small data set.
For how the two compare in search quality, see [retrieval-eval.md](retrieval-eval.md): on a small
demo set the light model finds nearly the same items but ranks them worse.

Vectors from different models cannot be compared, so a database remembers which model made them.
After changing the model of a database that already has experience in it, search and import are
refused until you re-embed:

```bash
scripts/setup.sh --yes                     # with JOBAGENT_SETUP_EMBEDDING_MODE=light (or full)
docker compose exec app jobagent embeddings status
docker compose exec app jobagent embeddings rebuild --confirm
```

The rebuild is one transaction: if it fails, the old vectors stay as they were.

## When something fails

| You see | Do |
|---|---|
| Docker is not installed / not running | install or start Docker Desktop (Linux: be in the `docker` group) |
| Docker has only N GiB of memory | Docker Desktop, Settings, Resources, Memory: 6 GiB or more (light mode: 4 GiB) |
| stored vectors were made by another model | `docker compose exec app jobagent embeddings rebuild --confirm` |
| ports taken | stop what uses them, or set e.g. `WEB_HOST_PORT=8081` in `.env`, and run again |
| services did not become healthy | `docker compose logs --tail 50 <service>`; the embedder is the slow one, run again to wait longer |
| `jobagent config check` warns | `docker compose exec app jobagent config check --features` |
