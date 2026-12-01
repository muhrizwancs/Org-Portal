# Org Portal (Flask) with a role-aware RAG assistant

A web app for an organization: **admins** and **users**. A built-in assistant (RAG) answers each person
according to their role, department, tasks and the company documents they may open, and shows the
**file and page** it used.

* **Backend:** Python + Flask, JWT login, hashed passwords
* **Database:** MongoDB Atlas (uploaded files are stored in Atlas too, using GridFS)
* **RAG:** runs fully inside the app. No OpenAI/Claude/other API calls and no external data.
* **UI:** plain HTML/CSS/JS (no build step), light and dark mode, works on phones

## Run it

1. Install Python 3.9 or newer.
2. Open `.env` and paste your Atlas string into `MONGODB_URI`
   (Atlas > Database > Connect > Drivers). Replace `<password>`, and keep a database name such as `/orgportal`.
   In Atlas > Network Access, allow your IP address.
3. In this folder run:
   ```
   python -m venv .venv
   source .venv/bin/activate        # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   python app.py
   ```
4. Open http://localhost:3000 and sign in with `ADMIN_EMAIL` / `ADMIN_PASSWORD` from `.env`
   (the first admin is created automatically and becomes the **super admin**).

**Upgrading from the first version?** Just `pip install -r requirements.txt` again (adds `pypdf`) and start the app.
Your users, passwords, knowledge and assignments are kept. On first start the app adds employee IDs,
makes your oldest admin the super admin, and switches on *My Tasks*, *Announcements* and *Chat history* once for existing users.

**Try it without a database:** `python tests/demo_server.py` starts the portal with sample data in memory.
Sign in as `boss@org.com` / `BossPass123!` (admin) or `sara@org.com` / `Password123!` (HR user).

## Pages and who can open them

Admins define reusable job roles under **Job roles**, including a department and default page access. The portal starts with software-house templates for Software Engineer, QA Engineer, DevOps Engineer, Project Manager, UI/UX Designer, HR Specialist, Finance Officer and Sales Executive. Admins can edit these or add their own, and can mark any role as a starter role to badge it and group it separately in the user role picker. When creating a non-admin user, the admin selects a defined job role; its title, department, and access are assigned together.

| Page | Access setting | What it does |
|---|---|---|
| Dashboard | Dashboard | Role, department, assigned/pending tasks, documents available, latest announcements (admins also see org numbers) |
| Assistant | always | Chat with suggested questions, source chips, thumbs up/down. Saved chats on the left if *Chat history* is on |
| My Tasks | My Tasks | Board (Assigned / In Progress / Completed) with priority, due date, progress. People update their own status |
| Announcements | Announcements | Policies, holiday notices, company updates, training. Can target one department and be pinned |
| Documents | Document Center | Search and download handbooks, policies, forms. Admin uploads, replaces (new version), deletes; each document can be limited to selected job roles as well as a department |
| Requests | Requests | Leave / access / training / equipment requests with a Submitted > Admin review > Approved/Rejected flow |
| Profile | always | Name, employee ID, role, department, manager, joining date (admin edits them) |
| Account | always | Change password |
| Notifications (bell) | always | New task, announcement, document update, password change, request decisions |

Admin only: **Approvals** (decide requests), **Team tasks**, **Users**, **Knowledge**, **Feedback**, **Analytics**.

## Roles

Job roles are organization-defined templates, separate from account types. Assigning one supplies a user's job title, department, and default feature access; documents may also be assigned to one or more job roles.

* **Super admin:** the first admin. Approves or rejects knowledge entries written by other admins, and can promote
  other super admins (there is always at least one).
* **Admin:** manages users, access, tasks, announcements, documents and requests. Knowledge entries start as
  *draft* or *pending* until the super admin approves them.
* **User:** uses the pages the admin switched on.

## How the RAG works (`rag/engine.py`)

1. For every question a corpus is built for that person only, **before** any matching happens:
   * approved knowledge entries (audience `all`, or `admin` for admins)
   * live records: profile, manager and department, tasks, announcements and holidays, documents available
   * text pieces of documents they are allowed to see (company-wide, department-scoped, or assigned to their job role),
     only if they have *Document Center* access
   * admins also get a live organization overview
2. The question and documents are embedded with a concept-aware TF-IDF vector (synonyms collapse to shared concepts).
3. The closest pieces by cosine similarity are returned. Entries for the asker's **own department are boosted**
   and other departments' entries are down-weighted, so an HR employee asking about leave gets the HR answer first.
4. Answers from files end with `Source: HR_Policy_2026.pdf, page 12` and show a source chip.

