# Strata retrieval benchmark

Generated 2026-12-23 19:10 UTC at commit `cd18f1b61229-dirty` by `python -m strata.evals benchmark`. Every number below comes from that run; nothing is hand-edited.

- Dataset: `constitution` (47 answerable questions, top-5 retrieval)
- Models: embedder `Xenova/bge-base-en-v1.5`, reranker `Xenova/ms-marco-MiniLM-L-6-v2`

## Corpus per chunking strategy

| Chunking | Documents | Chunks | Ingest time |
| --- | --- | --- | --- |
| recursive | 27 | 541 | 49s |

## Retrieval quality

| Chunking | Mode | hit@1 | hit@5 | recall@5 | MRR | Context precision | p50 latency | p95 latency |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| recursive | vector | 87.2% | 95.7% | 95.7% | 0.911 | 0.888 | 19 ms | 21 ms |
| recursive | bm25 | 36.2% | 63.8% | 63.8% | 0.453 | 0.441 | 10 ms | 14 ms |
| recursive | hybrid | 66.0% | 87.2% | 86.2% | 0.731 | 0.711 | 30 ms | 37 ms |
| recursive | vector_rerank | 91.5% | 97.9% | 97.9% | 0.947 | 0.921 | 804 ms | 1023 ms |
| recursive | hybrid_rerank | 93.6% | 97.9% | 97.9% | 0.957 | 0.931 | 1377 ms | 1784 ms |

## Headline (recursive chunking)

- Reranking: MRR 0.911 (vector) → 0.957 (hybrid + rerank), +5.1%; hit@1 87.2% → 93.6%.
- Cost: p50 latency 19 ms → 1377 ms.
- Ablation: vector + rerank scores MRR 0.947 at 804 ms p50, so on this golden set keyword search changes MRR by +1.1% once there is a reranker.
- Plain RRF hybrid without a reranker: MRR 0.731 (-19.8% vs vector-only).

## By question type (recursive chunking, MRR)

| Mode | keyword | multi | paraphrase |
| --- | --- | --- | --- |
| vector | 0.833 | 0.667 | 0.935 |
| bm25 | 1.000 | 0.333 | 0.421 |
| hybrid | 1.000 | 0.500 | 0.729 |
| vector_rerank | 0.667 | 0.667 | 0.988 |
| hybrid_rerank | 1.000 | 0.667 | 0.976 |
