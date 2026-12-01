"""Assistant chat, saved conversations (chat history) and thumbs-up/down feedback."""
import logging
import time
import uuid

from flask import Blueprint, g, jsonify, request

import core
from core import (
    auth_required,
    fail,
    has_perm,
    is_admin,
    iso,
    norm_question,
    now,
    oid,
    visible_announcements,
    visible_documents,
)
from rag.chunk_cache import chunk_cache
from rag.engine import answer, cache_stats

bp = Blueprint("chat", __name__)
logger = logging.getLogger("app.chat")
MAX_MESSAGES_PER_CHAT = 200

# Only the fields retrieval needs are read from MongoDB (never password hashes or other account secrets).
KNOWLEDGE_FIELDS = {"title": 1, "keywords": 1, "text": 1, "audience": 1, "department": 1, "status": 1}
ORG_OVERVIEW_FIELDS = {"name": 1, "role": 1, "jobTitle": 1, "department": 1, "permissions": 1,
                       "assignments": 1, "active": 1}


def knowledge_for(user):
    """Approved knowledge this person's audience may read. The engine re-checks both rules, so this
    database filter only reduces what is loaded; it is not the access-control boundary."""
    audiences = ["all", None] + (["admin"] if is_admin(user) else [])
    return list(core.db.knowledge.find({"status": "approved", "audience": {"$in": audiences}}, KNOWLEDGE_FIELDS))


def rag_context(user):
    """Everything the assistant may use for THIS person, filtered before retrieval.
    A page the person has no access to is passed as None so the assistant says so instead of leaking it."""
    ctx = {
        "manager": None,
        "announcements": None,
        "documents": None,
        "chunks": [],
    }

    if user.get("managerId"):
        m = core.db.users.find_one({"_id": user["managerId"]})
        if m:
            ctx["manager"] = {
                "name": m["name"],
                "email": m["email"],
                "jobTitle": m.get("jobTitle", ""),
            }

    if has_perm(user, "view_announcements"):
        ctx["announcements"] = visible_announcements(user)

    if has_perm(user, "access_documents"):
        docs = visible_documents(user)

        ctx["documents"] = [
            {
                "title": d["title"],
                "category": d.get("category", ""),
                "filename": d["filename"],
                "department": d.get("department", "all"),
            }
            for d in docs
        ]

        # Visibility was decided above, fresh from MongoDB. The cache only supplies the chunks of those documents.
        indexed = [d for d in docs if d.get("indexed")]
        if indexed:
            chunks_by_doc = chunk_cache.get_many(core.db, indexed)

            for d in indexed:
                for c in chunks_by_doc.get(d["_id"], []):
                    ctx["chunks"].append({
                        "title": d["title"],
                        "file": d["filename"],
                        "page": c.get("page"),
                        "text": c["text"],
                        "department": d.get("department", "all"),
                    })

    return ctx


def _chat_summary(c):
    return {
        "id": str(c["_id"]),
        "title": c.get("title", "Chat"),
        "updatedAt": iso(c.get("updatedAt")),
        "count": len(c.get("messages", [])),
    }


def _ser_msg(m):
    return {
        "id": m["id"],
        "role": m["role"],
        "text": m["text"],
        "sources": m.get("sources", []),
        "feedback": m.get("feedback"),
        "ts": iso(m.get("ts")),
    }


