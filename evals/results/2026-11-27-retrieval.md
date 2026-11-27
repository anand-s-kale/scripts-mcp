# Retrieval Evaluation Report (2026-11-27)

- `MIN_SCORE`: `0.08`
- `AGENT_MIN_SCORE`: `0.42`

| Config | Recall@1 | Recall@3 | MRR | No-Match Acc | p50 (ms) | p95 (ms) |
|---|---:|---:|---:|---:|---:|---:|
| agent | 0.929 | 0.946 | 0.938 | 0.917 | 0.9 | 1.6 |
| bm25 | 0.946 | 0.982 | 0.961 | 0.000 | 0.9 | 1.1 |
| vector | 0.982 | 1.000 | 0.991 | 0.000 | 6.8 | 7.6 |
| hybrid | 0.964 | 1.000 | 0.982 | 0.000 | 7.5 | 8.1 |
| hybrid+rerank | 0.964 | 0.964 | 0.964 | 1.000 | 67.6 | 74.3 |
| hybrid+rerank+prefix | 0.964 | 0.964 | 0.964 | 1.000 | 69.9 | 76.0 |
