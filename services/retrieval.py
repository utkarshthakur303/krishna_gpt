"""
Retrieval service — thin public interface over the ChromaDB vector store.

Import this module from routes; do not import vector_store directly.
"""

from services.vector_store import get_relevant_passages

__all__ = ["get_relevant_passages"]
