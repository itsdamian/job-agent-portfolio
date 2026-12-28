# Gmail authorisation (read-only)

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

## Mail to import

Create a filter in Gmail that puts your LinkedIn and Indeed job-alert mail under the label
`job-alerts` (or set `JOBAGENT_GMAIL_LABEL`). Only mail under that label, from the allowed domains,
from the last few days and with a verified DKIM signature is downloaded.

While the OAuth consent screen stays in "Testing", Google expires the sign-in after about seven
days; publish the app (still only for yourself) or sign in again with `scripts/setup.sh --reauth`.
