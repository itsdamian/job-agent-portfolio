"""Text embeddings behind one interface (plan D3, alternative 4).

``HttpEmbedder`` calls the shared embedder service (``POST /embed``); ``FakeEmbedder`` is a
deterministic stand-in for tests. Both return L2-normalised vectors. Which model made them, and
their dimension, is ``info()``; stored vectors may only be compared when it matches.

Error messages never include the input texts: they can be private experience data.
"""

import hashlib
import math
import random
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, replace

import httpx

from jobagent.settings import Settings

_NORM_TOLERANCE = 1e-3
_MAX_DETAIL = 200
_INFO_TIMEOUT = 10.0


@dataclass(frozen=True)
class EmbeddingInfo:
    """Everything that decides whether two stored vectors are comparable."""

    model: str
    revision: str
    dim: int
    passage_prefix: str = ""


# What the default compose stack runs, and what migration 0012 records for existing vectors.
DEFAULT_INFO = EmbeddingInfo("BAAI/bge-m3", "5617a9f61b028005a4858fdac845db406aefb181", 1024)


class EmbedderError(Exception):
    """Base class for embedding failures."""


class EmbedderConfigError(EmbedderError):
    """The embedder is not configured (e.g. JOBAGENT_EMBEDDER_URL is unset)."""


class EmbedderConnectionError(EmbedderError):
    """The service could not be reached."""


class EmbedderTimeoutError(EmbedderError):
    """The service did not answer within the timeout."""


class EmbedderServerError(EmbedderError):
    """The service answered with a 5xx status (503 while the model is still loading)."""

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class EmbedderRequestError(EmbedderError):
    """The service rejected the request (4xx), e.g. a batch larger than it allows."""

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class EmbedderResponseError(EmbedderError):
    """The response is unusable: malformed, wrong count, wrong dimension or not normalised."""


def _check_texts(texts: Sequence[str]) -> list[str]:
    if isinstance(texts, str):
        raise TypeError("texts must be a sequence of strings, not a single string")
    items = list(texts)
    for i, text in enumerate(items):
        if not isinstance(text, str):
            raise TypeError(f"texts[{i}] is not a string")
        if not text.strip():
            raise ValueError(f"texts[{i}] is empty or whitespace only")
        try:
            text.encode("utf-8")
        except UnicodeEncodeError:
            # e.g. a lone surrogate such as "\ud800"; the message must not echo the text.
            raise ValueError(f"texts[{i}] is not valid Unicode text") from None
    return items


class Embedder(ABC):
    """Maps texts to L2-normalised vectors, one per text, in order."""

    @abstractmethod
    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed documents. An empty sequence returns an empty list without any call."""

    def embed_query(self, text: str) -> list[float]:
        """Embed a search query (some models treat queries and documents differently)."""
        [vector] = self.embed([text])
        return vector

    def info(self) -> EmbeddingInfo:
        """Which model produces the vectors."""
        return DEFAULT_INFO


class FakeEmbedder(Embedder):
    """Deterministic embeddings for tests: the same text always maps to the same vector.

    Each vector is seeded from the SHA-256 of the text, so results are stable across runs
    and machines; different texts give unrelated (nearly orthogonal) vectors. It carries no
    semantic similarity.
    """

    def __init__(self, dim: int = DEFAULT_INFO.dim) -> None:
        self.dim = dim
        self.calls: list[list[str]] = []

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        items = _check_texts(texts)
        if items:
            self.calls.append(items)
        return [self._vector(text) for text in items]

    def info(self) -> EmbeddingInfo:
        return replace(DEFAULT_INFO, dim=self.dim)

    def _vector(self, text: str) -> list[float]:
        seed = int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big")
        rng = random.Random(seed)
        values = [rng.gauss(0.0, 1.0) for _ in range(self.dim)]
        norm = math.sqrt(math.fsum(v * v for v in values))
        return [v / norm for v in values]


class HttpEmbedder(Embedder):
    """Client for the embedder service; splits input into batches of ``batch_size``."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 180.0,
        batch_size: int = 16,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be at least 1")
        self._url = base_url.rstrip("/") + "/embed"
        self._health_url = base_url.rstrip("/") + "/healthz"
        self._timeout = timeout
        self._batch_size = batch_size
        self._transport = transport

    def info(self) -> EmbeddingInfo:
        try:
            with httpx.Client(timeout=_INFO_TIMEOUT, transport=self._transport) as client:
                response = client.get(self._health_url)
        except httpx.TimeoutException:
            raise EmbedderTimeoutError("embedder did not answer the health check") from None
        except httpx.TransportError as exc:
            raise EmbedderConnectionError(
                f"cannot reach the embedder: {type(exc).__name__}"
            ) from None
        if response.status_code != 200:
            raise EmbedderServerError(
                f"embedder is not ready ({response.status_code})", response.status_code
            )
        try:
            body = response.json()
            info = EmbeddingInfo(
                body["model"], body["revision"], body["dim"], body["passage_prefix"]
            )
        except (ValueError, KeyError, TypeError):
            raise EmbedderResponseError(
                "the embedder does not report model, revision and dim; rebuild its image"
            ) from None
        if (
            not all(isinstance(v, str) for v in (info.model, info.revision, info.passage_prefix))
            or type(info.dim) is not int
            or info.dim < 1
        ):
            raise EmbedderResponseError("embedder health check has unusable values")
        return info

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return self._embed(texts, "document")

    def embed_query(self, text: str) -> list[float]:
        [vector] = self._embed([text], "query")
        return vector

    def _embed(self, texts: Sequence[str], kind: str) -> list[list[float]]:
        items = _check_texts(texts)
        if not items:
            return []
        vectors: list[list[float]] = []
        with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
            for start in range(0, len(items), self._batch_size):
                batch = items[start : start + self._batch_size]
                vectors.extend(self._embed_batch(client, batch, kind))
        return vectors

    def _embed_batch(self, client: httpx.Client, batch: list[str], kind: str) -> list[list[float]]:
        try:
            response = client.post(self._url, json={"texts": batch, "kind": kind})
        except httpx.TimeoutException:
            raise EmbedderTimeoutError(
                f"embedder did not answer within {self._timeout:g}s"
            ) from None
        except httpx.TransportError as exc:
            raise EmbedderConnectionError(
                f"cannot reach the embedder: {type(exc).__name__}"
            ) from None

        status = response.status_code
        if status >= 500:
            raise EmbedderServerError(
                f"embedder returned {status}: {_detail(response)}", status_code=status
            )
        if status >= 400:
            raise EmbedderRequestError(
                f"embedder rejected the request ({status}): {_detail(response)}",
                status_code=status,
            )
        return _parse_vectors(response, expected=len(batch))


