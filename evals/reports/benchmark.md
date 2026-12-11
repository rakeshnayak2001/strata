# Strata retrieval benchmark

Generated 2026-12-11 09:38 UTC at commit `3debe85b95` by `python -m strata.evals benchmark`. Every number below comes from that run; nothing is hand-edited.

- Dataset: `constitution` (48 answerable questions, top-5 retrieval)
- Models: embedder `BAAI/bge-base-en-v1.5`, reranker `cross-encoder/ms-marco-MiniLM-L-6-v2`
- Hardware: CPU only, 2 vCPUs (the local embedder and reranker run without a GPU)

## Corpus per chunking strategy

| Chunking | Documents | Chunks | Ingest time |
| --- | --- | --- | --- |
| fixed | 27 | 317 | cached |
| recursive | 27 | 541 | cached |
| semantic | 27 | 307 | cached |

## Retrieval quality

| Chunking | Mode | hit@1 | hit@5 | recall@5 | MRR | Context precision | p50 latency | p95 latency |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| fixed | vector | 62.5% | 87.5% | 86.5% | 0.736 | 0.731 | 80 ms | 94 ms |
| fixed | bm25 | 25.0% | 66.7% | 66.7% | 0.417 | 0.420 | 21 ms | 28 ms |
| fixed | hybrid | 58.3% | 83.3% | 82.3% | 0.674 | 0.648 | 99 ms | 126 ms |
| fixed | vector_rerank | 75.0% | 91.7% | 91.7% | 0.820 | 0.804 | 1142 ms | 1679 ms |
| fixed | hybrid_rerank | 77.1% | 93.8% | 93.8% | 0.838 | 0.815 | 2715 ms | 3247 ms |
| recursive | vector | 87.5% | 97.9% | 97.9% | 0.921 | 0.896 | 82 ms | 96 ms |
| recursive | bm25 | 29.2% | 58.3% | 58.3% | 0.388 | 0.376 | 18 ms | 28 ms |
| recursive | hybrid | 64.6% | 87.5% | 86.5% | 0.721 | 0.703 | 106 ms | 128 ms |
| recursive | vector_rerank | 89.6% | 97.9% | 97.9% | 0.938 | 0.913 | 1331 ms | 1673 ms |
| recursive | hybrid_rerank | 89.6% | 97.9% | 97.9% | 0.938 | 0.911 | 2410 ms | 3230 ms |
| semantic | vector | 72.9% | 81.2% | 80.2% | 0.766 | 0.727 | 84 ms | 106 ms |
| semantic | bm25 | 31.2% | 64.6% | 64.6% | 0.434 | 0.427 | 25 ms | 35 ms |
| semantic | hybrid | 52.1% | 81.2% | 80.2% | 0.618 | 0.576 | 112 ms | 141 ms |
| semantic | vector_rerank | 72.9% | 87.5% | 87.5% | 0.781 | 0.746 | 1407 ms | 1629 ms |
| semantic | hybrid_rerank | 75.0% | 91.7% | 91.7% | 0.805 | 0.775 | 2918 ms | 3838 ms |

## Headline (recursive chunking)

- Reranking: MRR 0.921 (vector) → 0.938 (hybrid + rerank), +1.8%; hit@1 87.5% → 89.6%.
- Cost: p50 latency 82 ms → 2410 ms (the cross-encoder runs on CPU).
- Ablation: vector + rerank scores MRR 0.938 at 1331 ms p50, so on this golden set keyword search changes MRR by +0.0% once there is a reranker.
- Plain RRF hybrid without a reranker: MRR 0.721 (-21.7% vs vector-only): keyword search is weak on paraphrased questions and RRF gives it an equal vote.

## By question type (recursive chunking, MRR)

| Mode | keyword | multi | paraphrase |
| --- | --- | --- | --- |
| vector | 0.833 | 0.667 | 0.945 |
| bm25 | 0.000 | 0.333 | 0.419 |
| hybrid | 0.361 | 0.500 | 0.763 |
| vector_rerank | 0.667 | 0.667 | 0.976 |
| hybrid_rerank | 0.667 | 0.667 | 0.976 |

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

Recommended threshold (best hit rate with zero false hits, guard on): **0.88**.

Cache lookup (pgvector HNSW, 2051 cached answers): p50 93.3 ms, p95 105.5 ms, including embedding the question.
