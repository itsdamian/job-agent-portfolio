# Third-party notices

This project is MIT licensed. It depends on the software below, which keeps its own licence.
Versions are those of `uv.lock`, `frontend/package-lock.json` and the Dockerfiles; licences are what
each package declares. No dependency's source is copied into this repository.

## Things that ask for attention

- **psycopg, psycopg-binary, psycopg-pool** are LGPL-3.0-only. They are used as unmodified,
  replaceable Python packages; if you redistribute an image, keep their licence and let the
  recipient replace them.
- **certifi, tqdm, meteorjson** (and the build tool `lightningcss`, the test tool `axe-core`) include
  MPL-2.0 files, used unmodified.
- **Optional `observability` profile only:** the MinIO image is AGPL-3.0 and Redis 7.4 is
  RSALv2/SSPLv1. Nothing of theirs is linked into this project and the default stack does not start
  them; check their terms before you offer them to others.

## Bundled and downloaded assets

| asset | licence | where |
|---|---|---|
| Noto Sans TC (Noto CJK) | SIL OFL 1.1 | downloaded into the app image, licence file next to the fonts |
| jieba "big" dictionary | MIT (fxsjy/jieba) | `src/jobagent/retrieval/resources/` |
| English stop-word list | origin not recorded (a common list, as used by NLTK) | `src/jobagent/core/lexicon/` |
| `BAAI/bge-m3` | MIT | downloaded at run time |
| `intfloat/multilingual-e5-small` | MIT | downloaded at run time (light mode) |
| Typst CLI | Apache-2.0 | downloaded into the app image |
| uv | Apache-2.0 OR MIT | copied into the app and embedder images |

## Container images

| image | licence of its main software |
|---|---|
| `python` (slim) | PSF-2.0, on Debian packages with their own licences |
| `pgvector/pgvector` (PostgreSQL 17) | PostgreSQL License |
| `nginxinc/nginx-unprivileged` | BSD-2-Clause (nginx), Apache-2.0 (image scripts) |
| `node` (build only) | MIT |
| `busybox` (observability) | GPL-2.0-only |
| `langfuse/langfuse`, `langfuse-worker` (observability) | MIT, except its enterprise directories |
| `clickhouse/clickhouse-server` (observability) | Apache-2.0 |
| `redis` 7.4 (observability) | RSALv2 or SSPLv1 |
| `cgr.dev/chainguard/minio` (observability) | AGPL-3.0 |

## Front end: in the built site

| package | version | licence |
|---|---|---|
| react | 19.3.1 | MIT |
| react-dom | 19.3.1 | MIT |
| scheduler | 0.28.0 | MIT |

## Front end: build and test tools (direct)

| package | version | licence |
|---|---|---|
| @playwright/test | 1.66.1 | Apache-2.0 |
| @testing-library/jest-dom | 7.0.1 | MIT |
| @testing-library/react | 16.3.3 | MIT |
| @testing-library/user-event | 14.6.8 | MIT |
| @types/node | 24.19.2 | MIT |
| @types/react | 19.3.0 | MIT |
| @types/react-dom | 19.3.0 | MIT |
| @vitejs/plugin-react | 6.1.2 | MIT |
| jsdom | 30.1.2 | MIT |
| msw | 2.15.0 | MIT |
| oxlint | 1.88.0 | MIT |
| typescript | 6.0.3 | Apache-2.0 |
| vite | 8.3.4 | MIT |
| vitest | 5.0.4 | MIT |
| vitest-axe | 0.1.0 | MIT |

Including everything they pull in, the development packages declare: MIT (161), MPL-2.0 (13), ISC (9), Apache-2.0 (8), MIT-0 (2), BSD-2-Clause (2), BSD-3-Clause (2), BlueOak-1.0.0 (1), CC0-1.0 (1), (MIT OR CC0-1.0) (1).

## Python: runtime (including the embedder)

