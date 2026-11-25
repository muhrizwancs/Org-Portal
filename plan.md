# Context Optimization Plan

## Organization Portal --- `feature1` Branch

**Project:** Org-Portal\
**Backend:** Python / Flask\
**Database:** MongoDB Atlas\
**Retrieval:** Custom Python RAG implementation\
**Frontend:** HTML, CSS and JavaScript\
**Plan status:** Proposed --- implementation has not started

------------------------------------------------------------------------

## 1. Purpose

This document defines a practical, staged plan for improving context
retrieval and context handling in the existing Organization Portal.

The goal is to make the system retrieve information that is more
relevant, current, permission-safe and efficient, while reducing
unnecessary database reads and repeated processing.

This plan is based on the existing implementation inspected in:

-   `rag/engine.py`
-   `rag/extract.py`
-   `routes/chat.py`
-   `core.py`
-   `app.py`
-   `requirements.txt`

The implementation should preserve the current application architecture
wherever practical. We should measure the existing system before
introducing new dependencies or replacing the retrieval approach.

## 2. What "context optimization" means in this project

In this project, context optimization means improving the information
selected and prepared for a user's question.

It includes:

1.  Retrieving relevant information rather than passing or processing
    unnecessary content.
2.  Keeping frequently changing organizational information fresh.
3.  Avoiding repeated processing of unchanged documents.
4.  Keeping context within a sensible size.
5.  Improving ranking, chunking, filtering and deduplication.
6.  Preserving user-role and department access restrictions.
7.  Measuring retrieval quality and performance before and after
    changes.

### Important architectural clarification

The current implementation is a custom retrieval and answer-composition
system. It selects text from available sources and combines that content
into a response. It does not currently send the retrieved context to an
external generative LLM to produce an answer.

Therefore, the first phase should optimize the existing retrieval
pipeline. Integrating an LLM, embeddings service or vector database is
not a prerequisite and should only be considered later if evaluation
demonstrates a clear need.

## 3. Existing system: current understanding

### 3.1 Retrieval engine --- `rag/engine.py`

The engine currently contains:

-   Custom concept groups and synonym handling.
-   Tokenization and basic stemming.
-   TF-IDF-style vector construction.
-   Cosine similarity scoring.
-   Dynamic document construction through `build_live_docs()`.
-   A main `answer()` function that filters, ranks and selects relevant
    content.

The current `answer()` flow rebuilds document tokens, document-frequency
information, IDF values and vectors for each question. This repeated
work is a major optimization opportunity.

The engine also applies relevance thresholds, selects a limited number
of candidates and removes some duplicate chunks from the same file/page.

### 3.2 Document extraction and chunking --- `rag/extract.py`

Current supported extraction includes PDF, DOCX, TXT, MD and CSV files.

Current chunking uses a sliding window with:

-   Chunk size: 80 words.
-   Step: 60 words.
-   Approximate overlap: 20 words.
-   Maximum: 600 chunks.

Potential concerns:

-   A fixed word count may split a paragraph or section at an
    inconvenient point.
-   The maximum chunk count may cause the end of a large document to be
    omitted.
-   Chunk metadata and source references must remain attached throughout
    retrieval.
-   Unsupported file formats should be clearly identified as not
    searchable.

### 3.3 Chat route --- `routes/chat.py`

The chat route currently:

-   Builds user-specific RAG context.
-   Loads knowledge records from MongoDB for each chat request.
-   Retrieves document chunks for documents visible to the user.
-   Calls the retrieval engine.
-   Records analytics.
-   Saves conversation history when the user has the relevant
    permission.

Conversation history is stored, but the current retrieval answer
function does not use that history as conversational context.

### 3.4 Authorization and visibility --- `core.py`

The project applies role- and department-based visibility rules to
documents and announcements.

These restrictions are essential. Optimization must not cause a user to
retrieve content they are not authorized to see.

### 3.5 Application setup --- `app.py`

The application creates several MongoDB indexes. Existing indexes and
query patterns should be reviewed before adding more indexes or changing
database access patterns.

## 4. Goals and non-goals

### Goals

-   Improve retrieval relevance.
-   Reduce repeated CPU work for unchanged content.
-   Reduce unnecessary MongoDB reads and candidate processing.
-   Improve chunk quality and preserve source metadata.
-   Keep dynamic information fresh.
-   Maintain role- and department-based access control.
-   Make performance and retrieval quality measurable.
-   Keep the implementation understandable and maintainable.

### Non-goals for the initial implementation

-   Rewriting the application or replacing Flask.
-   Introducing a paid external LLM API.
-   Immediately replacing the current retrieval engine with a vector
    database.
