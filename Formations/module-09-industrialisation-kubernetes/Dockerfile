# Module 9 — RAG d'astreinte industrialisé : API HTTP, ingestion, bascule bleu-vert.
# Contexte de construction : ce dossier (Formations/module-09-industrialisation-kubernetes).
FROM python:3.12-slim

ARG VERSION=1.0.0
LABEL org.opencontainers.image.title="ia-projects/module-09" \
      org.opencontainers.image.description="Module 9 — API RAG, ingestion et bascule bleu-vert" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.source="https://github.com/ngatcheu/IA_projects"

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /bin/uv

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    FASTEMBED_CACHE_PATH=/opt/fastembed

WORKDIR /module

# Dépendances verrouillées (uv.lock du module)
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen

# Utilisateur non-root créé AVANT le téléchargement du modèle : les fichiers naissent avec
# le bon propriétaire, sans « chown -R » qui recopierait le modèle dans une 2e couche.
ARG UID=1000
RUN useradd --uid ${UID} --create-home app \
 && mkdir -p /opt/fastembed && chown app /opt/fastembed
USER app

# Modèle d'embedding embarqué : aucun téléchargement à l'exécution
ARG EMBEDDING_MODEL=intfloat/multilingual-e5-large
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('${EMBEDDING_MODEL}')"

# Module 4 : modèle lexical BM25 (quelques Ko : listes de mots vides) et rerankers :
# jina-v2 multilingue (défaut) et MiniLM-L-6 (anglais, 20 fois plus petit, pour comparer).
# Couche APRÈS celle d'e5 : le cache de construction du module 3 resservira.
ARG RERANK_MODEL=jinaai/jina-reranker-v2-base-multilingual
RUN python -c "from fastembed import SparseTextEmbedding; SparseTextEmbedding('Qdrant/bm25')" \
 && python -c "from fastembed.rerank.cross_encoder import TextCrossEncoder as T; T('${RERANK_MODEL}'); T('Xenova/ms-marco-MiniLM-L-6-v2')"

# Code et mini-corpus du module
COPY code ./code

# Module 9 : par défaut, l'API HTTP. Les autres rôles (ingestion, bascule) changent la
# commande : même image, même version, partout.
EXPOSE 8000
ENTRYPOINT ["python"]
CMD ["code/api.py"]
