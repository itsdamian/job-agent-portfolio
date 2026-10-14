"""Use cases around the Gmail connection: first-time authorisation and building the client."""

from jobagent.ingest.gmail import (
    GmailClient,
    GmailConfigError,
    GmailError,
    build_service,
    load_credentials,
    run_auth_flow,
)
from jobagent.settings import GmailSettings
from jobagent.storage.files import LocalFileStore


def authorize(settings: GmailSettings) -> None:
    """Run the browser OAuth flow (gmail.readonly) and store the token in the data directory.

    Done once on the host; a cloud host receives the token as JOBAGENT_GMAIL_TOKEN_JSON.
    """
    if settings.gmail_client_secret_file is None:
        raise GmailConfigError(
            "JOBAGENT_GMAIL_CLIENT_SECRET_FILE is not set; point it at the desktop-app OAuth "
            "client JSON downloaded from Google Cloud"
        )
    run_auth_flow(str(settings.gmail_client_secret_file), LocalFileStore(settings.data_dir))


def build_gmail_client(settings: GmailSettings) -> GmailClient:
    """A client for the configured label and window. Raises GmailAuthError without a token."""
    token = settings.gmail_token_json
    credentials = load_credentials(
        token_json=token.get_secret_value() if token else None,
        store=LocalFileStore(settings.data_dir),
    )
    return GmailClient(
        build_service(credentials),
        label=settings.gmail_label,
        newer_than_days=settings.gmail_newer_than_days,
        allowed_domains=settings.gmail_sender_domains,
        require_dkim=settings.gmail_require_dkim,
    )


__all__ = ["GmailError", "authorize", "build_gmail_client"]