@bp.post("/api/chat")
@auth_required()
def chat():
    request_started_at = now()
    request_started = time.perf_counter()

    d = request.get_json(silent=True) or {}
    message = str(d.get("message") or "").strip()[:500]

    if not message:
        return fail("Type a question first.")

    user = g.user

    # 1. Fetch knowledge
    knowledge_started = time.perf_counter()

    knowledge = knowledge_for(user)

    knowledge_fetch_ms = (
        time.perf_counter() - knowledge_started
    ) * 1000

    # 2. Fetch organization data (admin only)
    users_fetch_ms = 0.0
    all_users = None

    if is_admin(user):
        users_started = time.perf_counter()

        all_users = list(core.db.users.find({}, ORG_OVERVIEW_FIELDS))

        users_fetch_ms = (
            time.perf_counter() - users_started
        ) * 1000

    # 3. Build request-specific context
    context_started = time.perf_counter()

    ctx = rag_context(user)

    context_build_ms = (
        time.perf_counter() - context_started
    ) * 1000

    # 4. Run RAG retrieval
    rag_started = time.perf_counter()

    try:
        res = answer(message, user, knowledge, all_users, ctx)

    except Exception as exc:
        logger.error(
            "Chat retrieval failed timestamp=%s error_type=%s",
            request_started_at.isoformat(),
            type(exc).__name__,
        )
        raise

    rag_ms = (
        time.perf_counter() - rag_started
    ) * 1000

    # Total retrieval time, including data preparation
    retrieval_ms = (
        knowledge_fetch_ms
        + users_fetch_ms
        + context_build_ms
        + rag_ms
    )

    # 5. Collect context statistics
    document_count = len(ctx.get("documents") or [])
    chunk_count = len(ctx.get("chunks") or [])
    announcement_count = len(ctx.get("announcements") or [])

    cache = cache_stats()

    logger.info(
        "RAG metrics knowledge_count=%d users_count=%d "
        "document_count=%d chunk_count=%d announcement_count=%d "
        "knowledge_fetch_ms=%.2f users_fetch_ms=%.2f "
        "context_build_ms=%.2f rag_ms=%.2f cache_hits=%d cache_misses=%d",
        len(knowledge),
        len(all_users) if all_users is not None else 0,
        document_count,
        chunk_count,
        announcement_count,
        knowledge_fetch_ms,
        users_fetch_ms,
        context_build_ms,
        rag_ms,
        cache["hits"],
        cache["misses"],
    )

    # 6. Analytics log (always, even when this person has no chat history)
    core.db.questions.insert_one({
        "userId": user["_id"],
        "department": user.get("department", ""),
        "text": message,
        "norm": norm_question(message),
        "confidence": res["confidence"],
        "answered": res["confidence"] > 0,
        "createdAt": now(),
    })

    out = {
        **res,
        "messageId": uuid.uuid4().hex,
        "chatId": None,
    }

    # 7. Save chat history if the user has permission
    if has_perm(user, "chat_history"):
        t = now()

        umsg = {
            "id": uuid.uuid4().hex,
            "role": "user",
            "text": message,
            "ts": t,
        }

        bmsg = {
            "id": out["messageId"],
            "role": "bot",
            "text": res["answer"],
            "sources": res["sources"],
            "ts": t,
        }

        chat_doc = (
            core.db.chats.find_one({
                "_id": oid(d.get("chatId")),
                "userId": user["_id"],
            })
            if d.get("chatId")
            else None
        )

        if chat_doc:
            msgs = (
                chat_doc.get("messages", []) + [umsg, bmsg]
            )[-MAX_MESSAGES_PER_CHAT:]

            core.db.chats.update_one(
                {"_id": chat_doc["_id"]},
                {"$set": {"messages": msgs, "updatedAt": t}},
            )

            out["chatId"] = str(chat_doc["_id"])

        else:
            r = core.db.chats.insert_one({
                "userId": user["_id"],
                "title": message[:60],
                "messages": [umsg, bmsg],
                "createdAt": t,
                "updatedAt": t,
            })

            out["chatId"] = str(r.inserted_id)

    response = jsonify(out)

    # 8. Final request performance log
    logger.info(
        "Chat request completed timestamp=%s response_ms=%.2f "
        "retrieval_ms=%.2f status=%s answered=%s",
        request_started_at.isoformat(),
        (time.perf_counter() - request_started) * 1000,
        retrieval_ms,
        response.status_code,
        res["confidence"] > 0,
    )

    return response


@bp.get("/api/chats")
@auth_required(perm="chat_history")
def list_chats():
    chats = list(
        core.db.chats.find(
            {"userId": g.user["_id"]}
        ).sort("updatedAt", -1).limit(100)
    )

    return jsonify(chats=[_chat_summary(c) for c in chats])


@bp.get("/api/chats/<cid>")
@auth_required(perm="chat_history")
def get_chat(cid):
    c = core.db.chats.find_one({
        "_id": oid(cid),
        "userId": g.user["_id"],
    })

    if not c:
        return fail("Chat not found.", 404)

    return jsonify(
        chat={
            **_chat_summary(c),
            "messages": [
                _ser_msg(m) for m in c.get("messages", [])
            ],
        }
    )


@bp.delete("/api/chats/<cid>")
@auth_required(perm="chat_history")
def delete_chat(cid):
    core.db.chats.delete_one({
        "_id": oid(cid),
        "userId": g.user["_id"],
    })

    return jsonify(ok=True)


@bp.post("/api/feedback")
@auth_required()
def feedback():
    d = request.get_json(silent=True) or {}

    rating = d.get("rating")

    if rating not in ("up", "down"):
        return fail("Rating must be up or down.")

    msg_id = str(d.get("messageId") or "")[:64]
    chat_id = d.get("chatId")

    doc = {
        "userId": g.user["_id"],
        "userName": g.user["name"],
        "department": g.user.get("department", ""),
        "question": str(d.get("question") or "")[:500],
        "answer": str(d.get("answer") or "")[:800],
        "sources": [
            str(s)[:150] for s in (d.get("sources") or [])[:5]
        ],
        "rating": rating,
        "comment": str(d.get("comment") or "")[:500],
        "messageId": msg_id,
        "createdAt": now(),
    }

    existing = (
        core.db.feedback.find_one({
            "userId": g.user["_id"],
            "messageId": msg_id,
        })
        if msg_id
        else None
    )

    if existing:
        # Changing your mind replaces the earlier vote
        core.db.feedback.update_one(
            {"_id": existing["_id"]},
            {"$set": {
                "rating": rating,
                "createdAt": now(),
            }},
        )
    else:
        core.db.feedback.insert_one(doc)

    # Remember the vote inside the saved chat
    # so it still shows when the chat is reopened
    c = (
        core.db.chats.find_one({
            "_id": oid(chat_id),
            "userId": g.user["_id"],
        })
        if chat_id
        else None
    )

    if c and msg_id:
        for m in c.get("messages", []):
            if m["id"] == msg_id:
                m["feedback"] = rating

        core.db.chats.update_one(
            {"_id": c["_id"]},
            {"$set": {"messages": c["messages"]}},
        )

    return jsonify(ok=True)