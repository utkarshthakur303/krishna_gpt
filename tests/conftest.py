import os, sys, pathlib, tempfile, pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session")
def indexed_store():
    """Build the index once into a throwaway dir, outside the repo."""
    tmp = tempfile.mkdtemp(prefix="krishna-test-chroma-")
    os.environ["KRISHNA_CHROMA_DIR"] = tmp
    import importlib
    import services.vector_store as vs
    importlib.reload(vs)
    vs.build_index(force=True)
    return vs
