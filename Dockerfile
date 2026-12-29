# MahilaSakhi FastAPI RAG Microservice Dockerfile
# Build lightweight (TF-IDF fallback): docker build -t mahilasakhi-rag .
# Build full (FAISS + Qdrant + PDF)  : docker build --build-arg INSTALL_RAG_EXTRAS=1 -t mahilasakhi-rag:full .
FROM python:3.11-slim

ARG INSTALL_RAG_EXTRAS=0

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    RETRIEVER_MODE=vector \
    ABSTENTION_ENABLED=true \
    PORT=8000

WORKDIR /app

# Core backend dependencies (always installed)
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --upgrade pip && pip install -r backend/requirements.txt

# Optional dense retrieval / vector store / PDF extras
COPY requirements-rag.txt ./requirements-rag.txt
RUN if [ "$INSTALL_RAG_EXTRAS" = "1" ]; then \
        pip install -r requirements-rag.txt; \
    fi

# Copy only required service code and knowledge assets (no secrets, frontend, or notebooks)
COPY backend/rag_service.py ./backend/rag_service.py
COPY backend/v3 ./backend/v3
COPY backend/knowledge/chunks.json ./backend/knowledge/chunks.json
COPY scripts/ingest_docs.py ./scripts/ingest_docs.py

# Run as non-root user
RUN useradd --create-home --shell /bin/bash appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; p=os.environ.get('PORT','8000'); urllib.request.urlopen(f'http://127.0.0.1:{p}/health', timeout=3)" || exit 1

CMD ["sh", "-c", "uvicorn backend.rag_service:app --host 0.0.0.0 --port ${PORT:-8000}"]
