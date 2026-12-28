# Security

## Reporting a problem

Please report privately, through GitHub's **Security → Report a vulnerability** on this repository.
Do not open a public issue for it. This is a personal project: expect a best-effort answer, with no
promised time. Only the latest `main` is supported.

## What it assumes

- **One user, self-hosted.** There are no accounts and no separation between users.
- **Not exposed to a network.** Ports bind to `127.0.0.1` and authentication is off by default.
  Before changing `JOBAGENT_BIND_ADDR`, set `JOBAGENT_AUTH_MODE=token` and put an
  access-controlled HTTPS reverse proxy in front.
- **Alert emails and job descriptions are untrusted.** They reach the model as data, never as
  instructions, and what the model writes is checked before it is shown as verified. These are
  layers that reduce risk, not a guarantee: read a resume before you approve it.
- **Gmail is read-only** (`gmail.readonly`). The token in `data/` can still read your mail: keep it,
  `.env` and backups private.
- **The model vendor sees what it is sent**: job text and matched experience items (see the privacy
  section of the README).
