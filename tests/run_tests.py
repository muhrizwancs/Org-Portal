"""End-to-end tests for the portal. No MongoDB or internet needed:  python tests/run_tests.py

Uses a tiny in-memory stand-in for pymongo (tests/fakes) so the real Flask routes can be exercised.
"""
import datetime as dt
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "fakes"))          # fake pymongo / bson / gridfs
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("JWT_SECRET", "test-secret")
os.environ["ADMIN_EMAIL"] = "boss@org.com"
os.environ["ADMIN_PASSWORD"] = "BossPass123!"

import app as portal                       # noqa: E402
from pymongo import MongoClient            # noqa: E402
from rag.seed_documents import SEED_DOCUMENTS  # noqa: E402

db = portal.init_db(client=MongoClient(), db_name="test")
client = portal.app.test_client()
passed = failed = 0


def check(name, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {name}")
    else:
        failed += 1
        print(f"  FAIL {name} {extra}")


def call(method, path, token=None, json=None, **kw):
    headers = {"Authorization": "Bearer " + token} if token else {}
    r = client.open(path, method=method, headers=headers, json=json, **kw)
    return r.status_code, (r.get_json(silent=True) or {}), r


def login(email, pw):
    c, d, _ = call("POST", "/api/auth/login", json={"email": email, "password": pw})
    assert c == 200, d
    return d["token"]


def mk_user(admin, name, email, dept, perms=None, **extra):
    body = {"name": name, "email": email, "password": "Password123!", "department": dept,
            "permissions": perms if perms is not None else ["view_dashboard", "view_tasks", "view_announcements",
                                                              "access_documents", "chat_history", "submit_requests"], **extra}
    c, d, _ = call("POST", "/api/admin/users", admin, body)
    assert c == 201, d
    return d["user"]


def make_pdf():
    pages = ["Human Resources Policy Handbook. Welcome to the company and its values.",
             "Working hours are nine to five from Monday to Friday with a one hour lunch break.",
             "Leave policy. Employees are entitled to 20 annual leaves every calendar year. Unused leave expires in March."]
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [" + b" ".join(
            f"{4 + i * 2} 0 R".encode() for i in range(len(pages))
        ) + f"] /Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, text in enumerate(pages):
        page_id = 4 + i * 2
        content_id = page_id + 1
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources "
            f"<< /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>".encode()
        )
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 72 750 Td ({escaped}) Tj ET".encode("ascii")
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")

    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj_id, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{obj_id} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref_offset = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF".encode())
    return bytes(pdf)


def make_docx(text):
    import zipfile
    from xml.sax.saxutils import escape

    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as docx:
        docx.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '</Types>',
        )
        docx.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '</Relationships>',
        )
        docx.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:p><w:r><w:t xml:space="preserve">'
            + escape(text)
            + '</w:t></w:r></w:p><w:sectPr/></w:body></w:document>',
        )
    return b.getvalue()


def upload(admin, title, dept, filename, data, category="Policy", ctype="application/octet-stream", role_ids=None):
    form = {
        "title": title, "department": dept, "category": category, "file": (io.BytesIO(data), filename, ctype)
    }
    if role_ids:
        form["jobRoleIds"] = role_ids
    return call("POST", "/api/admin/documents", admin, data=form, content_type="multipart/form-data")


def ask(token, q, chat_id=None):
    c, d, _ = call("POST", "/api/chat", token, {"message": q, "chatId": chat_id})
    assert c == 200, d
    return d


# ===================================================================== startup / migration
print("\nStartup")
admin_doc = db.users.find_one({"email": "boss@org.com"})
check("first admin is super admin with an employee id", admin_doc.get("superAdmin") and admin_doc["employeeId"] == "EMP-0001")
check("seed knowledge loaded and approved", db.knowledge.count_documents({"status": "approved"}) >= 15)
check("department-tagged seed entry", db.knowledge.find_one({"title": "How to request leave"})["department"] == "HR")
predefined_roles = {r["name"]: r for r in db.job_roles.find({"predefined": True})}
check("software-house starter roles are seeded", {"Software Engineer", "QA Engineer", "DevOps Engineer",
      "Project Manager", "UI/UX Designer", "HR Specialist", "Finance Officer", "Sales Executive"} <= set(predefined_roles))
seed_docs = list(db.documents.find({"seedKey": {"$exists": True}}))
check("sample documents are indexed and role-scoped",
      len(seed_docs) == len(SEED_DOCUMENTS) and all(d["indexed"] and d["jobRoleIds"] for d in seed_docs))
check("sample documents cover every Document Center category",
      {"Handbook", "Policy", "Form", "Guide", "Other"} <= {doc["category"] for doc in seed_docs})
portal.sync_seed_documents(db, portal.core.fs)
portal.sync_seed_job_roles(db)
check("starter roles and documents seed idempotently",
      db.job_roles.count_documents({"predefined": True}) == len(predefined_roles)
      and db.documents.count_documents({"seedKey": {"$exists": True}}) == len(SEED_DOCUMENTS))

A = login("boss@org.com", "BossPass123!")
c, me_data, _ = call("GET", "/api/me", A)
check("/api/me returns catalog, defaults and config", c == 200 and "view_tasks" in me_data["permissionCatalog"]
      and "HR" in me_data["config"]["departments"] and "view_dashboard" in me_data["defaultPerms"])
c, d, _ = call("POST", "/api/admin/job-roles", A, {
    "name": "Data Analyst", "department": "Operations", "permissions": ["view_dashboard"]})
custom_role_id = d.get("role", {}).get("id")
check("new custom job roles are not starter roles", c == 201 and not d["role"]["predefined"])
c, d, _ = call("PATCH", f"/api/admin/job-roles/{custom_role_id}", A, {"predefined": True})
check("custom job role can be marked as a starter role", c == 200 and d["role"]["predefined"])
c, d, _ = call("GET", "/api/admin/job-roles", A)
check("starter role marker is returned for user assignment grouping",
      next((r["predefined"] for r in d["roles"] if r["id"] == custom_role_id), False))
