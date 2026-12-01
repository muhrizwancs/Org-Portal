# Context Optimization Progress

Branch: `feat/context-optimization`

## Phase 0: Repository safety and baseline — done
- [x] Branch confirmed, working tree clean, existing tests identified
- [x] Baseline: 168 tests passed, 0 failed
- [x] Baseline evaluation (`python rag/evaluate.py --scale 40`): hit rate 12/12, profile 4/4, refusals 2/2,
      unauthorized 0; latency p50 3.29 ms (24 chunks) and **640.9 ms (6,024 chunks)**

## Phase 1: Evaluation harness — done
- [x] `rag/evaluate.py`: 22 questions, 5 job roles, ground-truth access check independent of the chat route

## Phase 2: Reduce repeated retrieval computation — done
- [x] Term cache for shared text, keyed by exact text (no stale entries possible); personal records never cached
- [x] Documents sharing no term with the question skip scoring (their score is 0 either way)
- [x] Identical scores with and without the cache (tested)

## Phase 3: Reduce MongoDB work — done
- [x] Knowledge filtered in MongoDB (approved + audience), with projection
- [x] Admin overview reads only needed account fields; password hashes are no longer loaded
- [x] Department scope for documents/announcements applied in MongoDB; job-role check stays in Python as the final gate
- [x] Version-stamped chunk cache; replaced, moved and deleted documents reflected immediately (tested)
- [x] Indexes added for knowledge, documents, announcements, feedback

## Phase 4: Chunking and indexing — done
- [x] Sentence/line-aware chunks with one-sentence overlap; page numbers kept
- [x] 600-chunk limit is reported to the admin on the document instead of hiding it

## Phase 5: Hardening — done
- [x] Startup refuses missing/default/short JWT_SECRET; placeholder DB string; warns on default admin password
- [x] Per-account plus per-IP login throttle
- [x] Security headers, `Cache-Control: no-store` on API responses, `/api/health`
- [x] `wsgi.py` and `requirements-prod.txt` for gunicorn

## Results
- Tests: 202 passed, 0 failed (168 original + 34 new)
- Evaluation after: hit rate 12/12, profile 4/4, refusals 2/2, unauthorized 0
- Latency at 6,024 chunks: p50 640.9 ms -> 51.3 ms, p95 749.0 ms -> 79.7 ms
  (measured on the in-memory MongoDB stand-in; real Atlas network time is not included)

## Not done yet (see plan.md)
- Conversation follow-up context
- Ranking improvements beyond the current TF-IDF (BM25 / Atlas Vector Search) — only if evaluation shows a need
- Shared (multi-worker) cache and shared login throttle
- Real-Atlas measurements
