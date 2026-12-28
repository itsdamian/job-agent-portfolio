"""BGE-M3 embedding service (plan alternative 4, D3, R5).

One process loads the model once; api, worker and mcp call it over HTTP.

- ``POST /embed`` with ``{"texts": [...], "kind": "document"|"query"}`` returns one
  L2-normalised vector per text, in input order. The configured prefix for ``kind`` (some model
  families, e.g. e5, need one) is added here, so clients never deal with prefixes.
- The dimension is read from the loaded model, never configured. ``GET /healthz`` reports it
  with the model, revision and passage prefix: what stored vectors must have been made with.
- ``GET /healthz`` returns 200 only after the model has loaded (503 while loading, 500 if
  loading failed), so compose's healthcheck gates dependents on a usable model.
- After a failed load, ``/embed`` also returns 500 (not 503) so clients do not retry; error
  bodies name only the exception type, never its message.
- 422 bodies carry only ``loc`` and ``msg`` per error, never the submitted input.

Input rules (422 on violation): 1..max_batch texts; every text non-blank after stripping
whitespace and at most ``max_chars`` characters. Texts longer than the model's
``max_seq_length`` tokens are truncated by the tokenizer.

The model is loaded through an injectable loader, so the API layer is tested with a fake
model and sentence-transformers / torch are only imported inside the real loader.

Run: ``uvicorn --factory jobagent.embedder_service.app:create_app``.
"""

import logging
import math
import threading
from collections.abc import Callable, Sequence
from contextlib import asynccontextmanager
from typing import Literal, Protocol

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

log = logging.getLogger("jobagent.embedder")


class EmbedderSettings(BaseSettings):
    """Embedder-only settings; deliberately independent of the app Settings (no database)."""

    model_config = SettingsConfigDict(env_prefix="JOBAGENT_EMBEDDER_", extra="ignore")

    model: str = "BAAI/bge-m3"
    # Pinned Hugging Face commit so the vectors are reproducible across re-downloads.
    model_revision: str = "5617a9f61b028005a4858fdac845db406aefb181"
    # Token cap per text (BGE-M3 supports 8192); bounds memory and latency on CPU.
    max_seq_length: int = Field(default=1024, ge=16, le=8192)
    max_batch: int = Field(default=64, ge=1)
    max_chars: int = Field(default=8000, ge=1)
    query_prefix: str = ""
    passage_prefix: str = ""


class EncoderModel(Protocol):
    def encode(self, texts: list[str]) -> Sequence[Sequence[float]]: ...


ModelLoader = Callable[[EmbedderSettings], EncoderModel]


class _SentenceTransformerModel:
    def __init__(self, settings: EmbedderSettings) -> None:
        from sentence_transformers import SentenceTransformer  # heavy; embedder image only

        self._model = SentenceTransformer(
            settings.model, revision=settings.model_revision, device="cpu"
        )
        # never above what the model itself takes (e5-small: 512 tokens), or long texts crash it
        own = self._model.max_seq_length
        self._model.max_seq_length = min(settings.max_seq_length, own or settings.max_seq_length)

    def encode(self, texts: list[str]) -> Sequence[Sequence[float]]:
        return self._model.encode(texts, normalize_embeddings=True, convert_to_numpy=True).tolist()


def load_sentence_transformer(settings: EmbedderSettings) -> EncoderModel:
    return _SentenceTransformerModel(settings)


class EmbedRequest(BaseModel):
    texts: list[str]
    kind: Literal["document", "query"] = "document"


class EmbedResponse(BaseModel):
    model: str
    dim: int
    embeddings: list[list[float]]


class _ModelState:
    def __init__(self) -> None:
        self.model: EncoderModel | None = None
        self.error: str | None = None
        self.dim = 0  # set together with model
        self.lock = threading.Lock()  # one encode at a time bounds peak memory


def _l2_normalise(vector: Sequence[float]) -> list[float]:
    values = [float(v) for v in vector]
    norm = math.sqrt(math.fsum(v * v for v in values))
    if not math.isfinite(norm) or norm == 0.0:
        raise ValueError("model returned a zero or non-finite vector")
    return [v / norm for v in values]


def _validate(texts: list[str], settings: EmbedderSettings) -> None:
    if not texts:
        raise HTTPException(422, "texts must contain at least one string")
    if len(texts) > settings.max_batch:
        raise HTTPException(422, f"at most {settings.max_batch} texts per request")
    for i, text in enumerate(texts):
        if not text.strip():
            raise HTTPException(422, f"texts[{i}] is empty or whitespace only")
        if len(text) > settings.max_chars:
            raise HTTPException(422, f"texts[{i}] exceeds {settings.max_chars} characters")


def create_app(
    settings: EmbedderSettings | None = None,
    loader: ModelLoader = load_sentence_transformer,
) -> FastAPI:
    settings = settings or EmbedderSettings()
    state = _ModelState()

    def _load() -> None:
        try:
            log.info("loading %s@%s", settings.model, settings.model_revision)
            model = loader(settings)
            state.dim = len(model.encode(["dimension probe"])[0])
            if state.dim < 1:
                raise ValueError("model returned an empty vector")
            state.model = model
            log.info("model ready (%d dimensions)", state.dim)
        except Exception as exc:  # surfaced through /healthz
            # Full traceback goes to the container log only; clients get the exception type,
            # never its message (which can carry cache paths, URLs or tokens).
            log.exception("model load failed")
            state.error = f"model load failed ({type(exc).__name__}); see embedder logs"

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        # Load in the background so the server answers /healthz (503) while downloading.
        threading.Thread(target=_load, name="model-loader", daemon=True).start()
        yield

    app = FastAPI(title="jobagent embedder", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # FastAPI's default 422 echoes the offending input (`input`, `ctx`, `url`); keep only
        # where and what, so request bodies never come back in error responses or logs.
        detail = [{"loc": list(e.get("loc", ())), "msg": e.get("msg", "")} for e in exc.errors()]
        return JSONResponse({"detail": detail}, status_code=422)

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        if state.error is not None:
            return JSONResponse({"status": "error", "detail": state.error}, status_code=500)
        if state.model is None:
            return JSONResponse({"status": "loading"}, status_code=503)
        return JSONResponse(
            {
                "status": "ok",
                "model": settings.model,
                "revision": settings.model_revision,
                "dim": state.dim,
                "passage_prefix": settings.passage_prefix,
            }
        )

    @app.post("/embed")
    def embed(request: EmbedRequest) -> EmbedResponse:
        _validate(request.texts, settings)
        if state.error is not None:
            # Permanent until restart: 500 so clients stop retrying (503 means "try again").
            raise HTTPException(500, state.error)
        model = state.model
        if model is None:
            raise HTTPException(503, "model is not loaded yet")
        with state.lock:
            prefix = settings.query_prefix if request.kind == "query" else settings.passage_prefix
            raw = model.encode([prefix + t for t in request.texts])
        if len(raw) != len(request.texts):
            raise HTTPException(500, "model returned a different number of vectors")
        try:
            vectors = [_l2_normalise(v) for v in raw]
        except ValueError as exc:
            raise HTTPException(500, str(exc)) from None
        if any(len(v) != state.dim for v in vectors):
            raise HTTPException(500, f"model did not return {state.dim}-dim vectors")
        return EmbedResponse(model=settings.model, dim=state.dim, embeddings=vectors)

    return app