c, d, _ = call("PATCH", f"/api/admin/job-roles/{custom_role_id}", A, {"predefined": False})
check("starter role marker can be removed", c == 200 and not d["role"]["predefined"])

# ===================================================================== users / profile
print("\nUsers and profile")
boss_id = me_data["user"]["id"]
sara = mk_user(A, "Sara Khan", "sara@org.com", "HR", jobTitle="HR Executive", managerId=boss_id, joiningDate="2025-03-01")
omar = mk_user(A, "Omar Ali", "omar@org.com", "IT", jobTitle="Sysadmin")
ali = mk_user(A, "Ali Raza", "ali@org.com", "Sales", perms=[])          # no page access at all
check("employee ids are sequential", [sara["employeeId"], omar["employeeId"], ali["employeeId"]] == ["EMP-0002", "EMP-0003", "EMP-0004"])
check("manager name resolved", sara["managerName"] == "Organization Admin", sara["managerName"])
c, d, _ = call("POST", "/api/admin/users", A, {"name": "X", "email": "x@org.com", "password": "Password123!", "department": "Nope"})
check("unknown department rejected", c == 400)
c, d, _ = call("POST", "/api/admin/users", A, {"name": "X", "email": "sara@org.com", "password": "Password123!"})
check("duplicate email rejected", c == 409)
S, O, L = (login(e, "Password123!") for e in ("sara@org.com", "omar@org.com", "ali@org.com"))
c, d, _ = call("GET", "/api/me", S)
check("profile shows department, manager, joining date", d["user"]["department"] == "HR" and d["user"]["managerName"] and d["user"]["joiningDate"] == "2025-03-01")
c, _, _ = call("GET", "/api/admin/users", S)
check("user cannot list users (403)", c == 403)
c, _, _ = call("PATCH", f"/api/admin/users/{boss_id}", A, {"managerId": boss_id})
check("cannot be own manager", c == 400)

# ===================================================================== page access control
print("\nPage access (admin ticks who can see which page)")
for path in ("/api/tasks", "/api/announcements", "/api/documents", "/api/chats", "/api/requests", "/api/dashboard"):
    c, _, _ = call("GET", path, L)
    check(f"user with no access gets 403 on {path}", c == 403)
    c, _, _ = call("GET", path, S)
    check(f"user with access gets 200 on {path}", c == 200)
c, _, _ = call("GET", "/api/notifications", L)
check("notifications always available", c == 200)
call("PATCH", f"/api/admin/users/{ali['id']}", A, {"permissions": ["view_announcements"]})
c, _, _ = call("GET", "/api/announcements", L)
check("access applies immediately after admin saves", c == 200)
c, _, _ = call("GET", "/api/documents", L)
check("...and only for the ticked page", c == 403)

# ===================================================================== announcements
print("\nAnnouncements")
c, d, _ = call("POST", "/api/admin/announcements", A, {"title": "Eid holidays", "body": "Office closed 3 days for Eid.", "category": "Holiday notice", "department": "all"})
check("admin posts a holiday notice", c == 201)
ann_id = d["announcement"]["id"]
c, d, _ = call("POST", "/api/admin/announcements", A, {"title": "HR training", "body": "Compliance training for HR.", "category": "Training program", "department": "HR"})
c, d, _ = call("GET", "/api/announcements", S)
check("HR user sees both", len(d["announcements"]) == 2)
c, d, _ = call("GET", "/api/announcements", O)
check("IT user sees only the company-wide one", [a["title"] for a in d["announcements"]] == ["Eid holidays"])
c, d, _ = call("GET", "/api/notifications", S)
check("users were notified", d["unread"] == 2 and any("Eid" in n["text"] for n in d["items"]))
c, d, _ = call("GET", "/api/notifications", O)
check("department targeting applies to notifications", d["unread"] == 1)
c, _, _ = call("POST", "/api/admin/announcements", S, {"title": "t", "body": "b", "category": "New policy"})
check("user cannot post announcements", c == 403)
c, _, _ = call("POST", "/api/admin/announcements", A, {"title": "t", "body": "b", "category": "Bogus"})
check("bad category rejected", c == 400)
c, d, _ = call("PATCH", f"/api/admin/announcements/{ann_id}", A, {"pinned": True})
check("pin an announcement", c == 200 and d["announcement"]["pinned"])
c, d, _ = call("POST", "/api/notifications/read", S, {"all": True})
c, d, _ = call("GET", "/api/notifications", S)
check("mark all read", d["unread"] == 0)

# ===================================================================== documents + citations
print("\nDocument Center and RAG citations")
pdf = make_pdf()
c, d, _ = upload(A, "HR Policy 2026", "HR", "HR_Policy_2026.pdf", pdf, "Policy", "application/pdf")
check("upload PDF", c == 201 and d["document"]["indexed"] and d["document"]["chunkCount"] >= 3, d)
hr_doc = d["document"]["id"]
c, d, _ = upload(A, "IT Policy", "IT", "IT_Policy.docx", make_docx("VPN access requires a ticket approved by your manager. Use the company VPN client on all laptops."), "Policy")
check("upload DOCX is indexed", c == 201 and d["document"]["indexed"], d)
c, d, _ = upload(A, "Travel Form", "all", "travel_form.xlsx", b"PK\x03\x04 fake sheet", "Form")
check("non-searchable file stored, with a reason", c == 201 and not d["document"]["indexed"] and d["document"]["indexNote"])
c, d, _ = upload(A, "Evil", "all", "run.exe", b"MZ")
check("disallowed file type rejected", c == 400)
c, d, _ = upload(A, "Empty", "all", "e.txt", b"")
check("empty file rejected", c == 400)
c, d, _ = call("GET", "/api/documents", S)
check("HR user sees HR + company docs, not IT", sorted(x["title"] for x in d["documents"]) == ["HR Policy 2026", "Travel Form"])
c, d, _ = call("GET", "/api/documents", O)
check("IT user sees IT + company docs, not HR", sorted(x["title"] for x in d["documents"]) == ["IT Policy", "Travel Form"])
c, _, r = call("GET", f"/api/documents/{hr_doc}/download", S)
check("download works for the right department", c == 200 and r.data == pdf and "attachment" in r.headers["Content-Disposition"])
c, _, _ = call("GET", f"/api/documents/{hr_doc}/download", O)
check("download blocked for another department (404)", c == 404)
c, _, _ = call("GET", f"/api/documents/{hr_doc}/download", L)
check("download blocked without Document Center access", c == 403)

