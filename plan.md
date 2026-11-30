# Context Optimization Plan

**Project:** RAG Organization Portal\
**Branch noted in project progress:** `feat/context-optimization`\
**Stack:** Flask, MongoDB Atlas, Python-based TF-IDF-style retrieval,
GridFS\
**Status:** Proposed --- no context-optimization code changes confirmed
in this review

## 1. Goal

Make the assistant faster and more efficient by avoiding repeated
processing and unnecessary MongoDB reads, while keeping answers
relevant, current, source-traceable and restricted to the user's
permissions.

## 2. Current implementation

The review focused on `rag/engine.py`, `rag/extract.py`,
`routes/chat.py`, `core.py`, `app.py`, `tests/run_tests.py`, `README.md`
and `optimization-progress.md`.

### Main findings

1.  **Repeated retrieval computation --- `rag/engine.py`:** Every call
    to `answer()` tokenizes the complete assembled corpus, rebuilds
    document frequency and IDF values, and embeds every document again
    before scoring it.
2.  **Repeated database loading --- `routes/chat.py`:** Each chat
    request loads all knowledge records. Admin requests also load all
    user records. `rag_context()` loads visible documents and then
    retrieves their chunks.
3.  **Python-side visibility filtering --- `core.py`:**
    `visible_documents()` and `visible_announcements()` read collections
    and filter/sort records in Python. This may become costly as those
    collections grow.
4.  **Document chunking --- `rag/extract.py`:** Files are split into
    fixed 80-word windows with a 60-word step (about 20 words overlap),
    with a maximum of 600 chunks. The cap can omit later content.
5.  **Live and static data are mixed:** Approved knowledge and uploaded
    document chunks are relatively stable; profiles, manager details,
    assignments and announcements can change and should remain fresh.
6.  **Existing security boundary:** Knowledge audience filtering and
    document/announcement visibility are applied before retrieval. These
    controls must not be weakened by caching or query changes.
7.  **Existing test baseline:** `optimization-progress.md` records 168
    tests passed and 0 failed, including access-control and document
    update/deletion checks. Re-run the suite before implementation to
    confirm the current baseline.

## 3. Recommended implementation

### Phase 1 --- Confirm baseline and trace the flow

-   Confirm the active branch and clean working tree.
-   Run `python tests/run_tests.py` and `python rag/selftest.py`.
-   Trace `/api/chat` → `rag_context()` → `answer()` and document the
    data sources and permission checks.
-   Record representative questions, returned sources, response time,
    number of documents/chunks processed and context size.

**Deliverable:** Baseline notes and a simple retrieval-flow diagram.

### Phase 2 --- Reduce repeated retrieval computation (highest priority)

-   Separate reusable preparation from per-question work.
-   Cache tokenized representations for unchanged approved knowledge
    entries and document chunks.
-   Keep query tokenization and query-time scoring per request.
-   Do not cache user-specific live records such as profiles, manager
    details or assignments across users.
-   Only cache full vectors/IDF statistics when the exact corpus and its
    version are known to be identical; otherwise calculate corpus
    statistics for the current authorized corpus.
-   Invalidate or rebuild affected cached data when knowledge or
    documents are added, edited, deleted, approved/rejected, or their
    visibility changes.

**Deliverable:** A small indexing/cache component with explicit
versioning and invalidation.

**Success check:** Unchanged static text is not tokenized repeatedly for
every question, and updated or restricted content is reflected
immediately according to the chosen refresh strategy.

### Phase 3 --- Reduce unnecessary MongoDB work

-   Review the queries in `routes/chat.py` and the visibility helpers in
    `core.py`.
-   Fetch only approved knowledge records that the current user can
    access, rather than loading every knowledge record and filtering
    later.
-   For admins, fetch only fields needed to build the organization
    overview.
-   Use MongoDB projections to avoid retrieving unused fields.
-   Review whether document and announcement visibility filters can
    safely be expressed in MongoDB queries instead of loading entire
    collections.
-   Keep a final authorization check in the application; database
    filtering is an optimization, not a replacement for access control.
-   Retain and review existing indexes, including `doc_chunks.docId`;
    add indexes only after checking actual query patterns.

**Deliverable:** More selective queries and before/after query-volume
measurements.

### Phase 4 --- Improve document chunking and indexing

-   Test paragraph-aware chunk boundaries against the current 80/60
    word-window approach.
-   Preserve document ID, filename, page, chunk index and document
    version on every chunk.
-   Make the 600-chunk limit visible; do not silently imply that a
    truncated document was fully indexed.
-   Ensure document replacement/deletion removes or refreshes its old
    chunks.
-   Test PDF, DOCX, TXT, MD and CSV extraction, including empty,
    malformed, very large and scanned files.

**Deliverable:** Tested chunking/indexing behaviour with reliable source
metadata.

### Phase 5 --- Improve ranking and context selection

-   Establish a configurable maximum number of chunks and total context
    size.
-   Review the current threshold (`0.12`), top-six candidate scan and
    maximum-three selected results using the same evaluation questions.
-   Test title/keyword matches, department weighting, synonym mapping
    and duplicate-page handling.
-   Change one ranking rule at a time and compare retrieval quality.
-   Preserve source filenames and page references in results.

**Deliverable:** Measured ranking and context-selection improvements.

### Phase 6 --- Optional conversation context and advanced retrieval

-   Conversation history is saved, but the current `answer()` function
    does not use it. Add follow-up-question context only if it is part
    of the required scope.
-   If added, use a small recent window or compact summary, keep it
    separate from verified organizational records, and never allow it to
    bypass permissions.
-   Consider BM25, Atlas Search/Vector Search, embeddings or reranking
    only if evaluation shows that the existing lexical retrieval is
    insufficient.

**Deliverable:** A tested decision to implement or defer optional
features.

## 4. Security requirements

-   Apply current role, department, job-role and page-permission rules
    before retrieval.
-   Never share user-specific cached data between users.
-   Invalidate cached content after edits, deletion, approval changes or
    visibility changes.
-   Do not allow stale cached content to expose a document a user can no
    longer access.
-   Keep MongoDB credentials and JWT secrets out of source control and
    logs.
-   Preserve source IDs and metadata for traceability.

## 5. Evaluation and acceptance criteria

Run the same question set before and after each major change. Include
questions about profiles, managers, departments, assignments,
announcements, knowledge entries and uploaded files. Include users from
different departments/roles and questions that should return no result.

Track: - Median and p95 response time. - Number of MongoDB records and
chunks loaded. - Number of chunks tokenized and scored. - Retrieval
relevance and correct source selection. - Context size and duplicate
results. - Freshness after document/knowledge changes. - Unauthorized
retrievals (must remain zero).

**Definition of done:** The optimized system shows measurable reduction
in repeated processing or database work, maintains or improves retrieval
quality, reflects content/permission changes correctly, preserves source
citations, and passes the existing regression tests.

## 6. Suggested work order

1.  Re-run and record the existing test baseline.
2.  Map the chat and retrieval flow.
3.  Cache reusable static tokenization/index data with safe
    invalidation.
4.  Reduce MongoDB reads and unnecessary fields.
5.  Improve chunking and metadata handling.
6.  Tune ranking and context limits.
7.  Consider conversation history or advanced retrieval only if
    required.

## 7. First practical task

Start by running:

``` powershell
git status
git branch --show-current
python tests/run_tests.py
python rag/selftest.py
```

Then inspect `answer()` in `rag/engine.py` alongside `rag_context()` in
`routes/chat.py`. Before changing code, record how many knowledge
records, users, visible documents and chunks are loaded for a normal
user and an admin. This gives a concrete baseline for the first
optimization.
