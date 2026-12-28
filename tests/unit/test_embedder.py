"""Embedder client against a local stub HTTP server (no network beyond loopback)."""

import json
import math
import socket
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jobagent.retrieval.embedder import (
    DEFAULT_INFO,
    EmbedderConfigError,
    EmbedderConnectionError,
    EmbedderError,
    EmbedderRequestError,
    EmbedderResponseError,
    EmbedderServerError,
    EmbedderTimeoutError,
    FakeEmbedder,
    HttpEmbedder,
    embedder_from_settings,
)
from jobagent.settings import Settings

SECRET_TEXT = "private experience text"


EMBEDDING_DIM = DEFAULT_INFO.dim


def unit(i: int, dim: int = EMBEDDING_DIM) -> list[float]:
    vector = [0.0] * dim
    vector[i % dim] = 1.0
    return vector


@dataclass
class Stub:
    """Behaviour of the stub server; ``respond`` maps request texts to (status, body)."""

    respond: Callable[[list[str]], tuple[int, object]]
    delay: float = 0.0
    requests: list[dict] = field(default_factory=list)
    url: str = ""


def ok(texts: list[str]) -> tuple[int, object]:
    return 200, {
        "model": "stub",
        "dim": EMBEDDING_DIM,
        "embeddings": [unit(i) for i in range(len(texts))],
    }


@pytest.fixture
def stub() -> Iterator[Stub]:
    state = Stub(respond=ok)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length))
            state.requests.append({"path": self.path, "body": body})
            if state.delay:
                time.sleep(state.delay)
            status, payload = state.respond(body["texts"])
            data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except OSError:
                pass  # client gave up (timeout test)

        def log_message(self, *args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    state.url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()


# --- happy path ----------------------------------------------------------------------------


def test_posts_texts_to_embed_endpoint_and_returns_vectors(stub):
    vectors = HttpEmbedder(stub.url).embed(["Kafka", "非同步佇列"])

    assert stub.requests == [
        {"path": "/embed", "body": {"texts": ["Kafka", "非同步佇列"], "kind": "document"}}
    ]
    assert vectors == [unit(0), unit(1)]
    assert all(len(v) == EMBEDDING_DIM for v in vectors)


def test_base_url_with_trailing_slash(stub):
    HttpEmbedder(stub.url + "/").embed(["a"])

    assert stub.requests[0]["path"] == "/embed"


def test_splits_into_batches_and_keeps_order(stub):
    stub.respond = lambda texts: (
        200,
        {"dim": EMBEDDING_DIM, "embeddings": [unit(int(t)) for t in texts]},
    )
    texts = [str(i) for i in range(7)]

    vectors = HttpEmbedder(stub.url, batch_size=3).embed(texts)

    assert [r["body"]["texts"] for r in stub.requests] == [["0", "1", "2"], ["3", "4", "5"], ["6"]]
    assert vectors == [unit(i) for i in range(7)]


def test_batch_size_boundary_is_one_request(stub):
    HttpEmbedder(stub.url, batch_size=3).embed(["a", "b", "c"])

    assert len(stub.requests) == 1


def test_empty_input_makes_no_request(stub):
    assert HttpEmbedder(stub.url).embed([]) == []
    assert stub.requests == []


@pytest.mark.parametrize("texts", [[""], ["ok", "   "], ["\n\t"]])
def test_blank_text_rejected_before_any_request(stub, texts):
    with pytest.raises(ValueError, match="empty or whitespace"):
        HttpEmbedder(stub.url).embed(texts)
    assert stub.requests == []


def test_single_string_is_rejected(stub):
    with pytest.raises(TypeError):
        HttpEmbedder(stub.url).embed("Kafka")  # type: ignore[arg-type]


def test_invalid_batch_size():
    with pytest.raises(ValueError):
        HttpEmbedder("http://embedder:8000", batch_size=0)


# --- errors --------------------------------------------------------------------------------


def test_timeout_raises_timeout_error(stub):
    stub.delay = 0.5

    with pytest.raises(EmbedderTimeoutError, match="0.2s"):
        HttpEmbedder(stub.url, timeout=0.2).embed([SECRET_TEXT])


@pytest.mark.parametrize("status", [500, 502, 503])
def test_5xx_raises_server_error_with_status(stub, status):
    stub.respond = lambda texts: (status, {"detail": "model is not loaded yet"})

    with pytest.raises(EmbedderServerError) as exc_info:
        HttpEmbedder(stub.url).embed([SECRET_TEXT])

    assert exc_info.value.status_code == status
    assert str(exc_info.value) == f"embedder returned {status}: model is not loaded yet"


def test_5xx_with_non_json_body(stub):
    stub.respond = lambda texts: (500, b"<html>Internal Server Error</html>")

    with pytest.raises(EmbedderServerError, match="Internal Server Error"):
        HttpEmbedder(stub.url).embed(["a"])


def test_4xx_raises_request_error_with_detail(stub):
    stub.respond = lambda texts: (422, {"detail": "at most 64 texts per request"})

    with pytest.raises(EmbedderRequestError) as exc_info:
        HttpEmbedder(stub.url).embed(["a"])

    assert exc_info.value.status_code == 422
    assert "at most 64 texts per request" in str(exc_info.value)


def test_long_error_detail_is_truncated(stub):
    stub.respond = lambda texts: (500, {"detail": "x" * 5000})

    with pytest.raises(EmbedderServerError) as exc_info:
        HttpEmbedder(stub.url).embed(["a"])

    assert len(str(exc_info.value)) < 300


def test_connection_refused_raises_connection_error():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    # The port was just released and nothing listens on it.

    with pytest.raises(EmbedderConnectionError):
        HttpEmbedder(f"http://127.0.0.1:{port}", timeout=2).embed(["a"])


def test_wrong_dimension_raises_response_error(stub):
    stub.respond = lambda texts: (
        200,
        {"dim": EMBEDDING_DIM, "embeddings": [unit(0, dim=768) for _ in texts]},
    )

    with pytest.raises(EmbedderResponseError, match="768 dimensions, expected 1024"):
        HttpEmbedder(stub.url).embed(["a"])


@pytest.mark.parametrize("returned", [0, 1, 3])
def test_count_mismatch_raises_response_error(stub, returned):
    stub.respond = lambda texts: (200, {"embeddings": [unit(i) for i in range(returned)]})

    with pytest.raises(EmbedderResponseError, match=f"{returned} vectors for 2 texts"):
        HttpEmbedder(stub.url).embed(["a", "b"])


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        {"vectors": []},
        {"embeddings": "nope"},
        {"embeddings": [["a"] * EMBEDDING_DIM]},
        {"embeddings": [[True] * EMBEDDING_DIM]},
        {"embeddings": [None]},
        [1, 2, 3],
    ],
    ids=["not_json", "missing_key", "not_list", "strings", "bools", "null", "top_level_list"],
)
def test_malformed_response_raises_response_error(stub, body):
    stub.respond = lambda texts: (200, body)

    with pytest.raises(EmbedderResponseError):
        HttpEmbedder(stub.url).embed(["a"])