r = ask(S, "What is the leave policy?")
src = r["sources"][0]
check("answer cites file and page", src.get("file") == "HR_Policy_2026.pdf" and src.get("page") == 3, r["sources"])
check("answer text states the fact and a Source line", "20 annual leaves" in r["answer"] and "Source: HR_Policy_2026.pdf, page 3" in r["answer"], r["answer"][:200])
r = ask(O, "What is the leave policy?")
check("IT user never gets HR document text", "20 annual leaves" not in r["answer"] and not any(s.get("file") == "HR_Policy_2026.pdf" for s in r["sources"]))
r = ask(O, "How do I get VPN access?")
check("IT user gets the IT docx answer", any(s.get("file") == "IT_Policy.docx" for s in r["sources"]) and "VPN" in r["answer"], r["sources"])
r = ask(S, "How do I get VPN access?")
check("HR user cannot retrieve IT document text", not any(s.get("file") == "IT_Policy.docx" for s in r["sources"]))
call("PATCH", f"/api/admin/users/{sara['id']}", A, {"permissions": ["view_dashboard", "chat_history"]})
r = ask(S, "What is the leave policy?")
check("without Document Center access the assistant does not quote files", "20 annual leaves" not in r["answer"])
call("PATCH", f"/api/admin/users/{sara['id']}", A, {"permissions": ["view_dashboard", "view_tasks", "view_announcements", "access_documents", "chat_history", "submit_requests"]})

# replace a file = new version + notification
c, d, _ = call("PATCH", f"/api/admin/documents/{hr_doc}", A, data={
    "title": "HR Policy 2026", "department": "HR", "category": "Policy",
    "file": (io.BytesIO(make_docx("Leave policy. Employees get 25 annual leaves from 2027.")), "HR_Policy_2027.docx", "application/octet-stream")},
    content_type="multipart/form-data")
check("replacing a file bumps the version", c == 200 and d["document"]["version"] == 2 and d["document"]["filename"] == "HR_Policy_2027.docx", d)
r = ask(S, "What is the leave policy?")
check("assistant uses the new version only", "25 annual leaves" in r["answer"] and "20 annual leaves" not in r["answer"])
c, d, _ = call("GET", "/api/notifications", S)
check("'document updated' notification", any("Document updated" in n["text"] for n in d["items"]))

# ===================================================================== department-based knowledge
print("\nDepartment-based knowledge")
call("POST", "/api/admin/knowledge", A, {"title": "Overtime rules HR", "text": "HR overtime is paid at 1.5 times after approval.", "keywords": "overtime pay", "department": "HR"})
call("POST", "/api/admin/knowledge", A, {"title": "Overtime rules IT", "text": "IT overtime is compensated with time off in lieu.", "keywords": "overtime pay", "department": "IT"})
r = ask(S, "overtime pay rules")
check("HR employee gets the HR answer first", r["sources"][0]["title"] == "Overtime rules HR", r["sources"])
r = ask(O, "overtime pay rules")
check("IT employee gets the IT answer first", r["sources"][0]["title"] == "Overtime rules IT", r["sources"])

# ===================================================================== ask about me
print("\nAsk about me")
call("PATCH", f"/api/admin/users/{sara['id']}", A, {"assignments": [
    {"title": "Update leave tracker", "description": "Monthly refresh", "dueDate": "2020-01-01", "priority": "High", "status": "In Progress", "progress": 40},
    {"title": "Onboard new hire", "dueDate": "2999-01-01", "priority": "Low"}]})
r = ask(S, "Who is my manager?")
check("manager answer", "Organization Admin" in r["answer"], r["answer"][:150])
r = ask(S, "What are my pending tasks?")
check("task answer has priority, status, progress, overdue", "Update leave tracker" in r["answer"] and "High" in r["answer"] and "40%" in r["answer"] and "overdue" in r["answer"], r["answer"][:300])
r = ask(S, "What documents are relevant to my department?")
check("department documents answer", "HR Policy 2026" in r["answer"] and "Travel Form" in r["answer"] and "IT Policy" not in r["answer"], r["answer"][:300])
r = ask(S, "Show company holidays")
check("holidays come from Holiday notices", "Eid holidays" in r["answer"], r["answer"][:200])
r = ask(S, "What is my department?")
check("department answer", "HR" in r["answer"])
r = ask(A, "Who am I?")
check("identity questions still match the user's profile",
      r["confidence"] > 0 and any(s["title"] == "Your profile and role" for s in r["sources"]))
r = ask(S, "Who are you?")
check("assistant identity questions still match greeting knowledge",
      r["confidence"] > 0 and any(s["title"] == "Greeting and what the assistant does" for s in r["sources"]))
r = ask(S, "Show latest announcements")
check("announcements answer", "HR training" in r["answer"] and "Eid holidays" in r["answer"], r["answer"][:200])
r = ask(A, "who are the users")
check("admin still gets the org overview", any(s["title"].startswith("Organization overview") for s in r["sources"]))
r = ask(S, "who are the users")
check("user never gets the org overview", not any("overview" in s["title"].lower() for s in r["sources"]) and "Omar" not in r["answer"])
r = ask(S, "recipe for pizza")
check("unknown topic is honest", r["confidence"] == 0 and r["sources"] == [])
r = ask(A, "Who is hiring interns?")
check("unmatched who-question returns unavailable message",
      r["confidence"] == 0 and not r["sources"] and "could not find" in r["answer"].lower()
      and "Muhammad Rizwan" not in r["answer"], r["answer"][:200])