| package | version | licence |
|---|---|---|
| alembic | 1.20.0 | MIT |
| annotated-doc | 0.0.5 | MIT |
| annotated-types | 0.8.0 | MIT |
| anthropic | 1.13.0 | MIT License |
| anyio | 4.15.1 | MIT |
| apscheduler | 3.11.3 | MIT License |
| attrs | 26.1.0 | MIT |
| certifi | 2026.11.20 | Mozilla Public License 2.0 (MPL 2.0) |
| cffi | 2.1.1 | MIT-0 |
| charset-normalizer | 3.5.2 | MIT |
| click | 8.5.0 | BSD-3-Clause |
| cloudpickle | 3.1.2 | BSD License |
| colorama | 0.4.6 | BSD-3-Clause |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause |
| distro | 1.9.0 | Apache Software License |
| docstring-parser | 0.18.0 | MIT License |
| fastapi | 0.143.0 | MIT |
| filelock | 4.1.1 | MIT |
| fsspec | 2026.9.0 | BSD-3-Clause |
| google-api-core | 2.42.0 | Apache Software License |
| google-api-python-client | 2.201.0 | Apache Software License |
| google-auth | 2.62.0 | Apache Software License |
| google-auth-httplib2 | 0.4.4 | Apache Software License |
| google-auth-oauthlib | 1.5.0 | Apache Software License |
| googleapis-common-protos | 1.75.5 | Apache-2.0 |
| h11 | 0.16.0 | MIT License |
| hf-xet | 1.7.0 | Apache-2.0 |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpcore2 | 2.13.1 | BSD-3-Clause |
| httplib2 | 0.32.0 | MIT License |
| httpx | 0.28.1 | BSD License |
| httpx2 | 2.13.1 | BSD-3-Clause |
| httpx2-jsfetch | 1.0 | BSD-3-Clause |
| huggingface-hub | 1.33.0 | Apache Software License |
| idna | 3.20 | BSD-3-Clause |
| jieba | 0.42.1 | MIT License |
| jinja2 | 3.1.6 | BSD License |
| jiter | 0.17.0 | MIT |
| joblib | 1.6.0 | BSD-3-Clause |
| jsonpatch | 1.48 | BSD-3-Clause |
| jsonpointer | 3.12 | BSD-3-Clause |
| jsonschema | 4.26.0 | MIT |
| jsonschema-specifications | 2025.9.1 | MIT |
| langchain-core | 1.9.4 | MIT License |
| langchain-protocol | 0.0.22 | MIT License |
| langgraph | 1.3.3 | MIT |
| langgraph-checkpoint | 4.3.2 | MIT |
| langgraph-checkpoint-postgres | 3.3.0 | MIT |
| langgraph-prebuilt | 1.1.3 | MIT |
| langgraph-sdk | 0.4.17 | MIT |
| langsmith | 0.16.12 | MIT |
| lxml | 6.2.1 | BSD-3-Clause |
| mako | 1.4.3 | MIT |
| markdown-it-py | 4.2.0 | MIT License |
| markupsafe | 3.0.4 | BSD-3-Clause |
| mcp | 2.3.0 | MIT License |
| mcp-types | 2.3.0 | MIT License |
| mdurl | 0.1.2 | MIT License |
| meteorjson | 3.13.0 | MPL-2.0 AND (Apache-2.0 OR MIT) |
| mpmath | 1.3.0 | BSD License |
| narwhals | 2.27.1 | MIT |
| networkx | 3.7 | BSD-3-Clause |
| numpy | 2.5.4 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| oauthlib | 4.0.0 | BSD-3-Clause |
| openai | 3.29.0 | Apache-2.0 |
| opentelemetry-api | 1.45.1 | Apache-2.0 |
| ormsgpack | 1.13.1 | Apache-2.0 OR MIT |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause |
| pgvector | 0.5.1 | MIT |
| proto-plus | 1.29.0 | Apache Software License |
| protobuf | 7.36.2 | 3-Clause BSD License |
| psycopg | 3.3.6 | LGPL-3.0-only |
| psycopg-binary | 3.3.6 | LGPL-3.0-only |
| psycopg-pool | 3.3.4 | LGPL-3.0-only |
| pyasn1 | 0.6.4 | BSD-2-Clause |
| pyasn1-modules | 0.4.2 | BSD License |
| pycparser | 3.11 | BSD-3-Clause |
| pydantic | 2.14.1 | MIT |
| pydantic-core | 2.50.1 | MIT |
| pydantic-settings | 2.15.0 | MIT |
| pygments | 2.21.0 | BSD-2-Clause |
| pyjwt | 2.15.1 | MIT |
| pyparsing | 3.3.3 | MIT |
| python-docx | 1.2.0 | MIT License |
| python-dotenv | 1.2.4 | BSD-3-Clause |
| python-multipart | 0.0.35 | Apache-2.0 |
| pywin32 | 312 | PSF-2.0 |
| pyyaml | 6.0.3 | MIT License |
| referencing | 0.37.0 | MIT |
| regex | 2026.9.29 | Apache-2.0 AND CNRI-Python |
| requests | 2.34.2 | Apache Software License |
| requests-oauthlib | 2.0.0 | BSD License |
| requests-toolbelt | 1.0.0 | Apache Software License |
| rich | 15.0.0 | MIT License |
| rpds-py | 2026.9.1 | MIT |
| safetensors | 0.8.0 | Apache Software License |
| scikit-learn | 1.9.1 | BSD-3-Clause |
| scipy | 1.18.1 | BSD License |
| sentence-transformers | 6.1.0 | Apache-2.0 |
| setuptools | 84.0.0 | MIT |
| shellingham | 1.5.4 | ISC License (ISCL) |
| sniffio | 1.3.1 | MIT License; Apache Software License |
| sqlalchemy | 2.1.4 | MIT |
| sse-starlette | 4.0.1 | BSD-3-Clause |
| starlette | 1.7.0 | BSD-3-Clause |
| sympy | 1.14.0 | BSD License |
| tenacity | 9.2.1 | Apache-2.0 |
| threadpoolctl | 3.7.0 | BSD-3-Clause |
| tokenizers | 0.23.3 | Apache Software License |
| torch | 2.14.1+cpu | Apache-2.0 AND Apache-2.0 WITH LLVM-exception AND BSD-2-Clause AND BSD-3-Clause AND BSL-1.0 AND MIT |
| tqdm | 4.70.1 | MPL-2.0 AND MIT |
| transformers | 5.19.0 | Apache 2.0 License |
| truststore | 0.10.5 | MIT |
| typer | 0.27.3 | MIT |
| typing-extensions | 4.16.0 | PSF-2.0 |
| typing-inspection | 0.4.4 | MIT |
| tzdata | 2026.5 | Apache-2.0 |
| tzlocal | 5.4.4 | MIT |
| uritemplate | 4.2.0 | BSD 3-Clause OR Apache-2.0 |
| urllib3 | 2.8.0 | MIT |
| uuid-utils | 0.20.0 | BSD-3-Clause |
| uvicorn | 0.54.0 | BSD-3-Clause |
| websockets | 17.4 | BSD-3-Clause |
| xxhash | 4.1.0 | BSD-2-Clause |
| zstandard | 0.26.0 | BSD-3-Clause |

## Python: development and tests only

| package | version | licence |
|---|---|---|
| docker | 7.2.0 | Apache-2.0 |
| grimp | 3.17 | BSD License |
| import-linter | 2.15 | BSD License |
| iniconfig | 2.3.1 | MIT |
| pluggy | 1.6.0 | MIT License |
| psutil | 7.2.2 | BSD-3-Clause |
| pypdf | 7.3.1 | BSD-3-Clause |
| pytest | 9.1.1 | MIT |
| pytest-randomly | 5.0.0 | MIT |
| ruff | 0.17.0 | MIT |
| testcontainers | 4.15.0 | Apache-2.0 |
| wrapt | 2.5.0 | BSD-2-Clause |
