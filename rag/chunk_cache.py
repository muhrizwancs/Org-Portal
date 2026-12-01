"""Version-stamped cache of document chunks, so a question does not re-read every chunk from MongoDB.

Safety rules (these are what make it safe to cache):
  * The cache never decides WHO may see a document. The caller computes the visible, indexed documents
    fresh from MongoDB on every request and only asks this cache for those documents' chunks.
  * Each entry is keyed by document id and stamped with (version, chunkCount, indexed) read from the
    CURRENT document record. If the file is replaced the version changes, so the old entry is ignored and
    re-read. Deleted or hidden documents are never requested, so they can never be returned.
  * Chunks hold shared document text only: nothing user-specific is stored.
  * Each worker process has its own copy; the stamp check keeps every copy correct.
Memory is bounded by RAG_CHUNK_CACHE_MAX (total chunks across all documents, default 20000).
"""
import os
import threading
from collections import OrderedDict

CHUNK_FIELDS = {"docId": 1, "page": 1, "n": 1, "text": 1}


def doc_stamp(doc):
    return (doc.get("version", 1), doc.get("chunkCount", 0), bool(doc.get("indexed")))


class ChunkCache:
    def __init__(self, max_chunks=None):
        self.max_chunks = max(100, int(max_chunks or os.getenv("RAG_CHUNK_CACHE_MAX", "20000") or 20000))
        self._entries = OrderedDict()          # doc_id -> (stamp, [chunk, ...])
        self._total = 0
        self._lock = threading.Lock()
        self.hits = self.misses = 0

    def get_many(self, db, docs):
        """Return {doc_id: [chunk, ...]} for the given (already authorized, indexed) document records."""
        out, missing = {}, []
        with self._lock:
            for d in docs:
                entry = self._entries.get(d["_id"])
                if entry and entry[0] == doc_stamp(d):
                    self._entries.move_to_end(d["_id"])
                    out[d["_id"]] = entry[1]
                    self.hits += 1
                else:
                    missing.append(d)
                    self.misses += 1
        if missing:
            fresh = {d["_id"]: [] for d in missing}
            for c in db.doc_chunks.find({"docId": {"$in": list(fresh)}}, CHUNK_FIELDS):
                fresh[c["docId"]].append({"page": c.get("page"), "n": c.get("n", 0), "text": c["text"]})
            with self._lock:
                for d in missing:
                    chunks = sorted(fresh[d["_id"]], key=lambda c: c["n"])
                    out[d["_id"]] = chunks
                    self._store(d["_id"], doc_stamp(d), chunks)
        return out

    def _store(self, doc_id, stamp, chunks):
        old = self._entries.pop(doc_id, None)
        if old:
            self._total -= len(old[1])
        if len(chunks) > self.max_chunks:       # too big to keep: serve it, but do not cache it
            return
        self._entries[doc_id] = (stamp, chunks)
        self._total += len(chunks)
        while self._total > self.max_chunks and self._entries:
            _, (_, dropped) = self._entries.popitem(last=False)
            self._total -= len(dropped)

    def invalidate(self, doc_id):
        with self._lock:
            old = self._entries.pop(doc_id, None)
            if old:
                self._total -= len(old[1])

    def clear(self):
        with self._lock:
            self._entries.clear()
            self._total = 0
            self.hits = self.misses = 0

    def stats(self):
        with self._lock:
            return {"documents": len(self._entries), "chunks": self._total, "max_chunks": self.max_chunks,
                    "hits": self.hits, "misses": self.misses}


chunk_cache = ChunkCache()