-   Adding embeddings or a reranker before measuring the existing
    baseline.
-   Passing an entire conversation history or all organizational
    documents into every request.
-   Changing the user interface unless a backend improvement requires a
    small, justified UI change.

## 5. Proposed implementation phases

The phases below are deliberately ordered. Complete and verify each
phase before moving to the next.

### Phase 0 --- Repository safety and baseline

**Purpose:** Establish a safe starting point and understand how the
current system behaves.

Tasks:

1.  Confirm the active branch and working-tree status.
2.  Pull the latest changes from the intended branch.
3.  Create a dedicated feature branch for context optimization.
4.  Inspect the repository's actual test files and existing test
    instructions.
5.  Install dependencies using the project's documented setup.
6.  Configure environment variables locally without committing secrets.
7.  Run the application and existing tests, if available.
8.  Record baseline behaviour for a small set of representative
    questions.
9.  Record response latency and any errors.

Deliverables:

-   A clean feature branch.
-   A record of the existing test commands and baseline results.
-   A small baseline query set.

Acceptance criteria:

-   The application starts in the local environment.
-   Existing tests have been run or any blockers are documented.
-   No secrets or local environment files are committed.
-   Baseline questions and observed results are recorded.

### Phase 1 --- Map and document the current retrieval flow

**Purpose:** Understand the current code before changing it.

Tasks:

1.  Trace the `/api/chat` request through `routes/chat.py`.
2.  Trace how `rag_context()` obtains user-specific information.
3.  Understand `build_live_docs()` in `rag/engine.py`.
4.  Understand tokenization, stemming and concept mapping.
5.  Understand `embed()` and `cosine()`.
6.  Trace how `answer()` filters, ranks, selects and returns sources.
7.  Trace how documents are extracted, chunked and stored.
8.  Identify where role and department authorization is enforced.
9.  Identify database queries that load all records or chunks
    unnecessarily.

Deliverables:

-   A simple architecture/data-flow diagram.
-   A list of expensive operations and database reads.
-   A list of dynamic versus relatively static data sources.

Acceptance criteria:

-   The developer can explain how a question becomes a set of retrieved
    sources.
-   Authorization boundaries are documented.
-   No optimization is implemented without understanding its effect on
    the flow.

### Phase 2 --- Create a retrieval evaluation baseline

**Purpose:** Avoid making changes based only on intuition.

Tasks:

1.  Prepare a small, representative set of questions.
2.  Include questions about profiles, managers, departments,
    assignments, announcements and uploaded documents.
3.  For each question, identify which source documents should be
    retrieved.
4.  Include questions with synonyms and alternative wording.
5.  Include questions that should return no result.
6.  Include tests for users with different roles and departments.
7.  Record retrieved sources, ranking, response time and context size.

Suggested baseline measurements:

-   Recall@K: how many expected relevant sources appear in the top K.
-   Precision@K: how many retrieved sources in the top K are relevant.
-   MRR: how highly the first relevant source is ranked.
-   nDCG@K: ranking quality when relevance has different grades.
-   Median and p95 retrieval latency.
-   Number of documents/chunks loaded and scored.
-   Number of tokens or words in selected context.
-   Duplicate source rate.
-   Permission-isolation test results.

Deliverables:

-   A repeatable evaluation query set.
-   A baseline results file or report.

Acceptance criteria:

-   The same evaluation set can be run after each optimization.
-   Quality and performance can be compared before and after a change.

### Phase 3 --- Separate reusable indexing work from per-request work

**Priority: High**

**Purpose:** Stop rebuilding representations for unchanged content on
every question.

Current concern:

The retrieval engine currently tokenizes documents and calculates
document-frequency/IDF information and vectors during each answer
operation.

Proposed approach:

1.  Identify which data is relatively static, such as approved knowledge
    records and indexed document chunks.
2.  Separate static corpus preparation from query-time retrieval.
3.  Build reusable tokenized representations and corpus statistics for
    static content.
4.  Persist the prepared index or cache it safely, depending on the
    current data model and deployment requirements.
5.  At query time, tokenize the question and compare it with the
    prepared representations.
6.  Keep dynamic records, such as a user's current profile, assignments
    and announcements, fresh at request time.
7.  Define index versioning and invalidation rules for document
    additions, edits, deletions and approval changes.
8.  Rebuild or update only the affected index data where practical.

Important safeguards:

-   Never cache authorization decisions as a substitute for checking
    current permissions.
-   Do not allow a stale index to expose deleted or newly restricted
    content.
