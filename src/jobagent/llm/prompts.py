"""Version-controlled prompts and their identity for tracing (plan D2, spec section 7).

Prompts live in ``prompts/<name>.md`` and are loaded as plain text. Every load returns the
file name and its *git hash*: the blob id git itself assigns to the file's content
(``git hash-object``). It is computed from the bytes, so it needs no ``.git`` directory (the
container image has none), it is identical to the id in the repository for the committed
content, it does not change between commits that leave the file alone, and it changes with
any edit, committed or not. Line endings are normalised to LF first, as git does on commit.

Every system prompt ends with the untrusted-data notice (``DATA_NOTICE``), so a prompt can
never be used without declaring that instructions inside data blocks are to be ignored.
"""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from jobagent.llm.base import DATA_NOTICE
from jobagent.settings import LLMSettings

MAX_PROMPT_BYTES = 64 * 1024
_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")


class PromptError(Exception):
    """Base class for prompt loading errors. Messages name the prompt, never a host path."""


class PromptNotFoundError(PromptError, LookupError):
    """No prompt file with that name."""


class PromptFormatError(PromptError, ValueError):
    """The file is not usable as a prompt (name, size, encoding, empty)."""


def git_blob_hash(content: bytes) -> str:
    """The id git gives a file with this content: sha1 of ``blob <size>\\0<content>``."""
    return hashlib.sha1(b"blob %d\0" % len(content) + content).hexdigest()


@dataclass(frozen=True, slots=True)
class Prompt:
    name: str  # file name without the .md suffix, e.g. "parse_jd"
    file: str  # "parse_jd.md"
    text: str  # as written in the file
    git_hash: str  # blob id of the file content

    @property
    def system(self) -> str:
        """The system prompt: the file text plus the untrusted-data notice (once)."""
        if DATA_NOTICE in self.text:
            return self.text
        return f"{self.text.rstrip()}\n\n{DATA_NOTICE}"

    @property
    def trace_label(self) -> str:
        """``parse_jd.md@<git hash>``, what a trace span records."""
        return f"{self.file}@{self.git_hash}"


class PromptLibrary:
    def __init__(self, directory: Path) -> None:
        self._directory = directory

    def names(self) -> list[str]:
        """Names of all prompt files in the directory (sorted)."""
        if not self._directory.is_dir():
            raise PromptNotFoundError("the prompts directory does not exist")
        return sorted(
            path.stem
            for path in self._directory.glob("*.md")
            if _NAME.fullmatch(path.stem) and path.is_file()
        )

    def load(self, name: str) -> Prompt:
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise PromptFormatError("prompt names are lowercase letters, digits and _")
        path = self._directory / f"{name}.md"
        if path.is_symlink() or not path.is_file():
            raise PromptNotFoundError(f"no prompt named {name!r}")
        try:
            data = path.read_bytes()
        except OSError:
            raise PromptNotFoundError(f"prompt {name!r} cannot be read") from None
        if len(data) > MAX_PROMPT_BYTES:
            raise PromptFormatError(f"prompt {name!r} is larger than {MAX_PROMPT_BYTES} bytes")
        data = data.replace(b"\r\n", b"\n")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise PromptFormatError(f"prompt {name!r} is not UTF-8") from None
        if not text.strip():
            raise PromptFormatError(f"prompt {name!r} is empty")
        return Prompt(name, f"{name}.md", text, git_blob_hash(data))


def prompt_library(settings: LLMSettings) -> PromptLibrary:
    return PromptLibrary(settings.prompts_dir)
