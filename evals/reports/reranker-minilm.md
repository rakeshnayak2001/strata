# Strata retrieval benchmark

Generated 2026-12-11 10:03 UTC at commit `3debe85b95` by `python -m strata.evals benchmark`. Every number below comes from that run; nothing is hand-edited.

- Dataset: `constitution` (48 answerable questions, top-5 retrieval)
- Models: embedder `BAAI/bge-base-en-v1.5`, reranker `cross-encoder/ms-marco-MiniLM-L-6-v2`
- Hardware: CPU only, 2 vCPUs (the local embedder and reranker run without a GPU)

## Corpus per chunking strategy

| Chunking | Documents | Chunks | Ingest time |
| --- | --- | --- | --- |
| recursive | 27 | 541 | cached |

## Retrieval quality

| Chunking | Mode | hit@1 | hit@5 | recall@5 | MRR | Context precision | p50 latency | p95 latency |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| recursive | hybrid_rerank | 89.6% | 97.9% | 97.9% | 0.938 | 0.911 | 2147 ms | 2558 ms |

## By question type (recursive chunking, MRR)

| Mode | keyword | multi | paraphrase |
| --- | --- | --- | --- |
| hybrid_rerank | 0.667 | 0.667 | 0.976 |