def _detail(response: httpx.Response) -> str:
    """The server's error detail, keeping only fields that cannot echo the input texts.

    FastAPI validation errors are a list of objects whose ``input`` (and ``ctx``) can hold
    the submitted text, so only ``loc`` and ``msg`` survive. Other JSON shapes are dropped.
    """
    try:
        body = response.json()
    except ValueError:
        return _clip(response.text)
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, str):
        return _clip(detail)
    if isinstance(detail, list):
        parts = []
        for item in detail:
            if not isinstance(item, dict):
                continue
            loc = ".".join(str(p) for p in item.get("loc", []) if isinstance(p, str | int))
            msg = item.get("msg")
            if isinstance(msg, str):
                parts.append(f"{loc}: {msg}" if loc else msg)
        return _clip("; ".join(parts))
    return "no detail"


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text[:_MAX_DETAIL] or "no detail"


def _parse_vectors(response: httpx.Response, *, expected: int) -> list[list[float]]:
    try:
        body = response.json()
        embeddings = body["embeddings"]
    except (ValueError, KeyError, TypeError):
        raise EmbedderResponseError("embedder response has no 'embeddings' list") from None
    if not isinstance(embeddings, list):
        raise EmbedderResponseError("embedder response 'embeddings' is not a list")
    if len(embeddings) != expected:
        raise EmbedderResponseError(
            f"embedder returned {len(embeddings)} vectors for {expected} texts"
        )
    dim = body.get("dim")
    if type(dim) is not int or dim < 1:
        raise EmbedderResponseError("embedder response has no 'dim'")
    vectors = []
    for i, raw in enumerate(embeddings):
        if not isinstance(raw, list) or not all(
            isinstance(v, int | float) and not isinstance(v, bool) for v in raw
        ):
            raise EmbedderResponseError(f"embedding {i} is not a list of numbers")
        if len(raw) != dim:
            raise EmbedderResponseError(f"embedding {i} has {len(raw)} dimensions, expected {dim}")
        vector = [float(v) for v in raw]
        norm = math.sqrt(math.fsum(v * v for v in vector))
        if not math.isfinite(norm) or abs(norm - 1.0) > _NORM_TOLERANCE:
            raise EmbedderResponseError(f"embedding {i} is not L2-normalised")
        vectors.append(vector)
    return vectors


def embedder_from_settings(settings: Settings) -> Embedder:
    """The HTTP embedder configured by JOBAGENT_EMBEDDER_URL (no localhost default)."""
    if settings.embedder_url is None:
        raise EmbedderConfigError(
            "JOBAGENT_EMBEDDER_URL is not set (e.g. http://embedder:8000 inside compose)"
        )
    return HttpEmbedder(
        settings.embedder_url,
        timeout=settings.embedder_timeout,
        batch_size=settings.embedder_batch_size,
    )