# ===================================================================== chat history
print("\nChat history")
r1 = ask(S, "What is my role?")
cid = r1["chatId"]
r2 = ask(S, "What can I use?", cid)
check("follow-up stays in the same chat", r2["chatId"] == cid)
c, d, _ = call("GET", "/api/chats", S)
check("chat is listed with a title", c == 200 and any(x["id"] == cid and x["title"] == "What is my role?" and x["count"] == 4 for x in d["chats"]), d)
c, d, _ = call("GET", f"/api/chats/{cid}", S)
check("chat can be reopened", len(d["chat"]["messages"]) == 4 and d["chat"]["messages"][1]["role"] == "bot")
c, _, _ = call("GET", f"/api/chats/{cid}", O)
check("another user cannot read it", c == 404)
c, _, _ = call("DELETE", f"/api/chats/{cid}", O)
c, _, _ = call("GET", f"/api/chats/{cid}", S)
check("another user cannot delete it", c == 200)
r = ask(L, "hello")
check("user without Chat history still gets answers, nothing saved", r["chatId"] is None and r["answer"])
r = ask(S, "hello", "0123456789abcdef01234567")
check("unknown chatId starts a new chat", r["chatId"] and r["chatId"] != "0123456789abcdef01234567")
c, _, _ = call("DELETE", f"/api/chats/{cid}", S)
c, _, _ = call("GET", f"/api/chats/{cid}", S)
check("delete chat", c == 404)

# ===================================================================== feedback
print("\nFeedback")
r = ask(S, "What is the leave policy?")
fb = {"rating": "up", "question": "What is the leave policy?", "answer": r["answer"], "sources": ["HR Policy 2026"], "messageId": r["messageId"], "chatId": r["chatId"]}
c, _, _ = call("POST", "/api/feedback", S, fb)
check("thumbs up", c == 200)
c, d, _ = call("GET", f"/api/chats/{r['chatId']}", S)
check("vote is saved inside the chat", [m for m in d["chat"]["messages"] if m["id"] == r["messageId"]][0]["feedback"] == "up")
call("POST", "/api/feedback", S, {**fb, "rating": "down"})
r3 = ask(O, "insurance benefits")
call("POST", "/api/feedback", O, {"rating": "down", "question": "insurance benefits", "answer": r3["answer"], "messageId": r3["messageId"]})
c, d, _ = call("GET", "/api/admin/feedback", A)
check("changing your vote replaces it (no duplicates)", c == 200 and d["up"] == 0 and d["down"] == 2, d)
c, d, _ = call("GET", "/api/admin/feedback?rating=down", A)
check("admin filters not-helpful answers", len(d["items"]) == 2 and d["items"][0]["question"])
c, _, _ = call("POST", "/api/feedback", S, {"rating": "meh"})
check("invalid rating rejected", c == 400)
c, _, _ = call("GET", "/api/admin/feedback", S)
check("feedback list is admin only", c == 403)

# ===================================================================== tasks
print("\nTask management")
c, d, _ = call("GET", "/api/tasks", S)
tasks = {t["title"]: t for t in d["tasks"]}
check("tasks carry priority, due date, status, progress, overdue", tasks["Update leave tracker"]["overdue"] and tasks["Update leave tracker"]["progress"] == 40 and tasks["Onboard new hire"]["status"] == "Assigned" and tasks["Onboard new hire"]["priority"] == "Low")
tid = tasks["Update leave tracker"]["id"]
c, d, _ = call("PATCH", f"/api/tasks/{tid}", S, {"progress": 100})
check("progress 100 completes the task", d["task"]["status"] == "Completed" and d["task"]["progress"] == 100 and d["task"]["completedAt"] and not d["task"]["overdue"])
c, d, _ = call("GET", "/api/notifications", A)
check("admin notified about completion", any("completed the task" in n["text"] for n in d["items"]))
c, d, _ = call("PATCH", f"/api/tasks/{tid}", S, {"status": "In Progress"})
check("re-opening a task", d["task"]["status"] == "In Progress" and d["task"]["progress"] == 10 and d["task"]["completedAt"] is None)
tid2 = tasks["Onboard new hire"]["id"]
c, d, _ = call("PATCH", f"/api/tasks/{tid2}", S, {"progress": 55})
check("moving the slider moves the card", d["task"]["status"] == "In Progress")
c, _, _ = call("PATCH", f"/api/tasks/{tid2}", S, {"progress": "abc"})
check("bad progress rejected", c == 400)
c, _, _ = call("PATCH", f"/api/tasks/{tid2}", O, {"progress": 5})
check("cannot touch someone else's task", c == 404)
c, d, _ = call("GET", "/api/admin/tasks", A)
check("admin sees all tasks", {t["userName"] for t in d["tasks"]} == {"Sara Khan"} and len(d["tasks"]) == 2)
c, d, _ = call("GET", "/api/notifications", S)
check("'new task assigned' notification", any("New task assigned" in n["text"] for n in d["items"]))

# ===================================================================== dashboard
print("\nDashboard")
c, d, _ = call("GET", "/api/dashboard", S)
check("user dashboard cards", d["department"] == "HR" and d["tasks"]["total"] == 2 and d["tasks"]["pending"] == 2 and d["documents"] == 2 and len(d["announcements"]) == 2 and "admin" not in d, d)
c, d, _ = call("GET", "/api/dashboard", A)
check("admin dashboard has organization numbers", d["admin"]["users"] == 4 and "pendingRequests" in d["admin"])

