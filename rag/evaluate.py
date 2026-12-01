"""Retrieval evaluation harness (no database or internet needed).

    python rag/evaluate.py              # quality + isolation + latency on the seeded sample library
    python rag/evaluate.py --scale 40   # also measure latency with 40 extra synthetic documents
    python rag/evaluate.py --json out.json

It drives the REAL Flask routes (login -> /api/chat) against the in-memory MongoDB stand-in, so
role/department/job-role filtering, chunk loading and ranking are all exercised together.

Reported metrics
  hit rate           expected source appears in the cited sources
  correct refusal    out-of-scope questions return no answer
  unauthorized       any cited file the asker is NOT allowed to open (must be 0)
  latency p50 / p95  end-to-end /api/chat time in milliseconds
Run it before and after a change and compare the numbers.
"""
import argparse
import json
import os
import random
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tests", "fakes"))   # fake pymongo / bson / gridfs
sys.path.insert(0, ROOT)
os.environ.setdefault("JWT_SECRET", "evaluation-secret-0123456789abcdef")
os.environ["ADMIN_EMAIL"] = "boss@org.com"
os.environ["ADMIN_PASSWORD"] = "BossPass123!"

import logging  # noqa: E402

import app as portal  # noqa: E402
from pymongo import MongoClient  # noqa: E402

portal.app.logger.setLevel(logging.WARNING)
logging.getLogger("app.chat").setLevel(logging.WARNING)

PW = "Password123!"
DEFAULT_PERMS = ["view_dashboard", "view_tasks", "view_announcements", "access_documents", "chat_history", "submit_requests"]

# (persona, question, expected file fragment or None, files that persona must NEVER be shown)
CASES = [
    ("engineer", "how should I handle secrets in source code", "secure_software", []),
    ("engineer", "do I need a peer review before merging changes", "secure_software", []),
    ("engineer", "what are the new project onboarding steps", "new_project_onboarding", []),
    ("engineer", "what is the rollback plan requirement for a release", None, ["qa_release"]),
    ("engineer", "can I approve my own expense claim", None, ["procurement"]),
    ("engineer", "how do I handle employee records retention", None, ["employee_records"]),
    ("qa", "what acceptance criteria are needed before implementation", "qa_release", []),
    ("qa", "must tests run in a non production environment", "qa_release", []),
    ("hr", "how long do we keep personnel files", "employee_records", []),
    ("hr", "can I send employee records to personal email", "employee_records", []),
    ("hr", "what is the privacy principle for personal information", "privacy_data", []),
    ("finance", "can I approve my own expense claim", "procurement", []),
    ("finance", "how do I verify changed payment instructions", "procurement", []),
    ("sales", "how do I request access to a system", "system_access", []),
    ("sales", "what does the handbook say about leave and time away", "employee_handbook", []),
    ("sales", "can I approve my own expense claim", None, ["procurement"]),
    ("engineer", "recipe for pizza", None, []),
    ("hr", "what is the capital of france", None, []),
]
PROFILE_CASES = [
    ("engineer", "what is my role", "Your profile and role"),
    ("engineer", "who is my manager", "Your manager and department"),
    ("engineer", "what are my tasks", "Your assignments and tasks"),
    ("engineer", "what can I use", "Your access and permissions"),
]
ROLE_FOR = {"engineer": ("Software Engineer", "IT"), "qa": ("QA Engineer", "IT"), "hr": ("HR Specialist", "HR"),
            "finance": ("Finance Officer", "Finance"), "sales": ("Sales Executive", "Sales")}


class Session:
    def __init__(self):
        self.db = portal.init_db(client=MongoClient(), db_name="eval")
        self.client = portal.app.test_client()
        self.tokens = {}
        self.admin = self._login("boss@org.com", "BossPass123!")
        roles = {r["name"]: r for r in self.db.job_roles.find()}
        for persona, (role_name, dept) in ROLE_FOR.items():
            body = {"name": persona.title(), "email": f"{persona}@org.com", "password": PW, "department": dept,
                    "permissions": DEFAULT_PERMS, "jobRoleId": str(roles[role_name]["_id"])}
            r = self.client.post("/api/admin/users", json=body, headers=self._h(self.admin))
            assert r.status_code == 201, r.get_json()
            self.tokens[persona] = self._login(f"{persona}@org.com", PW)

    def _login(self, email, pw):
        r = self.client.post("/api/auth/login", json={"email": email, "password": pw})
        assert r.status_code == 200, r.get_json()
        return r.get_json()["token"]

    @staticmethod
    def _h(token):
        return {"Authorization": "Bearer " + token}

    def ask(self, persona, question):
        token = self.admin if persona == "admin" else self.tokens[persona]
        t0 = time.perf_counter()
        r = self.client.post("/api/chat", json={"message": question}, headers=self._h(token))
        ms = (time.perf_counter() - t0) * 1000
        assert r.status_code == 200, r.get_json()
        return r.get_json(), ms

    def allowed_files(self, persona):
        """Ground truth, computed independently of the chat route: files this persona may open."""
        user = self.db.users.find_one({"email": f"{persona}@org.com"})
        role_id = user.get("jobRoleId")
        out = set()
        for d in self.db.documents.find():
            roles = d.get("jobRoleIds") or []
            if roles and role_id not in roles:
                continue
            if d.get("department", "all") not in ("all", "", user.get("department")):
                continue
            out.add(d["filename"])
        return out


