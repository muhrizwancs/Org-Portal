# Context Optimization Plan (revised after system maturity work)

**Project:** RAG Organization Portal
**Branch:** `feat/context-optimization`
**Stack:** Flask, MongoDB Atlas (GridFS for files), in-process TF-IDF-style retrieval, plain HTML/JS UI
**Status:** Maturity phase complete. The plan below is rebuilt on measured results from the improved system.

## 1. Goal

Make the assistant fast, safe and measurable: avoid repeated processing and unnecessary MongoDB reads, while
keeping answers relevant, current, source-traceable and restricted to what each person is allowed to see.

## 2. What changed in the maturity phase

The first version of this plan was a proposal based on code review. Before planning further, the system was
measured, improved and re-measured.

### 2.1 Baseline (before any change)

| Measure | Result |
|---|---|
| Existing tests | 168 passed, 0 failed |
| Retrieval quality (22-question set, 5 job roles) | documents 12/12, profile 4/4, refusals 2/2 |
| Unauthorized retrievals | 0 |
| Latency, sample library (24 chunks) | p50 3.3 ms |
| Latency, 6,024 chunks | **p50 640.9 ms, p95 749.0 ms** |

The finding: quality was already good, but every question re-tokenized and re-embedded the whole authorized
corpus and re-read every chunk from the database, so cost grew with library size.

### 2.2 Changes made

| # | Change | Files | Why |
|---|---|---|---|
| 1 | Evaluation harness: fixed questions, five job roles, ground-truth access check, latency p50/p95, optional `--scale` | `rag/evaluate.py` | Every later change is measured, not guessed. |
| 2 | Term cache for shared text, keyed by exact text. Personal records are never cached. IDF is still computed per question. Documents sharing no term with the question skip scoring. | `rag/engine.py` | Removes repeated tokenization. Same scores as before (tested), nothing can be stale because an edited text is a new key. |
| 3 | Version-stamped chunk cache. Visibility is computed fresh from MongoDB each request; the cache only supplies chunks of documents the person may see. | `rag/chunk_cache.py`, `routes/chat.py`, `routes/content.py` | Removes repeated chunk reads. Replace, move or delete a document and the change shows on the next question (tested). |
| 4 | Selective MongoDB reads: approved knowledge by audience, projections, department scope in the query. Job-role check stays in Python as the final gate. | `routes/chat.py`, `core.py` | Less data loaded. Admin chat no longer loads password hashes. |
| 5 | Sentence/line-aware chunks with one sentence of overlap; page numbers kept. The 600-chunk limit is reported on the document instead of silently dropping text. | `rag/extract.py`, `routes/content.py`, `app.py` | Cleaner, more readable citations; admins can see when a file was only partly indexed. |
| 6 | Startup refuses a missing, default or short `JWT_SECRET` or a placeholder database string; warns on the default admin password. | `app.py` | Unsafe defaults can no longer reach a running server. |
| 7 | Login throttle by IP **and** by account. | `routes/auth_users.py` | Slows guessing one account from many addresses. |
| 8 | Security headers, `no-store` on API responses, `/api/health`, `wsgi.py` + `requirements-prod.txt` (gunicorn). | `app.py`, `wsgi.py` | Deployment readiness. |
| 9 | Indexes on knowledge, documents, announcements, feedback. | `app.py` | Supports the new queries. |
| 10 | 34 new tests (cache freshness, no leakage after visibility change, password hashes not loaded, chunking, truncation, throttle, config checks). | `tests/run_tests.py` | Locks in the security properties of the optimizations. |

### 2.3 Result (after)

| Measure | Before | After |
|---|---|---|
| Tests | 168 passed | **202 passed, 0 failed** |
| Retrieval quality | 12/12, 4/4, 2/2 | 12/12, 4/4, 2/2 (unchanged) |
| Unauthorized retrievals | 0 | 0 |
| Latency, 6,024 chunks | p50 640.9 ms, p95 749.0 ms | **p50 51.3 ms, p95 79.7 ms** (about 12x faster) |

**Honest limits of these numbers:** they were measured against the in-memory MongoDB stand-in used by the tests,
so real Atlas network time is not included (the chunk cache should help more there, but this is not measured yet).
The question set is small (22 questions) and uses the sample library.

## 3. Current architecture (after changes)

```
POST /api/chat
  auth (fresh user record from MongoDB)
  -> knowledge_for(user)      approved + audience, projected fields
  -> rag_context(user)
       visible documents      department filter in MongoDB, job-role check in Python
       visible announcements  department filter in MongoDB
       chunks                 chunk cache (stamped by document version), only for visible documents
  -> answer()
       build corpus: personal live records (never cached) + shared text (term cache)
       per-question IDF over the authorized corpus, cosine score, department weighting
       threshold + top-3, citations (file, page)
  -> log analytics + save chat history if permitted
```

