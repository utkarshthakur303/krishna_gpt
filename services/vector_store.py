"""
Vector store service — ChromaDB-backed semantic retrieval for Bhagavad Gita verses.

Initialized once at import time. No per-request loading.
"""

import json
from pathlib import Path

import chromadb
from chromadb.utils import embedding_functions


# ── Paths ──────────────────────────────────────────────────────────────────────
_DATA_PATH = Path(__file__).resolve().parent.parent / "bhagavad-gita.json"
_CHROMA_DIR = Path(__file__).resolve().parent.parent / ".chroma_db"

# ── Embedding function (default: Chroma's built-in sentence-transformers) ──────
_EMBED_FN = embedding_functions.DefaultEmbeddingFunction()

# ── ChromaDB client + collection ───────────────────────────────────────────────
_client = chromadb.PersistentClient(path=str(_CHROMA_DIR))

_collection = _client.get_or_create_collection(
    name="gita_verses",
    embedding_function=_EMBED_FN,
    metadata={"hnsw:space": "cosine"},
)


def _load_and_index() -> None:
    """Index all 700 verses if the collection is empty (runs once on first boot)."""
    if _collection.count() > 0:
        return  # Already indexed — skip

    with _DATA_PATH.open("r", encoding="utf-8") as f:
        verses = json.load(f)

    documents, ids, metadatas = [], [], []

    for verse in verses:
        # Combine all text fields into a single searchable document
        doc = (
            f"{verse.get('Chapter', '')} {verse.get('Verse', '')} "
            f"{verse.get('English Translation', '')} "
            f"{verse.get('Hindi Anuvad', '')}"
        ).strip()

        verse_id = str(verse.get("S.No.", len(ids) + 1))

        documents.append(doc)
        ids.append(verse_id)
        metadatas.append({
            "chapter": verse.get("Chapter", "").replace("Chapter ", "Ch."),
            "verse":   verse.get("Verse", "").replace("Verse ", ""),
            "sanskrit": verse.get("Sanskrit Anuvad", ""),
            "hindi": verse.get("Hindi Anuvad", ""),
            "english": verse.get("Enlgish Translation", ""),
        })

    # Batch upsert for performance
    _collection.upsert(documents=documents, ids=ids, metadatas=metadatas)
    print(f"[vector_store] Indexed {len(documents)} Gita verses into ChromaDB.")


# ── Run indexing at import time ─────────────────────────────────────────────────
_load_and_index()


def get_relevant_passages(query: str, k: int = 1) -> str:
    """
    Return the single most semantically relevant Gita passage for the query.
    Output is plain text ≤50 tokens, safe to inject directly into the prompt.
    """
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
    sanskrit = m.get('sanskrit', '').strip()
    english = m.get('english', '').strip()
    
    return f"{ref}\nSanskrit: {sanskrit}\nEnglish: {english}"