# ===================================================================== requests / approval
print("\nApproval workflow")
c, _, _ = call("POST", "/api/requests", S, {"type": "Leave", "title": "Family trip", "startDate": "2026-12-20"})
check("leave needs both dates", c == 400)
c, _, _ = call("POST", "/api/requests", S, {"type": "Leave", "title": "Family trip", "startDate": "2026-12-20", "endDate": "2026-12-10"})
check("end date before start rejected", c == 400)
c, d, _ = call("POST", "/api/requests", S, {"type": "Leave", "title": "Family trip", "details": "Wedding", "startDate": "2026-12-20", "endDate": "2026-12-24"})
rid = d["request"]["id"]
check("submit leave request", c == 201 and d["request"]["status"] == "Pending")
c, d, _ = call("POST", "/api/requests", S, {"type": "Equipment", "title": "New monitor"})
rid2 = d["request"]["id"]
c, d, _ = call("POST", "/api/requests", S, {"type": "Equipment", "title": "Cancel me"})
rid3 = d["request"]["id"]
c, _, _ = call("POST", "/api/requests", L, {"type": "Leave", "title": "x"})
check("no Requests access -> 403", c == 403)
c, d, _ = call("GET", "/api/notifications", A)
check("admin notified of new requests", sum(1 for n in d["items"] if "request from Sara" in n["text"]) == 3)
c, d, _ = call("GET", "/api/admin/requests?status=Pending", A)
check("admin sees pending requests", len(d["requests"]) == 3)
c, d, _ = call("PATCH", f"/api/admin/requests/{rid}", A, {"status": "Approved", "note": "Enjoy"})
check("approve with a note", c == 200 and d["request"]["status"] == "Approved" and d["request"]["adminNote"] == "Enjoy" and d["request"]["decidedByName"])
c, _, _ = call("PATCH", f"/api/admin/requests/{rid}", A, {"status": "Rejected"})
check("cannot decide twice", c == 400)
c, d, _ = call("PATCH", f"/api/admin/requests/{rid2}", A, {"status": "Rejected", "note": "Budget"})
c, _, _ = call("POST", f"/api/requests/{rid3}/cancel", S)
check("user cancels own pending request", c == 200)
c, _, _ = call("POST", f"/api/requests/{rid}/cancel", S)
check("cannot cancel a decided request", c == 400)
c, _, _ = call("POST", f"/api/requests/{rid3}/cancel", O)
check("cannot cancel someone else's request", c == 404)
c, d, _ = call("GET", "/api/notifications", S)
check("user notified of decisions", any("approved" in n["text"] and "Enjoy" in n["text"] for n in d["items"]) and any("rejected" in n["text"] for n in d["items"]))
c, _, _ = call("PATCH", f"/api/admin/requests/{rid}", S, {"status": "Approved"})
check("user cannot approve", c == 403)

# ===================================================================== knowledge approval
print("\nKnowledge approval workflow")
hr_admin = mk_user(A, "Second Admin", "admin2@org.com", "Management", role="admin")
A2 = login("admin2@org.com", "Password123!")
check("new admin is not a super admin", not hr_admin["superAdmin"])
c, d, _ = call("POST", "/api/admin/knowledge", A2, {"title": "Parking rules", "text": "Parking is allowed behind the building.", "keywords": "parking car", "department": "all"})
kid = d["entry"]["id"]
check("regular admin's entry starts as draft", d["entry"]["status"] == "draft")
r = ask(S, "parking rules")
check("drafts are not used by the assistant", "behind the building" not in r["answer"])
c, d, _ = call("PATCH", f"/api/admin/knowledge/{kid}", A2, {"action": "submit"})
check("submit -> pending", d["entry"]["status"] == "pending")
c, d, _ = call("GET", "/api/notifications", A)
check("super admin notified", any("waiting for approval" in n["text"] for n in d["items"]))
r = ask(S, "parking rules")
check("pending is not used either", "behind the building" not in r["answer"])
c, _, _ = call("PATCH", f"/api/admin/knowledge/{kid}", A2, {"action": "approve"})
check("a regular admin cannot approve their own entry", c == 403)
c, d, _ = call("PATCH", f"/api/admin/knowledge/{kid}", A, {"action": "approve", "note": "Looks good"})
check("super admin approves", c == 200 and d["entry"]["status"] == "approved" and d["entry"]["reviewedByName"])
r = ask(S, "parking rules")
check("approved entries are used", "behind the building" in r["answer"])
c, d, _ = call("GET", "/api/notifications", A2)
check("author notified of approval", any("approved" in n["text"] for n in d["items"]))
c, _, _ = call("DELETE", f"/api/admin/knowledge/{kid}", A2)
check("regular admin cannot delete live knowledge", c == 403)
c, d, _ = call("POST", "/api/admin/knowledge", A2, {"title": "Rejected one", "text": "Bad idea text here.", "submit": True})
kid2 = d["entry"]["id"]
check("'submit' on create goes straight to pending", d["entry"]["status"] == "pending")
c, d, _ = call("PATCH", f"/api/admin/knowledge/{kid2}", A, {"action": "reject", "note": "Not accurate"})
check("super admin rejects with a note", d["entry"]["status"] == "rejected" and d["entry"]["reviewNote"] == "Not accurate")
c, d, _ = call("PATCH", f"/api/admin/knowledge/{kid2}", A2, {"action": "submit"})
check("author can resubmit a rejected entry", d["entry"]["status"] == "pending")
c, _, _ = call("DELETE", f"/api/admin/knowledge/{kid2}", A2)
check("author can delete own pending entry", c == 200)
c, d, _ = call("POST", "/api/admin/knowledge", A, {"title": "Super entry", "text": "Published at once."})
check("super admin's own entries are approved immediately", d["entry"]["status"] == "approved")
c, d, _ = call("PATCH", f"/api/admin/users/{hr_admin['id']}", A, {"superAdmin": True})
check("super admin can promote another super admin", d["user"]["superAdmin"])
c, d, _ = call("PATCH", f"/api/admin/users/{boss_id}", A2, {"superAdmin": False})
check("...who can then demote", c == 200 and not d["user"]["superAdmin"])
c, _, _ = call("PATCH", f"/api/admin/users/{hr_admin['id']}", A2, {"superAdmin": False})
check("the last super admin cannot be removed", c == 400)
c, _, _ = call("DELETE", f"/api/admin/users/{hr_admin['id']}", A)
check("the last super admin cannot be deleted", c == 400)
call("PATCH", f"/api/admin/users/{boss_id}", A2, {"superAdmin": True})