@pytest.mark.parametrize(
    "vector",
    [[0.5] * EMBEDDING_DIM, [0.0] * EMBEDDING_DIM],
    ids=["norm_too_large", "zero"],
)
def test_unnormalised_vector_raises_response_error(stub, vector):
    stub.respond = lambda texts: (200, {"dim": EMBEDDING_DIM, "embeddings": [vector]})

    with pytest.raises(EmbedderResponseError, match="not L2-normalised"):
        HttpEmbedder(stub.url).embed(["a"])


def test_nan_vector_raises_response_error(stub):
    stub.respond = lambda texts: (
        200,
        b'{"embeddings": [[NaN' + b", 0" * (EMBEDDING_DIM - 1) + b"]]}",
    )

    with pytest.raises(EmbedderResponseError):
        HttpEmbedder(stub.url).embed(["a"])


def test_error_in_later_batch_is_raised(stub):
    calls = []

    def second_fails(texts):
        calls.append(texts)
        return (503, {"detail": "loading"}) if len(calls) == 2 else ok(texts)

    stub.respond = second_fails

    with pytest.raises(EmbedderServerError):
        HttpEmbedder(stub.url, batch_size=1).embed(["a", "b", "c"])
    assert len(calls) == 2


def test_errors_never_include_input_texts(stub):
    failures = [
        lambda texts: (500, {"detail": "boom"}),
        lambda texts: (422, {"detail": "bad"}),
        lambda texts: (200, {"embeddings": []}),
    ]
    for respond in failures:
        stub.respond = respond
        with pytest.raises(EmbedderError) as exc_info:
            HttpEmbedder(stub.url).embed([SECRET_TEXT])
        assert SECRET_TEXT not in str(exc_info.value)


def test_all_errors_share_a_base_class():
    for error in (
        EmbedderConfigError,
        EmbedderConnectionError,
        EmbedderTimeoutError,
        EmbedderServerError,
        EmbedderRequestError,
        EmbedderResponseError,
    ):
        assert issubclass(error, EmbedderError)


# --- FakeEmbedder --------------------------------------------------------------------------


def test_fake_is_deterministic_across_instances_and_calls():
    a = FakeEmbedder().embed(["Kafka", "非同步佇列"])
    b = FakeEmbedder().embed(["非同步佇列", "Kafka"])

    assert a[0] == b[1] and a[1] == b[0]
    assert FakeEmbedder().embed(["Kafka"]) == FakeEmbedder().embed(["Kafka"])


def test_fake_known_value_is_stable_across_runs():
    # Pinned values: a change to the seeding scheme would silently reshuffle test fixtures.
    first = FakeEmbedder().embed(["Kafka"])[0][:3]

    assert first == pytest.approx([-0.023391875887, 0.04407762273, 0.008609413192], abs=1e-12)


