# Strata retrieval benchmark

Generated 2026-12-23 17:45 UTC at commit `581f8b34ff` by `python -m strata.evals benchmark`. Every number below comes from that run; nothing is hand-edited.

- Dataset: `constitution` (47 answerable questions, top-5 retrieval)
- Models: embedder `BAAI/bge-base-en-v1.5`, reranker `cross-encoder/ms-marco-MiniLM-L-6-v2`

## Corpus per chunking strategy

| Chunking | Documents | Chunks | Ingest time |
| --- | --- | --- | --- |
| fixed | 27 | 317 | 123s |
| recursive | 27 | 541 | 260s |
| semantic | 27 | 307 | 536s |

## Retrieval quality

| Chunking | Mode | hit@1 | hit@5 | recall@5 | MRR | Context precision | p50 latency | p95 latency |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| fixed | vector | 61.7% | 87.2% | 86.2% | 0.731 | 0.729 | 59 ms | 71 ms |
| fixed | bm25 | 31.9% | 70.2% | 70.2% | 0.479 | 0.475 | 15 ms | 18 ms |
| fixed | hybrid | 61.7% | 80.8% | 79.8% | 0.692 | 0.666 | 83 ms | 115 ms |
| fixed | vector_rerank | 74.5% | 91.5% | 91.5% | 0.809 | 0.792 | 2051 ms | 4692 ms |
| fixed | hybrid_rerank | 76.6% | 93.6% | 93.6% | 0.831 | 0.814 | 4569 ms | 8220 ms |
| recursive | vector | 87.2% | 97.9% | 97.9% | 0.919 | 0.893 | 92 ms | 111 ms |
| recursive | bm25 | 36.2% | 63.8% | 63.8% | 0.453 | 0.441 | 18 ms | 28 ms |
| recursive | hybrid | 68.1% | 87.2% | 86.2% | 0.745 | 0.728 | 118 ms | 148 ms |
| recursive | vector_rerank | 89.4% | 97.9% | 97.9% | 0.936 | 0.917 | 1708 ms | 3068 ms |
| recursive | hybrid_rerank | 93.6% | 97.9% | 97.9% | 0.957 | 0.936 | 2630 ms | 3440 ms |
| semantic | vector | 72.3% | 80.8% | 79.8% | 0.761 | 0.725 | 70 ms | 91 ms |
| semantic | bm25 | 36.2% | 68.1% | 68.1% | 0.478 | 0.471 | 15 ms | 20 ms |
| semantic | hybrid | 55.3% | 76.6% | 75.5% | 0.632 | 0.594 | 96 ms | 115 ms |
| semantic | vector_rerank | 72.3% | 87.2% | 87.2% | 0.776 | 0.740 | 1322 ms | 1871 ms |
| semantic | hybrid_rerank | 74.5% | 91.5% | 91.5% | 0.801 | 0.770 | 2477 ms | 3096 ms |

## Headline (recursive chunking)

- Reranking: MRR 0.919 (vector) → 0.957 (hybrid + rerank), +4.2%; hit@1 87.2% → 93.6%.
- Cost: p50 latency 92 ms → 2630 ms.
- Ablation: vector + rerank scores MRR 0.936 at 1708 ms p50, so on this golden set keyword search changes MRR by +2.3% once there is a reranker.
- Plain RRF hybrid without a reranker: MRR 0.745 (-18.9% vs vector-only).

## By question type (recursive chunking, MRR)

| Mode | keyword | multi | paraphrase |
| --- | --- | --- | --- |
| vector | 0.833 | 0.667 | 0.944 |
| bm25 | 1.000 | 0.333 | 0.421 |
| hybrid | 1.000 | 0.500 | 0.745 |
| vector_rerank | 0.667 | 0.667 | 0.976 |
| hybrid_rerank | 1.000 | 0.667 | 0.976 |

## Semantic cache threshold calibration

40 labelled question pairs: 20 paraphrases (should hit) and 20 near-misses (must not hit). Lowest paraphrase similarity: 0.700; highest near-miss similarity: 0.941. Embedding similarity alone can't separate them, so the cache also requires the same key terms (numbers, ids, proper nouns); that guard rejects 17 of the 20 near-misses outright.

| Threshold | Hit rate (embedding only) | False hits | Hit rate (+ key-term guard) | False hits |
| --- | --- | --- | --- | --- |
| 0.70 | 95.0% | 18 | 60.0% | 3 |
| 0.75 | 95.0% | 15 | 60.0% | 2 |
| 0.80 | 80.0% | 12 | 55.0% | 1 |
| 0.85 | 55.0% | 4 | 50.0% | 1 |
| 0.88 | 30.0% | 2 | 30.0% | 0 |
| 0.90 | 15.0% | 2 | 15.0% | 0 |
| 0.92 | 15.0% | 2 | 15.0% | 0 |
| 0.94 | 5.0% | 1 | 5.0% | 0 |
| 0.95 | 0.0% | 0 | 0.0% | 0 |
| 0.97 | 0.0% | 0 | 0.0% | 0 |

Best zero-false-hit threshold on this set: 0.88.