# ===================================================================== analytics
print("\nAnalytics")
c, d, _ = call("GET", "/api/admin/analytics", A)
check("analytics shape", c == 200 and d["users"]["total"] == 5 and d["questions"]["total"] > 10 and d["questions"]["last24h"] > 10)
check("most asked questions counted", d["questions"]["top"][0]["count"] >= 2, d["questions"]["top"][:3])
check("unanswered questions listed", any("pizza" in q["question"] for q in d["questions"]["unanswered"]))
check("documents / feedback / requests / tasks / knowledge",
      d["documents"]["total"] == 3 + len(SEED_DOCUMENTS) and d["documents"]["searchable"] == 2 + len(SEED_DOCUMENTS)
      and d["feedback"]["down"] == 2 and d["requests"]["Approved"] == 1 and d["requests"]["Cancelled"] == 1
      and d["tasks"]["total"] == 2 and d["knowledge"]["approved"] >= 15)
check("active users tracked", d["users"]["active7d"] >= 4 and d["users"]["byDepartment"].get("HR") == 1)
c, _, _ = call("GET", "/api/admin/analytics", S)
check("analytics is admin only", c == 403)

# ===================================================================== job-role document access
print("\nJob-role document access")
hr_role_id = str(predefined_roles["HR Specialist"]["_id"])
engineer_role_id = str(predefined_roles["Software Engineer"]["_id"])
call("PATCH", f"/api/admin/users/{sara['id']}", A, {"jobRoleId": hr_role_id})
call("PATCH", f"/api/admin/users/{omar['id']}", A, {"jobRoleId": engineer_role_id})
upload_status, custom_doc, _ = upload(A, "HR role memo", "all", "hr_role_memo.txt",
                                      b"Only the HR Specialist role can read this internal memo.", role_ids=[hr_role_id])
hr_status, hr_data, _ = call("GET", "/api/documents", S)
engineer_status, engineer_data, _ = call("GET", "/api/documents", O)
download_status, _, _ = call("GET", f"/api/documents/{custom_doc['document']['id']}/download", O)
check("uploaded document accepts explicit role assignments",
      upload_status == 201 and custom_doc["document"]["jobRoleIds"] == [hr_role_id]
      and custom_doc["document"]["jobRoles"] == ["HR Specialist"])
check("uploaded role-only document is restricted to that job role",
      hr_status == 200 and engineer_status == 200
      and any(doc["id"] == custom_doc["document"]["id"] for doc in hr_data["documents"])
      and all(doc["id"] != custom_doc["document"]["id"] for doc in engineer_data["documents"])
      and download_status == 404)
hr_titles = {doc["title"] for doc in hr_data["documents"]}
engineer_titles = {doc["title"] for doc in engineer_data["documents"]}
check("documents assigned to a role are visible to that role",
      "Employee Records Handling Standard (Sample)" in hr_titles
      and "Secure Software Development Standard (Sample)" in engineer_titles)
check("role-scoped documents stay hidden from other roles",
      "Secure Software Development Standard (Sample)" not in hr_titles
      and "Employee Records Handling Standard (Sample)" not in engineer_titles)
inactive_status, _, _ = call("PATCH", f"/api/admin/job-roles/{hr_role_id}", A, {"active": False})
inactive_download, _, _ = call("GET", f"/api/documents/{custom_doc['document']['id']}/download", S)
check("deactivating a role revokes its document access", inactive_status == 200 and inactive_download == 404)
call("PATCH", f"/api/admin/job-roles/{hr_role_id}", A, {"active": True})
delete_status, _, _ = call("DELETE", f"/api/admin/job-roles/{hr_role_id}", A)
check("a role assigned to documents cannot be deleted", delete_status == 409)
secure_doc = db.documents.find_one({"seedKey": "secure-development"})
c, _, _ = call("GET", f"/api/documents/{str(secure_doc['_id'])}/download", S)
check("download enforces role assignment", c == 404)
r = ask(O, "How should engineers handle secrets in source code?")
check("assistant answers from role-assigned policy with a source",
      any(s.get("file") == "secure_software_development_standard.txt" for s in r["sources"])
      and "secrets" in r["answer"].lower(), r["answer"][:200])
r = ask(S, "How should engineers handle secrets in source code?")
check("assistant cannot retrieve policy text outside the assigned role",
      not any(s.get("file") == "secure_software_development_standard.txt" for s in r["sources"]))

# ===================================================================== misc security
print("\nSecurity and limits")
c, _, _ = call("GET", "/api/notifications")
check("no token -> 401", c == 401)
c, d, _ = call("POST", "/api/chat", S, json=None, data="x" * 300000, content_type="application/json")
check("oversized JSON body rejected", c == 413)
c, d, _ = call("GET", "/api/notifications", S)
unread = [n for n in d["items"] if not n["read"]]
check("(setup) Sara has an unread notification", len(unread) > 0)
call("POST", "/api/notifications/read", O, {"ids": [unread[0]["id"]]})
c, d, _ = call("GET", "/api/notifications", S)
check("cannot mark someone else's notifications read", [n for n in d["items"] if n["id"] == unread[0]["id"]][0]["read"] is False)
call("POST", "/api/notifications/read", S, {"ids": [unread[0]["id"]]})
c, d, _ = call("GET", "/api/notifications", S)
check("...but can mark your own", [n for n in d["items"] if n["id"] == unread[0]["id"]][0]["read"] is True)
c, _, _ = call("DELETE", f"/api/admin/documents/{hr_doc}", S)
check("user cannot delete documents", c == 403)
c, _, _ = call("DELETE", f"/api/admin/documents/{hr_doc}", A)
check("admin deletes a document and its index", c == 200 and db.doc_chunks.count_documents({"docId": __import__('bson').ObjectId(hr_doc)}) == 0)
r = ask(S, "What is the leave policy?")
check("deleted document no longer answers", "25 annual leaves" not in r["answer"])
c, _, _ = call("DELETE", f"/api/admin/users/{sara['id']}", A)
check("deleting a user removes their chats and notifications", db.chats.count_documents({"userId": __import__('bson').ObjectId(sara['id'])}) == 0 and db.notifications.count_documents({"userId": __import__('bson').ObjectId(sara['id'])}) == 0)
c, _, _ = call("POST", "/api/auth/login", json={"email": "sara@org.com", "password": "Password123!"})
check("deleted user cannot sign in", c == 401)
c, _, _ = call("GET", "/api/me", S)
check("deleted user's token stops working", c == 401)

