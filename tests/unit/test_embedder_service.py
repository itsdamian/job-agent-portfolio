"""API-layer tests for the embedder service with a fake model (offline, no torch)."""

import math
import sys
import threading
import time
import types

import pytest
from fastapi.testclient import TestClient

from jobagent.embedder_service.app import (
    EmbedderSettings,
    create_app,
    load_sentence_transformer,
)

EMBEDDING_DIM = 1024


class FakeModel:
    """Deterministic, deliberately un-normalised vectors so the service must normalise."""

    def __init__(self, dim: int = EMBEDDING_DIM) -> None:
        self.dim = dim
        self.calls: list[list[str]] = []

    def encode(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(texts)
        return [[float(len(t) + i % 7 + 1) for i in range(self.dim)] for t in texts]


def _wait_ready(client: TestClient, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if client.get("/healthz").status_code != 503:
            return
        time.sleep(0.01)
    raise AssertionError("model never finished loading")


def _client(model=None, **settings) -> TestClient:
    fake = model or FakeModel()
    return TestClient(create_app(EmbedderSettings(**settings), loader=lambda _s: fake))


@pytest.fixture
def client():
    with _client() as c:
        _wait_ready(c)
        yield c


def test_healthz_is_503_until_model_loaded_then_200():
    release = threading.Event()

    def slow_loader(_settings):
        release.wait(5)
        return FakeModel()

    with TestClient(create_app(EmbedderSettings(), loader=slow_loader)) as c:
        assert c.get("/healthz").status_code == 503
        assert c.post("/embed", json={"texts": ["hi"]}).status_code == 503
        release.set()
        _wait_ready(c)
        resp = c.get("/healthz")
        assert resp.status_code == 200
        assert resp.json()["dim"] == EMBEDDING_DIM


SECRET_MESSAGE = "401 for https://huggingface.co/x?token=hf_SECRET at /models/hub/blobs/abc"


def _broken_loader(_settings):
    raise OSError(SECRET_MESSAGE)


def test_healthz_reports_load_failure_as_500_without_exception_message():
    with TestClient(create_app(EmbedderSettings(), loader=_broken_loader)) as c:
        _wait_ready(c)
        resp = c.get("/healthz")
        assert resp.status_code == 500
        assert "OSError" in resp.json()["detail"]
        assert "hf_SECRET" not in resp.text
        assert "/models" not in resp.text


def test_embed_after_load_failure_is_500_not_503():
    with TestClient(create_app(EmbedderSettings(), loader=_broken_loader)) as c:
        _wait_ready(c)
        resp = c.post("/embed", json={"texts": ["hello"]})
        assert resp.status_code == 500  # permanent: clients must not retry
        assert "model load failed (OSError)" in resp.json()["detail"]
        assert "hf_SECRET" not in resp.text
        assert "/models" not in resp.text


def test_embed_returns_normalised_1024_dim_vectors_in_order(client):
    texts = ["Kafka 非同步佇列", "FastAPI backend", "x"]
    resp = client.post("/embed", json={"texts": texts})
    assert resp.status_code == 200
    body = resp.json()
    assert body["dim"] == EMBEDDING_DIM
    assert len(body["embeddings"]) == len(texts)
    for vec in body["embeddings"]:
        assert len(vec) == EMBEDDING_DIM
        assert math.isclose(math.fsum(v * v for v in vec), 1.0, rel_tol=1e-9)
    # Different inputs keep their own vectors (order preserved).
    assert body["embeddings"][0] != body["embeddings"][2]


@pytest.mark.parametrize(
    "payload",
    [
        {"texts": []},
        {"texts": [""]},
        {"texts": ["ok", "   \n\t"]},
        {"texts": "not a list"},
        {"texts": [1, 2]},
        {},
    ],
)
def test_embed_rejects_invalid_input_with_422(client, payload):
    assert client.post("/embed", json=payload).status_code == 422


@pytest.mark.parametrize(
    "payload",
    [
        {"texts": ["ok", 12345, {"secret": "PRIVATE-BODY-VALUE"}]},
        {"other": "PRIVATE-BODY-VALUE"},
        "PRIVATE-BODY-VALUE",
    ],
)
def test_422_body_keeps_only_loc_and_msg(client, payload):
    resp = client.post("/embed", json=payload)
    assert resp.status_code == 422
    assert "PRIVATE-BODY-VALUE" not in resp.text
    assert "12345" not in resp.text
    errors = resp.json()["detail"]
    assert errors
    for err in errors:
        assert set(err) == {"loc", "msg"}
        assert isinstance(err["loc"], list)
        assert err["msg"]


def test_embed_enforces_batch_and_length_limits():
    with _client(max_batch=2, max_chars=5) as c:
        _wait_ready(c)
        assert c.post("/embed", json={"texts": ["a", "b"]}).status_code == 200
        assert c.post("/embed", json={"texts": ["a", "b", "c"]}).status_code == 422
        assert c.post("/embed", json={"texts": ["123456"]}).status_code == 422


def test_embed_fails_loudly_on_wrong_dimension():
    class Drifting(FakeModel):
        """1024 dimensions when probed at load, 768 afterwards."""

        def encode(self, texts):
            vectors = super().encode(texts)
            self.dim = 768
            return vectors

    with _client(model=Drifting()) as c:
        _wait_ready(c)
        resp = c.post("/embed", json={"texts": ["hello"]})
        assert resp.status_code == 500
        assert "1024" in resp.json()["detail"]


def test_embed_fails_loudly_on_zero_vector():
    class ZeroModel:
        def encode(self, texts):
            return [[0.0] * EMBEDDING_DIM for _ in texts]

    with _client(model=ZeroModel()) as c:
        _wait_ready(c)
        assert c.post("/embed", json={"texts": ["hello"]}).status_code == 500


def test_settings_read_from_env(monkeypatch):
    monkeypatch.setenv("JOBAGENT_EMBEDDER_MAX_BATCH", "8")
    monkeypatch.setenv("JOBAGENT_EMBEDDER_MODEL_REVISION", "abc123")
    s = EmbedderSettings()
    assert s.max_batch == 8
    assert s.model_revision == "abc123"


def test_api_layer_does_not_import_torch():
    with _client() as c:
        _wait_ready(c)
        c.post("/embed", json={"texts": ["hello"]})
    assert "torch" not in sys.modules
    assert "sentence_transformers" not in sys.modules


def test_healthz_reports_the_models_own_dimension_and_settings():
    settings = EmbedderSettings(
        model="some/small", model_revision="abc", passage_prefix="passage: "
    )
    with TestClient(create_app(settings, loader=lambda _s: FakeModel(dim=384))) as c:
        _wait_ready(c)
        assert c.get("/healthz").json() == {
            "status": "ok",
            "model": "some/small",
            "revision": "abc",
            "dim": 384,
            "passage_prefix": "passage: ",
        }


def test_the_prefix_for_the_kind_of_text_is_added_before_encoding():
    model = FakeModel()
    with _client(model=model, query_prefix="query: ", passage_prefix="passage: ") as c:
        _wait_ready(c)
        c.post("/embed", json={"texts": ["a"]})
        c.post("/embed", json={"texts": ["a"], "kind": "query"})
        assert c.post("/embed", json={"texts": ["a"], "kind": "other"}).status_code == 422

    assert model.calls[-2:] == [["passage: a"], ["query: a"]]


@pytest.mark.parametrize(("own", "expected"), [(512, 512), (8192, 1024), (None, 1024)])
def test_the_token_cap_never_exceeds_what_the_model_takes(monkeypatch, own, expected):
    class StubModel:
        def __init__(self, *_args, **_kwargs):
            self.max_seq_length = own

    monkeypatch.setitem(
        sys.modules, "sentence_transformers", types.SimpleNamespace(SentenceTransformer=StubModel)
    )

    loaded = load_sentence_transformer(EmbedderSettings())

    assert loaded._model.max_seq_length == expected