The starter library includes searchable samples across every Document Center category: handbook, policy, form, guide,
and other reference material. They are assigned to relevant starter job roles; the Document Center and assistant
enforce the same access. These are illustrative templates, not legal or regulatory advice, and should be reviewed
and adapted by the organization before use.

Documents: PDF (needs `pypdf`, already in `requirements.txt`), Word `.docx` and `.txt/.md/.csv` are read.
Word files have no fixed pages, so they are cited by file name only. Other types (xlsx, pptx, images) can be
downloaded but are not searched. Scanned PDFs without selectable text are stored but not searchable.

"Ask about me" works because tasks, manager, department, documents and announcements are read live from the database
on every question.

## Knowledge approval workflow

`draft` > `pending` > `approved` / `rejected`. Only **approved** entries are used by the assistant.
The super admin's own entries are approved immediately. Authors are notified of decisions.

## Customize

* Pages/features users can be granted: `permissions.py`
* Departments, announcement/document/request categories, task priorities: `constants.py`
* Starter roles: `role_presets.py` (existing role customizations are not overwritten)
* Starter policy text and role assignments: `rag/seed_documents.py` and `rag/sample_documents/`
* Starting knowledge: `rag/seed_knowledge.py` (bump `SEED_VERSION` to refresh built-in entries on the next start)
* Synonyms and matching: `GROUPS` in `rag/engine.py`

## Performance and caching

Two caches avoid repeating work. Neither one decides who may see anything; access is still computed from MongoDB
on every question, before retrieval.

* **Term cache (`rag/engine.py`)** keeps the tokenized form of *shared* text (knowledge entries, document chunks),
  keyed by the exact text. Edited text is a different key, so it can never be stale. Personal records (profile,
  manager, tasks) are never cached. IDF statistics are still computed per question from the authorized corpus, so
  scores are identical with or without the cache. Size: `RAG_TOKEN_CACHE_SIZE` (default 10000 entries).
* **Chunk cache (`rag/chunk_cache.py`)** keeps document chunks so they are not re-read from MongoDB on every
  question. Each entry is stamped with the document's version, chunk count and indexed flag; replacing a file
  changes the stamp, so old chunks are never served. Only documents the person is allowed to see are requested.
  Size: `RAG_CHUNK_CACHE_MAX` (default 20000 chunks).
* Each worker process has its own caches. The version stamp keeps every copy correct.
* MongoDB reads are selective: only approved knowledge for the person's audience, only the account fields needed
  for the admin overview (never password hashes), and only the chunk fields retrieval uses.

Chunks are cut on sentence/line boundaries (about 80 words, one sentence of overlap). A file is limited to 600
chunks; if a file is longer, the admin sees a note on the document that later content is not searchable.

## Measuring retrieval

`python rag/evaluate.py` runs a fixed question set through the real routes for five different job roles and reports
document hit rate, correct refusals, **unauthorized retrievals (must be 0)** and latency.
`python rag/evaluate.py --scale 40` adds 40 synthetic documents (about 6,000 chunks) to measure latency at size.
Run it before and after any retrieval change. Add your own questions to `CASES` in `rag/evaluate.py`.

## Production

```
pip install -r requirements-prod.txt
gunicorn -w 2 -b 0.0.0.0:8000 wsgi:app
```

`wsgi.py` connects to MongoDB, seeds data and refuses to start with a missing, default or short `JWT_SECRET`
(`python app.py` applies the same check). `GET /api/health` reports liveness and database reachability.
Login attempts are throttled per IP address and per account (in memory, per worker). Put the app behind HTTPS.

## Tests

`python tests/run_tests.py` runs end-to-end checks of the real routes (access control, department and job-role
isolation, citations, approvals, upgrade from v1) against an in-memory stand-in for MongoDB. No database needed.
`python rag/selftest.py` prints retrieval results for sample questions. `python rag/evaluate.py` measures retrieval
quality, access isolation and latency (see above).

## Notes

* Start with `python app.py` (not `flask run`), because startup connects to Atlas and creates the first admin.
* "Questions (24 h)" in Analytics is a rolling 24 hours, so it does not depend on time zones. The daily chart uses
  the browser's local days.
* Retrieval runs in memory over the pieces the asker may see. Tokenized text and document chunks are cached
  (see "Performance and caching"), which keeps a question around 50 ms with ~6,000 pieces in the in-memory test
  database. For libraries far beyond tens of thousands of pieces, move retrieval to a vector database.
* *View reports, Edit reports, Manage projects, Billing* are still access flags only; no pages exist for them.
* Free Atlas clusters hold 512 MB, which includes uploaded files.
* For production: serve over HTTPS (for example behind nginx or a host such as Render), use a strong
  `JWT_SECRET`, and run with gunicorn (see "Production").