def test_fake_vectors_are_normalised_with_the_right_dimension():
    for vector in FakeEmbedder().embed(["a", "Kafka", "一段比較長的中文句子"]):
        assert len(vector) == EMBEDDING_DIM
        assert math.isclose(math.fsum(v * v for v in vector), 1.0, rel_tol=1e-9)


def test_fake_different_texts_give_dissimilar_vectors():
    texts = ["Kafka", "kafka", "Kafka ", "FastAPI", "非同步佇列", "a", "b"]
    vectors = FakeEmbedder().embed(texts)

    for i in range(len(vectors)):
        for j in range(i + 1, len(vectors)):
            cosine = math.fsum(x * y for x, y in zip(vectors[i], vectors[j], strict=True))
            assert abs(cosine) < 0.2, (texts[i], texts[j], cosine)


def test_fake_records_calls_and_validates_input():
    fake = FakeEmbedder()
    fake.embed(["a", "b"])
    fake.embed([])

    assert fake.calls == [["a", "b"]]
    with pytest.raises(ValueError):
        fake.embed([" "])


def test_fake_custom_dimension():
    assert len(FakeEmbedder(dim=8).embed(["a"])[0]) == 8


# --- configuration -------------------------------------------------------------------------


def test_from_settings_requires_url():
    settings = Settings(database_url="postgresql://u:p@db/x")

    with pytest.raises(EmbedderConfigError, match="JOBAGENT_EMBEDDER_URL is not set"):
        embedder_from_settings(settings)


def test_from_settings_uses_url_timeout_and_batch_size(stub):
    settings = Settings(
        database_url="postgresql://u:p@db/x",
        embedder_url=stub.url,
        embedder_timeout=5,
        embedder_batch_size=2,
    )

    embedder = embedder_from_settings(settings)
    embedder.embed(["a", "b", "c"])

    assert isinstance(embedder, HttpEmbedder)
    assert [len(r["body"]["texts"]) for r in stub.requests] == [2, 1]


def test_validation_error_detail_keeps_only_loc_and_msg(stub):
    # FastAPI's default 422 body echoes the submitted text in "input" (and "ctx").
    stub.respond = lambda texts: (
        422,
        {
            "detail": [
                {
                    "type": "string_too_long",
                    "loc": ["body", "texts", 0],
                    "msg": "String should have at most 8000 characters",
                    "input": texts[0],
                    "ctx": {"max_length": 8000, "echo": texts[0]},
                    "url": "https://errors.pydantic.dev/2/v/string_too_long",
                }
            ]
        },
    )

    with pytest.raises(EmbedderRequestError) as exc_info:
        HttpEmbedder(stub.url).embed([SECRET_TEXT])

    message = str(exc_info.value)
    assert SECRET_TEXT not in message
    assert message == (
        "embedder rejected the request (422): "
        "body.texts.0: String should have at most 8000 characters"
    )


@pytest.mark.parametrize(
    "body",
    [
        {"detail": {"input": SECRET_TEXT}},
        {"error": SECRET_TEXT},
        [SECRET_TEXT],
        {"detail": [SECRET_TEXT, {"input": SECRET_TEXT}]},
        {"detail": [{"loc": [{"x": SECRET_TEXT}], "msg": {"text": SECRET_TEXT}}]},
    ],
    ids=["detail_dict", "no_detail_key", "top_level_list", "list_of_odd_items", "odd_fields"],
)
def test_unexpected_detail_shapes_are_not_echoed(stub, body):
    stub.respond = lambda texts: (500, body)

    with pytest.raises(EmbedderServerError) as exc_info:
        HttpEmbedder(stub.url).embed(["a"])

    assert SECRET_TEXT not in str(exc_info.value)
    assert str(exc_info.value).endswith("no detail")


@pytest.mark.parametrize("bad", ["\ud800", "ok \udfff tail", "\udc80" + SECRET_TEXT])
def test_lone_surrogate_rejected_before_request_without_echo(stub, bad):
    with pytest.raises(ValueError) as exc_info:
        HttpEmbedder(stub.url).embed(["fine", bad])

    assert str(exc_info.value) == "texts[1] is not valid Unicode text"
    assert SECRET_TEXT not in str(exc_info.value)
    assert exc_info.value.__cause__ is None
    assert stub.requests == []


def test_fake_rejects_lone_surrogate_too():
    with pytest.raises(ValueError, match="not valid Unicode"):
        FakeEmbedder().embed(["\ud800"])


def test_a_query_is_sent_as_a_query_and_documents_as_documents(stub):
    embedder = HttpEmbedder(stub.url)
    embedder.embed(["a"])
    embedder.embed_query("b")

    assert [r["body"]["kind"] for r in stub.requests] == ["document", "query"]