-   Do not cache dynamic user-specific information across users.
-   Handle failed index rebuilds without silently serving corrupted
    index data.

Deliverables:

-   A documented static/dynamic data boundary.
-   A reusable indexing component.
-   Index invalidation or versioning behaviour.
-   Tests for updates, deletions and permission changes.

Acceptance criteria:

-   Unchanged static documents are not fully reprocessed for every
    question.
-   Updated documents become searchable according to the defined
    freshness rules.
-   Dynamic user information remains current.
-   Access-control tests continue to pass.

### Phase 4 --- Improve chunking and source metadata

**Priority: High**

**Purpose:** Ensure retrieved chunks contain coherent and traceable
information.

Tasks:

1.  Review the current 80-word chunk and 60-word step settings.
2.  Create sample documents containing short paragraphs, long
    paragraphs, headings, tables and multiple sections.
3.  Evaluate paragraph-aware or section-aware chunk boundaries.
4.  Preserve overlap where it helps maintain context across boundaries.
5.  Preserve metadata such as:
    -   Document ID.
    -   Original filename/title.
    -   Page number, where available.
    -   Section or heading, where available.
    -   Chunk index.
    -   Department/audience metadata, where applicable.
    -   Creation/update timestamp or document version.
6.  Make maximum-chunk truncation visible and measurable.
7.  Ensure extraction and chunking handle empty or malformed files
    safely.
8.  Keep unsupported file formats clearly marked as unavailable for text
    retrieval.

Do not assume that larger chunks or more overlap are always better. Test
different settings against the evaluation query set.

Deliverables:

-   Improved chunking implementation, if the tests justify it.
-   Preserved source metadata.
-   Tests for PDF, DOCX, TXT, MD and CSV extraction/chunking.

Acceptance criteria:

-   Chunks retain useful paragraph or section context.
-   Source references remain accurate.
-   Large-document truncation is not silent.
-   Retrieval quality is measured against the baseline.

### Phase 5 --- Reduce unnecessary database work

**Priority: High**

**Purpose:** Avoid loading and processing more data than the question
requires.

Tasks:

1.  Inspect MongoDB queries in `routes/chat.py` and related document
    routes.
2.  Identify where all knowledge records or all chunks for visible
    documents are loaded.
3.  Review current MongoDB indexes and query plans where possible.
4.  Filter records by visibility, status, department and other relevant
    metadata as early as safely possible.
5.  Retrieve only the fields needed for indexing or ranking.
6.  Consider targeted chunk retrieval or pagination when the corpus
    becomes large.
7.  Avoid duplicate reads within a single request.
8.  Add indexes only when query patterns and measurements justify them.

Security requirement:

Database filtering is an optimization, not a replacement for
authorization checks. The final retrieved candidates must still be
checked against the current user's permissions.

Deliverables:

-   More selective database access patterns.
-   Documented index/query changes.
-   Before-and-after database-read and latency measurements.

Acceptance criteria:

-   Unnecessary records/chunks are not loaded.
-   Query results respect role and department restrictions.
-   Relevant retrieval quality is not reduced.

### Phase 6 --- Improve ranking and context selection

**Priority: Medium to High**

**Purpose:** Select the most useful sources rather than simply returning
the highest lexical matches.

Tasks:

1.  Review the existing similarity threshold and top-result selection
    rules.
2.  Test exact phrase matching and title/heading matches.
3.  Consider small, explainable boosts for titles, headings and exact
    identifiers.
4.  Review concept/synonym mapping for false matches.
5.  Improve duplicate handling so repeated chunks do not crowd out
    distinct useful sources.
6.  Consider source diversity when multiple chunks from one document
    dominate.
7.  Introduce a configurable maximum number of chunks and maximum
    context words/tokens.
8.  Make ranking weights and thresholds configurable where appropriate.
9.  Record why a candidate was selected, at least in development/debug
    mode.

Possible later experiment:

-   Compare the current TF-IDF-style retrieval with BM25.
-   Consider hybrid lexical retrieval only if the evaluation set shows a
    meaningful improvement.

Do not add several ranking techniques simultaneously. Change one factor
at a time and measure its impact.

Deliverables:

-   A tested ranking and selection strategy.
-   Configurable retrieval limits.
-   Evaluation comparison against the baseline.

Acceptance criteria:

-   Relevant sources rank more consistently.
-   Duplicate content is reduced.
-   Context size is bounded.
-   No authorization regression occurs.

### Phase 7 --- Add context budgeting and optional compression

**Priority: Medium**

**Purpose:** Keep the selected context concise without losing
information needed to answer a question.

Tasks:

