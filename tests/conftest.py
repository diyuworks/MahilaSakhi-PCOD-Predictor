"""Pytest bootstrap: preload faiss on Windows before stdout capture to prevent
STATUS_INVALID_HANDLE (0xc0000008) during lazy native DLL initialization.
Skipped silently when optional `requirements-rag.txt` is not installed.
"""
try:
    import faiss  # noqa: F401
except ImportError:
    pass
