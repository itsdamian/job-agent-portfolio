"""File storage behind a key/bytes interface (plan D14).

Callers address files by POSIX-style relative keys such as ``alerts/<id>.eml`` and never see
host paths, so the local-directory implementation can later be swapped for GCS or S3.
"""

import os
import tempfile
from abc import ABC, abstractmethod
from pathlib import Path

from jobagent.settings import Settings

# Temporary files created during atomic writes; never valid keys and never listed.
_TMP_PREFIX = ".jobagent-tmp-"


class FileStoreError(Exception):
    """Base class for file store errors."""


class InvalidKeyError(FileStoreError, ValueError):
    """The key is not a safe, canonical relative POSIX path."""


class KeyNotFoundError(FileStoreError, LookupError):
    """No file is stored under the key."""


def validate_key(key: str) -> str:
    """Return ``key`` if it is a canonical relative POSIX path, else raise InvalidKeyError.

    Rejected: empty keys, NUL, backslashes, absolute paths, ``.``/``..`` and empty segments
    (``a//b``, trailing ``/``), and names reserved for temporary files.
    """
    if not isinstance(key, str) or not key:
        raise InvalidKeyError("key must be a non-empty string")
    if "\x00" in key:
        raise InvalidKeyError("key must not contain NUL")
    if "\\" in key:
        raise InvalidKeyError(f"key must use '/' separators, not backslashes: {key!r}")
    if key.startswith("/"):
        raise InvalidKeyError(f"key must be relative: {key!r}")
    for segment in key.split("/"):
        if segment in ("", ".", ".."):
            raise InvalidKeyError(f"key has an empty, '.' or '..' segment: {key!r}")
        if segment.startswith(_TMP_PREFIX):
            raise InvalidKeyError(f"key uses a reserved name: {key!r}")
    return key


def validate_prefix(prefix: str) -> str:
    """A list prefix is a key, a key followed by '/', or empty (everything)."""
    if prefix == "":
        return prefix
    validate_key(prefix[:-1] if prefix.endswith("/") else prefix)
    return prefix


class FileStore(ABC):
    """Key/bytes storage. Keys are relative POSIX paths; see validate_key."""

    @abstractmethod
    def put(self, key: str, data: bytes) -> None:
        """Store ``data`` under ``key``, replacing any existing file atomically."""

    @abstractmethod
    def get(self, key: str) -> bytes:
        """Return the stored bytes; raise KeyNotFoundError if absent."""

    @abstractmethod
    def exists(self, key: str) -> bool:
        """Whether a file is stored under ``key``."""

    @abstractmethod
    def list(self, prefix: str = "") -> list[str]:
        """Sorted keys that start with ``prefix`` (plain string prefix, as in S3/GCS)."""

    @abstractmethod
    def delete(self, key: str) -> None:
        """Remove the file; raise KeyNotFoundError if absent."""


class LocalFileStore(FileStore):
    """Stores files under a root directory, refusing any path that resolves outside it."""

    def __init__(self, root: Path) -> None:
        root.mkdir(parents=True, exist_ok=True)
        self._root = root.resolve()

    def _path(self, key: str) -> Path:
        validate_key(key)
        path = self._root.joinpath(*key.split("/"))
        # resolve() follows symlinks in any existing component, so a link that points
        # outside the root is caught here.
        if not path.resolve().is_relative_to(self._root):
            raise InvalidKeyError(f"key escapes the store root: {key!r}")
        return path

    def put(self, key: str, data: bytes) -> None:
        if not isinstance(data, bytes | bytearray | memoryview):
            raise TypeError("data must be bytes")
        path = self._path(key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Re-check after creating directories: a component may have been a symlink.
            self._path(key)
            fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=_TMP_PREFIX)
        except (NotADirectoryError, FileExistsError) as exc:
            raise FileStoreError(f"a file is in the way of key {key!r}") from exc
        try:
            with os.fdopen(fd, "wb") as tmp:
                tmp.write(data)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp_name, path)
        except IsADirectoryError as exc:
            raise FileStoreError(f"key {key!r} is a directory of other keys") from exc
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)

    def get(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise KeyNotFoundError(key)
        return path.read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def list(self, prefix: str = "") -> list[str]:
        validate_prefix(prefix)
        keys = []
        for dirpath, dirnames, filenames in os.walk(self._root, followlinks=False):
            directory = Path(dirpath)
            # Symlinked directories are not descended into (followlinks=False); symlinked
            # files are listed only if they resolve inside the root.
            dirnames[:] = [d for d in dirnames if not d.startswith(_TMP_PREFIX)]
            for name in filenames:
                if name.startswith(_TMP_PREFIX):
                    continue
                path = directory / name
                if not path.resolve().is_relative_to(self._root) or not path.is_file():
                    continue
                key = path.relative_to(self._root).as_posix()
                if key.startswith(prefix):
                    keys.append(key)
        return sorted(keys)

    def delete(self, key: str) -> None:
        path = self._path(key)
        if not path.is_file():
            raise KeyNotFoundError(key)
        path.unlink()
        # Object stores have no directories; drop the ones this delete left empty.
        parent = path.parent
        while parent != self._root:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent


def file_store_from_settings(settings: Settings) -> FileStore:
    """The configured store. Only the local directory exists in v1 (GCS/S3 come at deploy)."""
    return LocalFileStore(settings.data_dir)