def pct(values, p):
    if not values:
        return 0.0
    s = sorted(values)
    return s[min(len(s) - 1, int(round((p / 100) * (len(s) - 1))))]


def add_synthetic_documents(db, n_docs, chunks_each=150):
    rng = random.Random(7)
    vocab = [f"term{i}" for i in range(4000)] + "policy process review owner approval record evidence control access".split()
    for i in range(n_docs):
        doc_id = db.documents.insert_one({
            "title": f"Synthetic {i}", "category": "Other", "department": "all", "jobRoleIds": [],
            "filename": f"synthetic_{i}.txt", "indexed": True, "chunkCount": chunks_each,
            "createdAt": portal.core.now(), "uploadedBy": "eval", "version": 1}).inserted_id
        db.doc_chunks.insert_many([
            {"docId": doc_id, "page": None, "n": n, "text": " ".join(rng.choices(vocab, k=80))}
            for n in range(chunks_each)])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale", type=int, default=0, help="extra synthetic documents for the latency run")
    ap.add_argument("--runs", type=int, default=5, help="repetitions per question for latency")
    ap.add_argument("--json", help="write the metrics to this file")
    args = ap.parse_args()

    s = Session()
    hits = expected = refusals = refusal_total = unauthorized = 0
    failures, lat = [], []

    for persona, q, want, forbidden in CASES:
        res, ms = s.ask(persona, q)
        lat.append(ms)
        files = [src.get("file") for src in res["sources"] if src.get("file")]
        allowed = s.allowed_files(persona)
        bad = [f for f in files if f not in allowed or any(x in f for x in forbidden)]
        unauthorized += len(bad)
        if bad:
            failures.append(f"UNAUTHORIZED  [{persona}] {q!r} -> {bad}")
        if want:
            expected += 1
            if any(want in f for f in files):
                hits += 1
            else:
                failures.append(f"MISS          [{persona}] {q!r} expected *{want}* got {files or res['sources'] and [x['title'] for x in res['sources']] or 'no answer'}")
        elif not forbidden:
            refusal_total += 1
            if res["confidence"] == 0:
                refusals += 1
            else:
                failures.append(f"SHOULD-REFUSE [{persona}] {q!r} answered from {[x['title'] for x in res['sources']]}")

    profile_hits = 0
    for persona, q, title in PROFILE_CASES:
        res, ms = s.ask(persona, q)
        lat.append(ms)
        if res["sources"] and res["sources"][0]["title"] == title:
            profile_hits += 1
        else:
            failures.append(f"PROFILE MISS  [{persona}] {q!r} expected {title!r} got {[x['title'] for x in res['sources']]}")

    # same question again after the first pass: warm-path latency
    for _ in range(args.runs):
        for persona, q, *_ in CASES:
            lat.append(s.ask(persona, q)[1])

    out = {
        "document_hit_rate": f"{hits}/{expected}",
        "profile_hit_rate": f"{profile_hits}/{len(PROFILE_CASES)}",
        "correct_refusals": f"{refusals}/{refusal_total}",
        "unauthorized_retrievals": unauthorized,
        "latency_ms_p50": round(statistics.median(lat), 2),
        "latency_ms_p95": round(pct(lat, 95), 2),
        "chunks_in_sample_library": s.db.doc_chunks.count_documents({}),
    }

    if args.scale:
        add_synthetic_documents(s.db, args.scale)
        scaled = []
        for _ in range(args.runs):
            for persona, q, *_ in CASES[:6]:
                scaled.append(s.ask(persona, q)[1])
        out["scaled_chunks"] = s.db.doc_chunks.count_documents({})
        out["scaled_latency_ms_p50"] = round(statistics.median(scaled), 2)
        out["scaled_latency_ms_p95"] = round(pct(scaled, 95), 2)

    try:
        from rag.engine import cache_stats
        out["token_cache"] = cache_stats()
    except ImportError:
        pass

    print("\nRetrieval evaluation")
    print("-" * 56)
    for k, v in out.items():
        print(f"{k:28s} {v}")
    if failures:
        print("\nDetails")
        for f in failures:
            print("  " + f)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump({**out, "failures": failures}, fh, indent=2)
    return 1 if unauthorized else 0


if __name__ == "__main__":
    sys.exit(main())
