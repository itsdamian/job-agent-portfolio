"""Where alert emails come from, as far as the import cares (Gmail in production)."""

from collections.abc import Collection, Sequence
from typing import Protocol

from jobagent.ingest.gmail import FetchResult


class MailSource(Protocol):
    def list_message_ids(self) -> list[str]: ...

    def fetch_ids(self, ids: Sequence[str], *, skip: Collection[str] = ()) -> FetchResult: ...
