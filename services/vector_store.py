"""
Vector store service — ChromaDB-backed semantic retrieval for Bhagavad Gita verses.

The index location is configurable through ``KRISHNA_CHROMA_DIR`` so deployments
keep it outside the repository. This matters: the repo carries a stale,
vector-less ``.chroma_db/chroma.sqlite3``, and trusting a non-empty row count
there makes retrieval silently return nothing.
"""

import json
import os
from pathlib import Path

import chromadb
from chromadb.utils import embedding_functions

# ── Paths ──────────────────────────────────────────────────────────────────────
_REPO_ROOT = Path(__file__).resolve().parent.parent
_DATA_PATH = _REPO_ROOT / "bhagavad-gita.json"
_CHROMA_DIR = Path(os.getenv("KRISHNA_CHROMA_DIR") or (_REPO_ROOT / ".chroma_db"))

# ── Embedding function (Chroma's built-in ONNX MiniLM) ─────────────────────────
_EMBED_FN = embedding_functions.DefaultEmbeddingFunction()

# ── ChromaDB client + collection ───────────────────────────────────────────────
_client = chromadb.PersistentClient(path=str(_CHROMA_DIR))
_collection = _client.get_or_create_collection(
    name="gita_verses",
    embedding_function=_EMBED_FN,
    metadata={"hnsw:space": "cosine"},
)

# The shipped dataset misspells this key. Accept both spellings so a corrected
# dataset keeps working.
_ENGLISH_KEYS = ("Enlgish Translation", "English Translation")

_INDEX_READY = False

_PROBE_QUERY = "duty devotion and the nature of the self"


def _english(verse: dict) -> str:
    for key in _ENGLISH_KEYS:
        value = verse.get(key)
        if value:
            return value
    return ""


def _needs_rebuild() -> bool:
    """True when the store is empty, or holds rows whose vectors are unusable."""
    try:
        if _collection.count() == 0:
            return True
        result = _collection.query(
            query_texts=[_PROBE_QUERY], n_results=1, include=["metadatas"]
        )
        return not result.get("metadatas", [[]])[0]
    except Exception as exc:                                  # noqa: BLE001
        print(f"[vector_store] probe failed ({exc}); will rebuild")
        return True


def _mark_ready(count: int) -> int:
    global _INDEX_READY
    _INDEX_READY = count > 0
    return count


def build_index(force: bool = False) -> int:
    """
    Index every verse, returning the collection's document count.

    Rebuilds when ``force`` is set, when the collection is empty, or when a
    probe query finds nothing — the last case is what defeats the stale
    committed sqlite file.
    """
    if not force and not _needs_rebuild():
        return _mark_ready(_collection.count())

    with _DATA_PATH.open("r", encoding="utf-8") as f:
        verses = json.load(f)

    documents, ids, metadatas = [], [], []

    for verse in verses:
        english = _english(verse)

        # Embedded text is English-only: the MiniLM model is English-centric,
        # so mixing Devanagari into the same vector dilutes the signal.
        doc = " ".join(
            part for part in (
                verse.get("Chapter", ""),
                verse.get("Verse", ""),
                verse.get("Title", ""),
                english,
            ) if part
        ).strip()

        ids.append(str(verse.get("S.No.", len(ids) + 1)))
        documents.append(doc)
        metadatas.append({
            "chapter": verse.get("Chapter", "").replace("Chapter ", "Ch."),
            "verse": verse.get("Verse", "").replace("Verse ", ""),
            "sanskrit": verse.get("Sanskrit Anuvad", ""),
            "hindi": verse.get("Hindi Anuvad", ""),
            "english": english,
        })

    _collection.upsert(documents=documents, ids=ids, metadatas=metadatas)
    return _mark_ready(_collection.count())


def index_ready() -> bool:
    """True when retrieval is known to be usable."""
    return _INDEX_READY


def ensure_index() -> bool:
    """Build the index if needed, without ever raising.

    A failure here must NOT propagate out of module import: the bot would never
    start, and systemd's Restart=always would turn that into a permanent
    10-second crash loop. Running un-grounded is bad, but being down is worse,
    and index_ready() lets callers and the verifier see the difference.
    """
    global _INDEX_READY
    try:
        count = build_index()
        _INDEX_READY = count > 0
        if _INDEX_READY:
            print(f"[vector_store] index ready with {count} verses")
        else:
            print("[vector_store] WARNING: index is empty; retrieval disabled")
    except Exception as exc:                                  # noqa: BLE001
        _INDEX_READY = False
        print(f"[vector_store] ERROR: index unavailable ({exc}); "
              "continuing without scripture grounding")
    return _INDEX_READY


ensure_index()


def get_relevant_passages(query: str, k: int = 1) -> str:
    """Return the most semantically relevant Gita passage(s) as plain text."""
    if not _INDEX_READY:
        return ""
    results = _collection.query(
        query_texts=[query],
        n_results=k,
        include=["metadatas"],
    )

    metadatas = results.get("metadatas", [[]])[0]
    if not metadatas:
        return ""

    m = metadatas[0]
    ref = f"Chapter {m.get('chapter', '')} Verse {m.get('verse', '')}".strip()
    sanskrit = (m.get("sanskrit") or "").strip()
    english = (m.get("english") or "").strip()

    return f"{ref}\nSanskrit: {sanskrit}\nEnglish: {english}"
