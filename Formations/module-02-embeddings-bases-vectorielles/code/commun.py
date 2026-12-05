"""Code partagé par ingest.py (phase d'ingestion) et ask.py (phase de requête)."""

import os
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from functools import cache

import yaml
from dotenv import find_dotenv, load_dotenv
from fastembed import TextEmbedding
from qdrant_client import QdrantClient

load_dotenv(find_dotenv(usecwd=True))

DOCS_DIR = Path(__file__).parent / "docs"

QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "intfloat/multilingual-e5-large")
ALIAS = "runbooks"  # nom stable interrogé par ask.py ; pointe sur la collection active

# Espace de noms fixe pour fabriquer des identifiants de points reproductibles.
NAMESPACE = uuid.UUID("3b1f6c9e-2d4a-4e8b-9f17-5a6c7d8e9f01")


@dataclass
class Passage:
    source: str   # fichier d'origine
    section: str  # titre de la section
    text: str
    metadata: dict = field(default_factory=dict)  # en-tête YAML du runbook (id, service, droits...)


def split_front_matter(text: str) -> tuple[dict, str]:
    """Sépare l'en-tête YAML (entre deux lignes '---') du corps Markdown.
    Un fichier sans en-tête renvoie ({}, texte inchangé)."""
    match = re.match(r"\A---\n(.*?)\n---\n", text, re.DOTALL)
    if not match:
        return {}, text
    return yaml.safe_load(match.group(1)) or {}, text[match.end():]


def load_passages(docs_dir: Path = DOCS_DIR) -> list[Passage]:
    """Découpe chaque runbook en sections de niveau 2 (## ...), comme au module 1,
    après avoir mis l'en-tête YAML de côté."""
    passages = []
    for path in sorted(docs_dir.glob("*.md")):
        metadata, body = split_front_matter(path.read_text(encoding="utf-8"))
        title = metadata.get("title") or body.lstrip().splitlines()[0].lstrip("# ").strip()
        for section in re.split(r"(?m)^(?=## )", body)[1:]:
            name = section.splitlines()[0].lstrip("# ").strip()
            passages.append(Passage(path.name, name, f"{title} — {section.strip()}", metadata))
    return passages


def collection_name(model_name: str = EMBEDDING_MODEL) -> str:
    """'sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2'
    -> 'runbooks_emb-paraphrase-multilingual-minilm-l12-v2'"""
    slug = re.sub(r"[^a-z0-9]+", "-", model_name.split("/")[-1].lower()).strip("-")
    return f"{ALIAS}_emb-{slug}"


def point_id(p: Passage) -> str:
    """Même fichier + même section => même identifiant : réindexer écrase, ne duplique pas."""
    return str(uuid.uuid5(NAMESPACE, f"{p.source}#{p.section}"))


@cache
def embedder() -> TextEmbedding:
    """Chargé une seule fois par processus (charger e5-large prend plusieurs secondes)."""
    return TextEmbedding(EMBEDDING_MODEL)


# Les modèles e5 ont été entraînés avec des préfixes distincts pour les questions et les
# documents : sans eux, la qualité de la recherche baisse.
IS_E5 = "e5" in EMBEDDING_MODEL.lower()


def embed_passages(texts: list[str]) -> list[list[float]]:
    """Ingestion : vecteurs des passages."""
    if IS_E5:
        texts = [f"passage: {t}" for t in texts]
    # Un lot est complété (padding) jusqu'à la longueur de son plus long texte : en triant
    # par longueur, chaque lot regroupe des textes de taille voisine et le calcul inutile
    # disparaît. On remet ensuite les vecteurs dans l'ordre d'origine.
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    # Lots de 16 : fastembed traite 256 textes à la fois par défaut, ce qui avec e5-large
    # (512 tokens, 1024 dim.) peut dépasser la mémoire de WSL et tuer le processus.
    vectors = embedder().embed([texts[i] for i in order], batch_size=16)
    result: list = [None] * len(texts)
    for i, v in zip(order, vectors, strict=True):
        result[i] = v.tolist()
    return result


def embed_query(text: str) -> list[float]:
    """Requête : vecteur de la question."""
    if IS_E5:
        text = f"query: {text}"
    return next(iter(embedder().embed([text]))).tolist()


def qdrant() -> QdrantClient:
    return QdrantClient(url=QDRANT_URL)