1.  Define a maximum context budget appropriate to the current response
    implementation.
2.  Rank candidates before selecting them.
3.  Include only the most relevant chunks that fit the budget.
4.  Avoid repeating the same facts across multiple chunks.
5.  Preserve essential names, dates, identifiers, conditions and source
    references.
6.  Compare simple truncation, sentence-level selection and extractive
    compression.
7.  Ensure compression does not change the meaning of organizational
    policies or factual records.

Because the current system does not use an external generative LLM, do
not introduce an LLM-based summarizer as a default requirement. Begin
with deterministic selection and deduplication.

Deliverables:

-   A bounded context-selection mechanism.
-   Tests for important facts and source attribution.

Acceptance criteria:

-   Context does not grow without limit.
-   Important facts and citations remain available.
-   Compression or selection does not introduce unsupported information.

### Phase 8 --- Conversation context (optional scope)

**Purpose:** Decide whether the chatbot should understand follow-up
questions.

Current behaviour:

Conversation history is stored, but it is not currently passed into the
retrieval answer function.

Example:

-   User: "Who is my manager?"
-   User: "Which department does he work in?"

The second question may need information from the previous turn to
resolve "he".

If multi-turn context is included in the instructor's scope, implement
it carefully:

1.  Confirm the existing chat-history schema and permissions.
2.  Load only a small, recent portion of the current user's
    conversation.
3.  Resolve references in follow-up questions where needed.
4.  Prefer a compact conversation summary over sending the entire
    history.
5.  Keep conversation context separate from authoritative organizational
    records.
6.  Never let conversation history override current authorization or
    verified database facts.
7.  Test follow-up questions, topic changes and incorrect assumptions.

Do not load all 200 stored messages into every retrieval request.

Deliverables:

-   A clear decision on whether multi-turn context is in scope.
-   If implemented, bounded and permission-safe conversation context.

Acceptance criteria:

-   Follow-up questions can be resolved in tested cases.
-   Old or unrelated conversation content does not dominate retrieval.
-   Current organizational records remain authoritative.

### Phase 9 --- Advanced retrieval experiments (optional)

Only consider these after the simpler phases have been measured.

Possible experiments:

1.  BM25 retrieval as an alternative or complement to the current
    TF-IDF-style method.
2.  MongoDB Atlas Search or Atlas Vector Search, if supported by the
    deployment and justified by scale.
3.  Embedding-based semantic retrieval.
4.  Hybrid lexical and semantic retrieval.
5.  Cross-encoder reranking of a limited candidate set.

A reranker usually evaluates a smaller candidate list after an initial
retrieval stage. It can improve ordering, but adds model execution cost
and latency.

Before adopting any advanced technique, compare:

-   Retrieval quality.
-   Latency.
-   Memory and CPU requirements.
-   Hosting/deployment complexity.
-   Operational cost.
-   Data privacy and security implications.

Deliverable:

-   An experiment report and a justified decision to adopt or reject
    each technique.

## 6. Security and correctness requirements

These requirements apply to every phase.

1.  Preserve role-based and department-based visibility.
2.  Re-check permissions using current user data.
3.  Do not share cached user-specific context between users.
4.  Ensure document updates, deletion, approval changes and visibility
    changes invalidate affected cached/indexed content.
5.  Do not allow conversation history to bypass document authorization.
6.  Keep MongoDB credentials and other secrets out of source control.
7.  Preserve source IDs and metadata so retrieved information can be
    traced.
8.  Fail safely if indexing or cache refresh fails.
9.  Log useful diagnostics without exposing private organizational
    content or secrets.
10. Test with multiple roles and departments, including users who must
    not see a particular document.

## 7. Testing strategy

Testing should happen continuously, not only at the end.

### Unit tests

Test:

-   Tokenization and stemming.
-   Concept/synonym mapping.
-   TF-IDF-style vector construction.
-   Cosine similarity.
-   Ranking and threshold behaviour.
-   Chunk boundaries and overlap.
-   Metadata preservation.
-   Deduplication.
-   Index invalidation.

### Integration tests

Test:

-   Chat route to retrieval engine.
-   MongoDB knowledge and chunk retrieval.
-   Document upload/update/delete and index refresh.
-   Announcement and assignment freshness.
-   Current role and department filtering.
-   Conversation-history permissions, if that phase is implemented.

### Evaluation tests

Use the same representative query set before and after each major
change.

Track:

  Category            Measurement
  ------------------- ------------------------------------------
  Retrieval quality   Recall@K, Precision@K, MRR, nDCG@K
  Speed               Median and p95 latency
  Processing          Documents/chunks loaded and scored
  Context             Selected chunks and context words/tokens
  Sources             Duplicate rate and source correctness
  Security            Unauthorized retrieval test failures
  Freshness           Time for changes to become searchable

