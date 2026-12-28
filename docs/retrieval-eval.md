# Retrieval evaluation

How well experience search finds the right items, for the full and the light embedding model.
The tables below are what `jobagent eval retrieval` printed; the JSON results are the baselines
in `evals/`.

## Read this first

- **Small data:** 41 invented demo items and 30 queries, 23 of which have an answer. A difference
  of a few hundredths is not evidence.
- **One labeller:** the grades in `seed/evals/retrieval.yaml` were written by one person (with an
  AI assistant) and not reviewed by a second.
- **No tuning on these numbers:** search was not changed to improve them. The one setting chosen
  with them in view is the light model; the hold-out rows are shown separately for that reason.
- **Latency** is from one machine (Apple Silicon, Docker Desktop, CPU inference) and includes
  cold calls.
- **False recall** is the share of queries without an answer for which something still looks
  like a match: any word match, or a neighbour above the model's screening floor. Fused search
  has no cut-off and always returns its nearest items, so read it as "cannot say no".

## What they show

- Fused search is at or above each route alone on the full model over all queries. On its
  hold-out queries the vector route alone is slightly better (nDCG@10 0.937 against 0.918), so
  fusion is not a free win.
- The light model finds nearly the same items (recall@10 0.906 against 0.913) but ranks them
  worse, most of all Chinese queries over English experience.
- No private or filtered-out item was returned (a single one fails the run).

The job-screening score in light mode is a rougher signal than in full mode: E5 packs similarity
into a narrow band, and its bounds were estimated from a handful of job titles. Screenings made
in light mode before this change scored every relevance as full and are not recomputed.

## Choosing the light model

| fused, all queries | recall@10 | MRR | nDCG@10 | longest input |
|---|---|---|---|---|
| `intfloat/multilingual-e5-small` (chosen) | 0.906 | 0.807 | 0.801 | 512 tokens |
| `paraphrase-multilingual-MiniLM-L12-v2` | 0.899 | 0.841 | 0.843 | 128 tokens |

MiniLM ranks a little better on this set. E5 stays because the gap is within what 23 queries can
tell apart, and MiniLM would cut off longer experience items, which the short demo items cannot
show. MiniLM was measured once; it has no baseline here.

## Run it

Needs Docker and uv. It creates a database next to yours, fills it with the demo data and drops
it again; your own data is not read or written.

```bash
docker compose up -d postgres embedder
export JOBAGENT_DATABASE_URL=postgresql+psycopg://jobagent:<POSTGRES_PASSWORD>@127.0.0.1:5432/jobagent
export JOBAGENT_EMBEDDER_URL=http://127.0.0.1:8001
uv run jobagent eval retrieval --baseline evals/baseline.retrieval.full.json
```

The model is whichever the embedder is running (see "Full and light embedding" in
[setup.md](setup.md)); use the matching baseline. The `eval` workflow on GitHub runs both, by
hand. A main metric more than 0.03 below the baseline fails the run. After a deliberate change,
write a new baseline with `--save`.

## Results

### BAAI/bge-m3 (1024 dimensions)

Revision `5617a9f6`; 41 demo items, 30 queries. Filter leaks: 0.

#### All queries

| route | recall@5 | recall@10 | mrr | ndcg@10 | false_recall |
|---|---|---|---|---|---|
| lexical | 0.593 | 0.612 | 0.696 | 0.659 | 0.500 |
| vector | 0.809 | 0.904 | 0.930 | 0.857 | 0.750 |
| fused | 0.828 | 0.913 | 0.936 | 0.883 | 1.000 |

#### Hold-out queries only

| route | recall@5 | recall@10 | mrr | ndcg@10 | false_recall |
|---|---|---|---|---|---|
| lexical | 0.576 | 0.591 | 0.636 | 0.621 | 0.500 |
| vector | 0.879 | 0.970 | 1.000 | 0.937 | 0.500 |
| fused | 0.849 | 0.970 | 0.939 | 0.918 | 1.000 |

#### By question type (fused)

| type | recall@10 | mrr | ndcg@10 |
|---|---|---|---|
| proper_noun | 1.000 | 1.000 | 1.000 |
| zh_semantic | 0.854 | 0.833 | 0.738 |
| cross_lingual | 0.833 | 0.800 | 0.719 |
| zh_compound | 0.833 | 1.000 | 0.942 |
| jd_sentence | 0.938 | 1.000 | 0.937 |
| multi | 1.000 | 1.000 | 0.967 |
| no_answer | – | – | – |
| filter_leak | 1.000 | 1.000 | 1.000 |

#### Fusion query by query (nDCG@10)

- fused vs lexical: better 12, same 10, worse 1
- fused vs vector: better 7, same 14, worse 2

#### Latency per query (ms)

| route | p50 | p95 |
|---|---|---|
| lexical | 8.6 | 15.2 |
| vector | 185.8 | 864.2 |
| fused | 194.9 | 874.8 |

#### Cosine similarity

| | min | median | max |
|---|---|---|---|
| best relevant item | 0.424 | 0.575 | 0.665 |
| top item of no answer queries | 0.442 | 0.463 | 0.505 |

### intfloat/multilingual-e5-small (384 dimensions)

Revision `614241f6`; 41 demo items, 30 queries. Filter leaks: 0.

#### All queries

| route | recall@5 | recall@10 | mrr | ndcg@10 | false_recall |
|---|---|---|---|---|---|
| lexical | 0.593 | 0.612 | 0.696 | 0.659 | 0.500 |
| vector | 0.782 | 0.906 | 0.811 | 0.787 | 0.250 |
| fused | 0.806 | 0.906 | 0.807 | 0.801 | 0.500 |

#### Hold-out queries only

| route | recall@5 | recall@10 | mrr | ndcg@10 | false_recall |
|---|---|---|---|---|---|
| lexical | 0.576 | 0.591 | 0.636 | 0.621 | 0.500 |
| vector | 0.742 | 0.909 | 0.733 | 0.750 | 0.000 |
| fused | 0.758 | 0.909 | 0.725 | 0.755 | 0.500 |

#### By question type (fused)

| type | recall@10 | mrr | ndcg@10 |
|---|---|---|---|
| proper_noun | 1.000 | 1.000 | 1.000 |
| zh_semantic | 0.688 | 0.598 | 0.541 |
| cross_lingual | 0.917 | 0.292 | 0.444 |
| zh_compound | 0.889 | 1.000 | 0.969 |
| jd_sentence | 0.938 | 1.000 | 0.964 |
| multi | 1.000 | 1.000 | 0.908 |
| no_answer | – | – | – |
| filter_leak | 1.000 | 1.000 | 1.000 |

#### Fusion query by query (nDCG@10)

- fused vs lexical: better 12, same 10, worse 1
- fused vs vector: better 5, same 16, worse 2

#### Latency per query (ms)

| route | p50 | p95 |
|---|---|---|
| lexical | 8.6 | 10.7 |
| vector | 63.4 | 105.4 |
| fused | 71.4 | 124.5 |

#### Cosine similarity

| | min | median | max |
|---|---|---|---|
| best relevant item | 0.806 | 0.842 | 0.889 |
| top item of no answer queries | 0.808 | 0.809 | 0.828 |