# ===================================================================== migration from the first version
print("\nUpgrade from the first version of the portal")
legacy_user = {"name": "Old Timer", "email": "old@org.com", "role": "user", "jobTitle": "Clerk", "passwordHash": portal.hash_pw("Password123!"),
               "permissions": ["view_reports"], "active": True, "createdAt": dt.datetime(2025, 1, 1),
               "assignments": [{"id": "a1", "title": "Old task", "description": "from v1", "assignedAt": dt.datetime(2025, 2, 2)}]}
db.users.insert_one(legacy_user)
db.knowledge.insert_one({"title": "Legacy note", "text": "Old knowledge without a status.", "audience": "all", "system": False, "createdAt": dt.datetime(2025, 1, 1)})
db.meta.delete_one({"_id": "pages_v1"})
portal.migrate(db)
old = db.users.find_one({"email": "old@org.com"})
check("legacy user gets an employee id", old["employeeId"].startswith("EMP-"))
check("legacy user gets the new pages once", {"view_tasks", "view_announcements", "chat_history", "view_reports"} <= set(old["permissions"]))
check("legacy knowledge counts as approved", db.knowledge.find_one({"title": "Legacy note"})["status"] == "approved")
OLD = login("old@org.com", "Password123!")
c, d, _ = call("GET", "/api/tasks", OLD)
check("legacy tasks get defaults", d["tasks"][0]["priority"] == "Medium" and d["tasks"][0]["status"] == "Assigned" and d["tasks"][0]["progress"] == 0)
r = ask(OLD, "legacy note old knowledge")
check("legacy knowledge is searchable", "Old knowledge" in r["answer"])
c, d, _ = call("GET", "/api/me", OLD)
check("naive datetimes from Mongo are sent as UTC", d["user"]["createdAt"].endswith("+00:00"), d["user"]["createdAt"])
portal.migrate(db)
check("migration is idempotent", db.users.find_one({"email": "old@org.com"})["permissions"].count("view_tasks") == 1)
db.meta.update_one({"_id": "seed"}, {"$set": {"version": 0}})
before = db.knowledge.count_documents({})
portal.sync_seed_knowledge(db)
check("seed refresh does not duplicate or touch admin-written entries", db.knowledge.count_documents({}) == before and db.knowledge.find_one({"title": "Parking rules"})["system"] is False)

# ===================================================================== maturity: caching, queries, hardening
print("\nRetrieval caching and selective queries")
import bson                                                    # noqa: E402
from rag import engine as rag_engine                           # noqa: E402
from rag.chunk_cache import ChunkCache, chunk_cache            # noqa: E402
from rag.extract import chunk_pages_report                     # noqa: E402
from routes import auth_users as auth_routes, chat as chat_routes  # noqa: E402

DOC_PERMS = ["view_dashboard", "view_tasks", "view_announcements", "access_documents", "chat_history"]
eve = mk_user(A, "Eve IT", "eve@org.com", "IT", DOC_PERMS)
frank = mk_user(A, "Frank HR", "frank@org.com", "HR", DOC_PERMS)
EVE, FRANK = login("eve@org.com", "Password123!"), login("frank@org.com", "Password123!")

c, d, _ = upload(A, "Zebra Policy", "all", "zebra.txt", b"The zebra protocol requires quarterly crimson badges for every visitor.", ctype="text/plain")
zebra = d["document"]["id"]
r = ask(EVE, "what does the zebra protocol require")
check("new company-wide document is found", "crimson badges" in r["answer"], r["answer"][:120])
r2 = ask(EVE, "what does the zebra protocol require")
check("repeat question gives the same answer from cache", r2["answer"] == r["answer"])
check("chunk cache holds the document after the first question", chunk_cache.stats()["documents"] >= 1)

c, d, _ = call("PATCH", f"/api/admin/documents/{zebra}", A, data={
    "title": "Zebra Policy", "department": "all", "category": "Policy",
    "file": (io.BytesIO(b"The zebra protocol now requires monthly emerald passes."), "zebra.txt", "text/plain")},
    content_type="multipart/form-data")
r = ask(EVE, "what does the zebra protocol require")
check("replaced file is reflected immediately (no stale cached chunks)", "emerald passes" in r["answer"] and "crimson" not in r["answer"], r["answer"][:120])

call("PATCH", f"/api/admin/documents/{zebra}", A, data={"title": "Zebra Policy", "department": "HR", "category": "Policy"},
     content_type="multipart/form-data")
r = ask(EVE, "what does the zebra protocol require")
check("document moved to another department is hidden at once (cache cannot leak it)", "emerald" not in r["answer"] and r["confidence"] == 0, r["answer"][:120])
r = ask(FRANK, "what does the zebra protocol require")
check("the department that owns it still finds it", "emerald passes" in r["answer"])

call("DELETE", f"/api/admin/documents/{zebra}", A)
r = ask(FRANK, "what does the zebra protocol require")
check("deleted document is gone for everyone immediately", "emerald" not in r["answer"])

# the term cache keys on text, never holds personal records, and never changes scores
before = rag_engine.cache_stats()["misses"]
ask(EVE, "what is my role")
ask(EVE, "what is my role")
keys = " ".join(rag_engine._CACHE.keys())
check("personal records (name, email) are never stored in the shared cache", "eve@org.com" not in keys and "Eve IT" not in keys)
rag_engine.clear_cache()
u = db.users.find_one({"email": "eve@org.com"})
k = list(db.knowledge.find({"status": "approved", "audience": "all"}))
cold = rag_engine.answer("how do I reset my password", u, k)
warm = rag_engine.answer("how do I reset my password", u, k)
check("cached and uncached scoring give identical answers", cold["answer"] == warm["answer"] and cold["confidence"] == warm["confidence"])
check("second pass hits the cache", rag_engine.cache_stats()["hits"] > 0)