Faithfulness and answer-relevance metrics are most applicable if a
generative answer model is introduced. For the current deterministic
answer composition, focus first on retrieval relevance, source
correctness and permission safety.

## 8. Suggested project structure after optimization

This is a conceptual target, not a requirement to create all these files
immediately. Adapt names to the existing repository conventions.

``` text
rag/
    engine.py              # Query-time retrieval and selection
    extract.py             # File extraction and chunking
    indexing.py            # Static corpus indexing/preparation
    ranking.py             # Ranking and candidate selection
    cache.py                # Cache/version invalidation, if needed
    evaluation.py           # Retrieval evaluation helpers
    config.py               # Retrieval settings, if appropriate
```

Avoid splitting files merely for the sake of creating more modules.
Extract responsibilities only when doing so makes the code easier to
test and maintain.

## 9. Recommended implementation order

    Order Phase                               Priority
  ------- ----------------------------------- --------------
        1 Repository safety and baseline      Required
        2 Understand current retrieval flow   Required
        3 Evaluation baseline                 Required
        4 Reusable static indexing            High
        5 Chunking and metadata               High
        6 Database query optimization         High
        7 Ranking and context selection       Medium--High
        8 Context budgeting/compression       Medium
        9 Conversation context                Optional
       10 Advanced retrieval experiments      Optional

## 10. Working method: how we will implement this plan

We will work through this document one phase at a time.

For each phase:

1.  Explain the concept in beginner-friendly terms.
2.  Identify the exact files and functions involved.
3.  Inspect the existing code before editing.
4.  Agree on the smallest change that achieves the objective.
5.  Implement one logical change at a time.
6.  Explain each important line and design decision.
7.  Run the relevant tests.
8.  Compare the result with the baseline.
9.  Review security and permission implications.
10. Mark the phase complete only after its acceptance criteria pass.

Do not skip ahead to embeddings, vector databases or LLM integration
before the current system has been measured and the simpler
optimizations have been evaluated.

## 11. Initial commands

Run these commands from the repository root in PowerShell. They inspect
the current state; they do not change project files.

``` powershell
git status
git branch --show-current
git log -5 --oneline
git ls-files "*test*" "*selftest*"
```

Before creating a feature branch, confirm that your working tree is
clean and that any local work is safely committed or backed up.

If the intended base branch is `feature1`, a feature branch can be
created with:

``` powershell
git switch feature1
git pull
git switch -c feat/context-optimization
```

Only run these branch commands after confirming that `feature1` is the
correct, up-to-date base branch and that you will not overwrite
uncommitted work.

## 12. Research references

These references inform the proposed techniques. They are starting
points for understanding the trade-offs, not instructions to adopt every
technology.

-   [Microsoft Learn --- Chunking phase in a RAG
    pipeline](https://learn.microsoft.com/en-us/azure/search/vector-search-how-to-chunk-documents)
-   [Microsoft Learn --- RAG and unstructured
    data](https://learn.microsoft.com/en-us/azure/search/retrieval-augmented-generation-overview)
-   [Microsoft Learn --- Advanced RAG
    techniques](https://learn.microsoft.com/en-us/azure/search/retrieval-augmented-generation-overview)
-   [Sentence Transformers --- Retrieve and
    Re-Rank](https://www.sbert.net/examples/sentence_transformer/applications/retrieve_rerank/README.html)
-   [MongoDB --- Hybrid
    Search](https://www.mongodb.com/docs/atlas/atlas-search/tutorial/hybrid-search/)
-   [Ragas --- RAG evaluation
    metrics](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/)

Check current product documentation before choosing a specific service
or dependency, since APIs and feature availability can change.

------------------------------------------------------------------------

## 13. Definition of done

The context optimization work can be considered complete when:

-   The original and optimized systems have been evaluated on the same
    query set.
-   Retrieval quality is maintained or improved.
-   Repeated processing and unnecessary database work are measurably
    reduced.
-   Chunk metadata and source attribution remain correct.
-   Context size is controlled.
-   Dynamic information remains fresh.
-   Role- and department-based access restrictions pass regression
    tests.
-   The implementation is documented and maintainable.
-   Any advanced technique adopted has a measured justification.
-   All relevant tests pass, or remaining limitations are explicitly
    documented.

**First task:** Complete Phase 0. We will then work through Phase 1
together, starting with `rag/engine.py`, and will not move to
implementation until the current flow is understood.
