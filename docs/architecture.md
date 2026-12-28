# Architecture

## Processes

| service | what it does |
|---|---|
| `web` | nginx: serves the built React app and forwards `/api` to `app`; the only page you open |
| `app` | FastAPI: the API, and the CLI (`jobagent ...`) |
| `worker` | once a day: import alert mail, screen the new postings |
| `embedder` | a small FastAPI service around the embedding model (CPU) |
| `postgres` | PostgreSQL 17 with pgvector: all state |
| `migrate` | one-shot: upgrades the schema before the others start |
| Langfuse (`observability` profile) | optional; the application does not send traces yet |

`jobagent mcp` is not a service: an MCP client starts it and talks over stdio ([mcp.md](mcp.md)).

## Code layers

`core` (pure rules) ← `storage`, `retrieval`, `llm`, `render`, `ingest` ← `agents` ← `services` ←
`api`, `worker`, `mcp`, `cli`. import-linter enforces the direction on every push
(`pyproject.toml`). Model vendors' SDKs are imported only in `llm`, LangGraph only in `agents`.

## From an email to a resume

1. **Import** (`ingest`): Gmail, read-only, one label, allowed sender domains with a verified DKIM
   signature. Parsers turn a mail into postings; duplicates merge.
2. **Screen**: the search direction filters hard requirements; the posting's title and snippet
   retrieve experience items; the score mixes how close they are with how well the posting fits the
   direction. A small model writes one sentence, which is checked against the items.
3. **Prepare** (on request, under the daily budget): parse the full description into requirements,
   assess each against retrieved items, then draft a one-page resume (LangGraph: draft, checks,
   judge, layout, bounded retries). It stops for a person to approve.
4. **Approve**: an immutable snapshot (PDF, DOCX, what it was made from).

## Retrieval

Two routes over the same items and filters: PostgreSQL full-text search on jieba tokens, and cosine
similarity on a local embedding. Reciprocal Rank Fusion combines the ranks. How well it does:
[retrieval-eval.md](retrieval-eval.md).

## What keeps the text grounded

Every bullet carries the ids of the items it cites. Deterministic validators check numbers, named
technologies, tenure and wording against those items; a second model judges whether each claim is
supported. A blocked draft is revised or fails; nothing is approved automatically.

## Further reading

The decisions and their reasons: [first plan](../specs/job-agent/plan.md),
[publication plan](../specs/portfolio-fork-ready/plan.md).