Security boundary (unchanged): access rules are applied before retrieval; caches only hold shared text and are
only asked for content the person is already allowed to see.

## 4. Revised roadmap

Each phase ends with the evaluation harness (`python rag/evaluate.py --scale 40`) and the full test suite.

### Phase A: Strengthen the evidence (next, highest priority)
- Grow the question set from 22 to 60+, including paraphrased questions, multi-word policy terms, questions that
  span two documents, and questions each role must be refused. Include at least one HR, IT and Finance document the
  other departments must not see.
- Run against a real Atlas cluster (free tier) and record end-to-end p50/p95, number of documents read and chunks
  loaded, with cold and warm caches.
- Record a retrieval-flow diagram for the report.

**Deliverable:** A baseline table measured on Atlas, plus an expanded question set checked into `rag/evaluate.py`.

### Phase B: Ranking quality
- Using the expanded set, change **one** rule at a time and compare hit rate: threshold (0.12), number of results
  (3), score window (0.8 of best), department weights (1.3 / 0.7), synonym groups.
- Add a configurable maximum context size (characters) so long chunks cannot produce very long answers.
- Evaluate BM25 against the current TF-IDF; adopt it only if hit rate improves without breaking isolation.

**Deliverable:** A table of tested ranking changes with kept/rejected decisions.

### Phase C: Conversation follow-ups (only if required by the internship scope)
- Chat history is saved but `answer()` ignores it, so "and what about contractors?" has no context.
- If in scope: use a small recent window (for example the last 2 turns) to expand the query; keep it separate from
  verified records and never let it widen access.

**Deliverable:** A decision (implement or defer) with test cases for follow-up questions.

### Phase D: Multi-worker and scale readiness
- Caches are per worker and login throttling is in memory. For several workers, either accept per-worker caches
  (they stay correct through version stamps) or move throttling to a shared store such as MongoDB or Redis.
- If the library grows beyond tens of thousands of chunks, evaluate Atlas Search / Vector Search. Keep the
  authorization filter inside the query and the final Python check.
- Add a scheduled job to remove expired chat history or old analytics, if retention rules require it.

**Deliverable:** Written decision on scaling, with measurements at 20k and 50k chunks.

### Phase E: Engineering hygiene
- Add a CI job that runs `python tests/run_tests.py` and `python rag/evaluate.py` on every push; fail on any
  unauthorized retrieval or a drop in hit rate.
- Add a `Dockerfile` and a short deployment guide (HTTPS reverse proxy, gunicorn, environment variables).
- Rotate any credentials that have ever been shared in a project archive (see section 6).

**Deliverable:** Green CI badge and a one-page deployment guide.

## 5. Security requirements (still apply to every phase)

- Apply role, department, job-role and page-permission rules before retrieval.
- Never share user-specific data through any cache.
- Reflect edits, deletions, approvals and visibility changes on the next question.
- Keep MongoDB credentials and the JWT secret out of source control and logs.
- Preserve source file names and page numbers in every answer.
- Unauthorized retrievals must stay at zero in the evaluation.

## 6. Known risks and open items

- **Secrets in the project archive:** the uploaded archive contained a `.env` file and application logs. Both are in
  `.gitignore`, but check that they were never committed or shared, and rotate the Atlas password and `JWT_SECRET`
  if there is any doubt.
- **Evidence is from the test stand-in:** Atlas numbers are still to be measured (Phase A).
- **Lexical retrieval:** TF-IDF with synonym groups cannot match meaning it has no words for. Phase B measures how
  often this matters before any heavier approach is chosen.
- **Per-worker state:** caches and login throttling are not shared between processes (Phase D).
- **Access flags without pages:** *View reports, Edit reports, Manage projects, Billing* are permission flags only;
  no pages exist for them yet.

## 7. Definition of done

The system shows a measured reduction in repeated processing and database work on a real Atlas cluster, keeps or
improves retrieval quality on the expanded question set, reflects content and permission changes on the next
question, preserves source citations, has zero unauthorized retrievals, and passes all tests in CI.

## 8. First practical task

```powershell
git status
git branch --show-current
python tests/run_tests.py
python rag/evaluate.py --scale 40
```

Expected now: 202 tests passed; hit rate 12/12, profile 4/4, refusals 2/2, unauthorized 0. Then start Phase A by
adding questions to `CASES` in `rag/evaluate.py` and recording the Atlas baseline.
