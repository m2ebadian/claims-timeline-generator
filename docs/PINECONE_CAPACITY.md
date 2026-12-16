# Pinecone free-tier capacity (measured 2026-12-03)

*For issue #31. Sources: Pinecone [object limits](https://docs.pinecone.io/reference/api/database-limits/object-limits.md) and [pricing](https://www.pinecone.io/pricing/), both marked "Updated November 2026". Numbers below are from this checkout: all 106 cases in `data/v1`, the real chunker and manifest builder, and the live `claims-sg3-demo` index.*

## Starter (free) limits

| Limit | Starter | Builder ($20/mo) |
|---|---|---|
| Serverless indexes per project | 5 | 10 |
| Storage per org | **2 GB** | 10 GB |
| **Namespaces per index** | **100** | 1,000 |
| Read units / month | 1M | 2M |
| Write units / month | 2M | 5M |
| Egress / month | 1 GB | 10 GB |

Region on Starter is fixed to AWS `us-east-1`. Going over a limit returns `403 - QUOTA_EXCEEDED`; usage past a monthly allowance is blocked until it resets or the plan is upgraded.

## What one case costs

Each case uses **2 namespaces**: the case namespace (`case_id`, one vector per chunk) and `manifest-<case_id>` (one placeholder vector per artifact). A 1536-dim float32 vector is 6,144 bytes; the chunk text is also stored in the node metadata (`_node_content`), and the manifest stores the artifact JSON.

Measured over 106 cases (mean / p50 / p95 / max):

| Metric | Total | Mean | p50 | p95 | Max |
|---|---|---|---|---|---|
| Artifacts per case | 1,037 | 9.8 | 10 | - | 15 |
| Vectors per case | 1,944 | **18.3** | 18 | 28 | 29 |
| Storage per case | 14.1 MB | **133 KB** | 131 KB | 203 KB | 211 KB |

8.6 of the vectors are chunks, 9.8 are manifest records. Level 4 cases are the largest (~20 vectors, ~140 KB); the dev Level 5/6 cases are the smallest (~6-8 vectors, ~40-60 KB).

## How many cases fit

| Meter | Cases that fit |
|---|---|
| **Namespaces (100 / 2 per case)** | **50 cases** |
| Egress 1 GB (one full case load = 133 KB) | ~7,500 case loads/month |
| Writes 2M units (~130 KB + request minimums per save) | ~14,000 case saves/month |
| Storage 2 GB | ~15,000 cases |
| Reads 1M units (minimum 0.25 per query) | ~4M queries/month |

**The namespace limit binds first, about 300x before storage.** Anything that needs more than 50 cases on Starter must either upgrade or stop using a namespace per case.

## Live index state

`claims-sg3-demo`, AWS `us-east-1`, 1536 dims, cosine, on 2026-12-03:

- **208 namespaces** = 104 indexed cases, all paired (104 chunk + 104 manifest, none unpaired)
- **2,069 vectors**
- 91 of the 104 indexed cases are still in `data/v1`; **13 are orphans** (26 namespaces, 13% of the index) from deleted or renamed cases
- 15 cases in `data/v1` are not indexed

208 namespaces is above the documented Starter limit of 100, so this org is either on Builder (1,000) or the cap is not enforced for existing indexes. Check the plan in the console before relying on the 50-case figure.

## Plan

1. **Delete the namespaces when a case is deleted.** `backend/api.py:237` (`delete_case`) calls `storage.delete_case` only, so Pinecone keeps the case forever. Add `delete_namespace(namespace=case_id)` and `delete_namespace(namespace=f"manifest-{case_id}")`, best-effort: a Pinecone error must not block the local delete, and failures should be logged.
2. **One-off cleanup of the 13 orphans** (26 namespaces): list `describe_index_stats().namespaces` and delete pairs whose `case_id` is neither in storage nor `data/v1`. Costs $0.
3. **If more than 50 cases are needed on Starter**, either upgrade to Builder (1,000 namespaces = 500 cases) or put manifest records in the case namespace under a `manifest#` id prefix with a `record_type` metadata filter on search. The second halves namespaces to 1 per case (100 cases on Starter) but changes `case_store.py` and its tests.
4. **Monitor**: log a warning when `describe_index_stats()` reports more than 90 namespaces (Starter) or 900 (Builder). Re-indexing replaces a case's namespaces in place, so routine runs do not grow the count - only new cases and renames do.

Steps 1 and 4 are implemented (2026-12-06). `DELETE /cases/{id}` calls `PineconeCaseStore.drop`, which uses `delete_namespace(name=...)` (Pinecone SDK 9) on both namespaces; a missing namespace is skipped and any other error is logged without blocking the local delete. `PineconeCaseStore.save` logs a warning when the index holds 90% or more of `PINECONE_NAMESPACE_LIMIT` (default 100; set it to 1000 on Builder). Steps 2 and 3 are not done.

## Reproduce the measurement

```python
from pathlib import Path
from timeline_pipeline.ingest.cases import ingest_case
from timeline_pipeline.retrieval.chunks import case_nodes
from timeline_pipeline.retrieval.case_store import manifest_records

rows = []
for path in sorted(p for p in Path("data/v1").glob("*/*") if p.is_dir()):
    case, _ = ingest_case(path, batch_key=path.parent.name, case_key=path.name, has_header=True)
    nodes, _skipped = case_nodes(case)
    chunk_bytes = sum(len(__import__("json").dumps(n.to_dict(), ensure_ascii=False).encode()) for n in nodes)
    manifest_bytes = sum(len(__import__("json").dumps(r["metadata"], ensure_ascii=False).encode())
                         for r in manifest_records(case, 1536))
    rows.append((len(nodes) + len(case.artifacts), 6144 * (len(nodes) + len(case.artifacts)) + chunk_bytes + manifest_bytes))

print(len(rows), "cases")
print("mean vectors", sum(r[0] for r in rows) / len(rows))
print("mean KB", sum(r[1] for r in rows) / len(rows) / 1024)
```

For the live count, `Pinecone(api_key=...).Index("claims-sg3-demo").describe_index_stats()` returns `total_vector_count` and one entry per namespace.