# chunk cache unit: a new version re-reads the chunks
cc, fake_doc = ChunkCache(max_chunks=1000), {"_id": bson.ObjectId(), "version": 1, "chunkCount": 1, "indexed": True}
db.doc_chunks.insert_one({"docId": fake_doc["_id"], "page": 1, "n": 0, "text": "old text"})
check("chunk cache reads from the database first", cc.get_many(db, [fake_doc])[fake_doc["_id"]][0]["text"] == "old text")
db.doc_chunks.update_one({"docId": fake_doc["_id"]}, {"$set": {"text": "new text"}})
check("same version is served from the cache", cc.get_many(db, [fake_doc])[fake_doc["_id"]][0]["text"] == "old text")
check("new version is re-read", cc.get_many(db, [{**fake_doc, "version": 2}])[fake_doc["_id"]][0]["text"] == "new text")
small = ChunkCache(max_chunks=100)
for i in range(3):
    did = bson.ObjectId()
    db.doc_chunks.insert_many([{"docId": did, "page": None, "n": n, "text": f"t{n}"} for n in range(60)])
    small.get_many(db, [{"_id": did, "version": 1, "chunkCount": 60, "indexed": True}])
check("chunk cache stays within its size limit", small.stats()["chunks"] <= 100)

# only what retrieval needs is read from MongoDB
check("non-approved and admin-only knowledge is not even loaded for users",
      all(x["status"] == "approved" and x.get("audience", "all") != "admin" for x in chat_routes.knowledge_for({"role": "user"})))
check("admins also load admin-audience knowledge", any(x.get("audience") == "admin" for x in chat_routes.knowledge_for({"role": "admin"})))
seen, orig_find = [], db.users.find
db.users.find = lambda flt=None, projection=None: (seen.append((flt, projection)), orig_find(flt, projection))[1]
ask(A, "who are the users")
db.users.find = orig_find
scans = [p for f, p in seen if not f]          # whole-collection reads (the organization overview)
check("admin chat reads accounts with a projection that excludes password hashes",
      len(scans) == 1 and scans[0] and "passwordHash" not in scans[0] and "email" not in scans[0], seen)

print("\nChunking")
txt = "Alpha rule applies here. Beta rule applies there! Is gamma rule optional? Delta rule is final. " * 40
ch, truncated = chunk_pages_report([(1, txt)], size=30, step=20)
check("chunks start and end on sentence boundaries", all(c["text"].rstrip()[-1] in ".!?" and c["text"][0].isupper() for c in ch))
check("chunks stay near the size limit", max(len(c["text"].split()) for c in ch) <= 30)
check("consecutive chunks overlap by a sentence", ch[0]["text"].split(". ")[-1] in ch[1]["text"] or ch[0]["text"][-12:] in ch[1]["text"])
ch, truncated = chunk_pages_report([(1, txt)], size=30, step=20, max_chunks=3)
check("truncation is reported, not hidden", truncated and len(ch) == 3)
ch_all, truncated = chunk_pages_report([(1, txt)], size=30, step=20, max_chunks=10_000)
check("no truncation flag when everything fits", not truncated)
check("pages keep their page numbers", {c["page"] for c in chunk_pages_report([(1, "One. Two."), (2, "Three. Four.")])[0]} == {1, 2})
big = " ".join(f"Sentence {i} states a distinct fact number {i}." for i in range(9000)).encode()
c, d, _ = upload(A, "Huge file", "all", "huge.txt", big, ctype="text/plain")
check("a file over the chunk limit tells the admin that part is not indexed",
      c == 201 and d["document"]["chunkCount"] == 600 and "not searchable" in d["document"].get("indexNote", ""), d["document"].get("indexNote"))
call("DELETE", f"/api/admin/documents/{d['document']['id']}", A)

print("\nHardening")
c, d, r_ = call("GET", "/api/health")
check("health endpoint reports ok without auth", c == 200 and d.get("status") == "ok")
check("security headers are set", r_.headers.get("X-Content-Type-Options") == "nosniff" and r_.headers.get("X-Frame-Options") == "DENY")
c, d, r_ = call("GET", "/api/me", EVE)
check("API responses are not cached by browsers or proxies", "no-store" in (r_.headers.get("Cache-Control") or ""))

errs, warns = portal.check_config({"MONGODB_URI": "mongodb+srv://u:p@c.example.net/db", "JWT_SECRET": "x" * 40, "ADMIN_PASSWORD": "Str0ng-and-unique!"})
check("a safe configuration passes the startup check", not errs and not warns, (errs, warns))
errs, _ = portal.check_config({"MONGODB_URI": "mongodb+srv://u:p@c.example.net/db", "JWT_SECRET": "change-me-to-a-long-random-string"})
check("default JWT secret stops startup", any("JWT_SECRET" in e for e in errs))
errs, _ = portal.check_config({"MONGODB_URI": "mongodb+srv://u:p@c.example.net/db", "JWT_SECRET": "short"})
check("short JWT secret stops startup", any("too short" in e for e in errs))
errs, _ = portal.check_config({"MONGODB_URI": "mongodb+srv://<username>:<password>@<cluster>/db", "JWT_SECRET": "x" * 40})
check("placeholder database string stops startup", any("MONGODB_URI" in e for e in errs))
_, warns = portal.check_config({"MONGODB_URI": "mongodb+srv://u:p@c/db", "JWT_SECRET": "x" * 40})
check("default admin password is flagged", any("ADMIN_PASSWORD" in w for w in warns))

auth_routes._fails.clear()
for _ in range(auth_routes.MAX_FAILS):
    call("POST", "/api/auth/login", json={"email": "eve@org.com", "password": "wrong-password"})
c, _, _ = call("POST", "/api/auth/login", json={"email": "eve@org.com", "password": "Password123!"})
check("repeated failures lock guessing, even with the right password", c == 429)
auth_routes._fails.clear()
auth_routes._fails["acct:other@org.com"].extend([__import__("time").time()] * auth_routes.MAX_FAILS)
c, _, _ = call("POST", "/api/auth/login", json={"email": "eve@org.com", "password": "Password123!"})
check("one account's failures do not lock other accounts", c == 200)
auth_routes._fails.clear()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)