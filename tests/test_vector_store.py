"""Task 1 — retrieval correctness and configurable index location."""
import json, os, pathlib, importlib, tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _verse(idx):
    with (ROOT / "bhagavad-gita.json").open(encoding="utf-8") as f:
        return json.load(f)[idx]


def test_index_contains_all_verses(indexed_store):
    assert indexed_store._collection.count() == 700


def test_english_query_retrieves_its_own_verse(indexed_store):
    """The real proof English is embedded: a verse's own English text must
    retrieve that verse. With only Hindi embedded this lands on noise."""
    v = _verse(200)                      # Chapter 4, Verse 4.40
    probe = v["Enlgish Translation"][:160]
    out = indexed_store.get_relevant_passages(probe, k=1)
    assert "4.40" in out, f"expected verse 4.40, got: {out[:200]!r}"


def test_retrieved_passage_is_not_empty(indexed_store):
    out = indexed_store.get_relevant_passages("I am afraid of death", k=1)
    assert out.strip() != ""
    assert any(c.isascii() and c.isalpha() for c in out)


def test_index_dir_honours_env(indexed_store):
    assert os.environ["KRISHNA_CHROMA_DIR"] in str(indexed_store._CHROMA_DIR)


def test_committed_index_has_stale_low_quality_vectors():
    """The committed .chroma_db/chroma.sqlite3 carries 700 usable embeddings,
    so retrieval does NOT fail — but they were built before English was
    embedded, so they retrieve the wrong verse.

    This is why the bootstrap must force a rebuild rather than trust a
    non-empty store: the failure is bad answers, not an outage.
    """
    import shutil, subprocess, chromadb
    from chromadb.utils import embedding_functions

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="krishna-test-stale-"))
    blob = subprocess.run(
        ["git", "show", "origin/main:.chroma_db/chroma.sqlite3"],
        cwd=ROOT, capture_output=True, check=True).stdout
    (tmp / "chroma.sqlite3").write_bytes(blob)

    client = chromadb.PersistentClient(path=str(tmp))
    col = client.get_or_create_collection(
        "gita_verses",
        embedding_function=embedding_functions.DefaultEmbeddingFunction(),
        metadata={"hnsw:space": "cosine"})

    assert col.count() == 700, "committed store is populated, not empty"

    v = _verse(200)                                   # Chapter 4, Verse 4.40
    res = col.query(query_texts=[v["Enlgish Translation"][:160]],
                    n_results=1, include=["metadatas"])
    got = res["metadatas"][0][0].get("verse", "")
    assert got != "4.40", (
        "committed index unexpectedly retrieves the right verse; if the data "
        "was rebuilt, this guard is obsolete")


def test_needs_rebuild_detects_empty_collection(indexed_store):
    """The guard's empty branch: an emptied store must ask for a rebuild."""
    vs = indexed_store
    assert vs._needs_rebuild() is False, "freshly built store should be fine"
    vs._collection.delete(ids=[str(i) for i in range(1, 701)])
    try:
        assert vs._needs_rebuild() is True
    finally:
        vs.build_index(force=True)
