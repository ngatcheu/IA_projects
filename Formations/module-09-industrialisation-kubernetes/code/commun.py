"""Code partagé par ingest.py (phase d'ingestion), cdc.py et retrieval.py (phase de requête)."""

import os
import re
import uuid
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

import yaml
from dotenv import find_dotenv, load_dotenv
from fastembed import SparseTextEmbedding, TextEmbedding
from fastembed.rerank.cross_encoder import TextCrossEncoder
from qdrant_client import QdrantClient, models

load_dotenv(find_dotenv(usecwd=True))

DOCS_DIR = Path(__file__).parent / "docs"

QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "intfloat/multilingual-e5-large")
RERANK_MODEL = os.getenv("RERANK_MODEL", "jinaai/jina-reranker-v2-base-multilingual")
ALIAS = "runbooks"  # nom stable interrogé par ask.py ; pointe sur la collection active
# Module 9 : ce que la phase de requête interroge. Par défaut l'alias ; la bascule
# bleu-vert évalue une collection candidate AVANT de déplacer l'alias (RAG_INDEX=<collection>).
INDEX = os.getenv("RAG_INDEX", ALIAS)
# Module 9 : version de l'index, ajoutée au nom de collection (« v2 » -> ..._hybride_v2).
# Vide : le nom des modules 4 à 8, que la bascule considère comme la version initiale.
INDEX_VERSION = os.getenv("INDEX_VERSION", "")

# Module 4 : chaque point porte DEUX vecteurs nommés, interrogeables séparément.
DENSE = "dense"     # e5-large : le sens (paraphrases, synonymes)
SPARSE = "bm25"     # BM25 : les mots exacts (codes d'erreur, noms de jobs, identifiants)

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


def collection_name(model_name: str = EMBEDDING_MODEL, hybrid: bool = True) -> str:
    """'intfloat/multilingual-e5-large' -> 'runbooks_emb-multilingual-e5-large_hybride'.
    Le schéma de la collection change (vecteurs nommés dense + bm25) : nouveau nom, comme
    pour un changement de modèle. hybrid=False donne le nom du module 3 (vecteur unique)."""
    slug = re.sub(r"[^a-z0-9]+", "-", model_name.split("/")[-1].lower()).strip("-")
    nom = f"{ALIAS}_emb-{slug}" + ("_hybride" if hybrid else "")
    return f"{nom}_{INDEX_VERSION}" if hybrid and INDEX_VERSION else nom


def create_hybrid_collection(client: QdrantClient, collection: str, dim: int) -> None:
    client.create_collection(
        collection,
        vectors_config={DENSE: models.VectorParams(size=dim, distance=models.Distance.COSINE)},
        # IDF calculé par Qdrant sur toute la collection, et tenu à jour à chaque écriture :
        # le modèle BM25 ne fournit que les fréquences des mots dans chaque passage.
        sparse_vectors_config={SPARSE: models.SparseVectorParams(modifier=models.Modifier.IDF)},
    )
    create_payload_indexes(client, collection)


# Module 8 : index de payload sur les champs FILTRÉS. Sans index, Qdrant vérifie la
# condition passage par passage ; avec, il sait d'avance quels passages la remplissent et
# adapte sa recherche (graphe HNSW parcouru en respectant le filtre). Indispensable quand
# le filtre est sélectif (un workspace = une petite partie de l'index).
PAYLOAD_INDEXES = {
    "allowed_groups": models.PayloadSchemaType.KEYWORD,   # filtre de droits (MatchAny)
    "suspect": models.PayloadSchemaType.BOOL,             # passages piégés exclus
    "doc_id": models.PayloadSchemaType.KEYWORD,           # voisins, parent, CDC
    "service": models.PayloadSchemaType.KEYWORD,          # --service
}


def create_payload_indexes(client: QdrantClient, collection: str) -> list[str]:
    """Crée les index manquants ; renvoie leurs noms. Sans effet s'ils existent déjà : à
    appeler aussi sur une collection créée avant ce module."""
    existants = client.get_collection(collection).payload_schema
    crees = []
    for champ, schema in PAYLOAD_INDEXES.items():
        if champ not in existants:
            client.create_payload_index(collection, champ, field_schema=schema, wait=True)
            crees.append(champ)
    return crees


def point_id(p: Passage) -> str:
    """Même fichier + même section => même identifiant : réindexer écrase, ne duplique pas."""
    return str(uuid.uuid5(NAMESPACE, f"{p.source}#{p.section}"))


@cache
def embedder() -> TextEmbedding:
    """Chargé une seule fois par processus (charger e5-large prend plusieurs secondes)."""
    return TextEmbedding(EMBEDDING_MODEL)


@cache
def sparse_embedder() -> SparseTextEmbedding:
    """BM25 : découpage en mots, minuscules, mots vides et racinisation du FRANÇAIS
    (« virements » et « virement » donnent la même racine)."""
    return SparseTextEmbedding("Qdrant/bm25", language="french")


@cache
def reranker() -> TextCrossEncoder:
    """Cross-encoder multilingue : lit la question ET le passage ensemble."""
    return TextCrossEncoder(RERANK_MODEL)


# Les modèles e5 ont été entraînés avec des préfixes distincts pour les questions et les
# documents : sans eux, la qualité de la recherche baisse.
IS_E5 = "e5" in EMBEDDING_MODEL.lower()


def embed_passages(texts: list[str]) -> list[list[float]]:
    """Ingestion : vecteurs denses des passages."""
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
    """Requête : vecteur dense de la question."""
    if IS_E5:
        text = f"query: {text}"
    return next(iter(embedder().embed([text]))).tolist()


def sparse_passages(texts: list[str]) -> list[models.SparseVector]:
    """Ingestion : vecteurs creux BM25 (un indice par racine de mot, son poids BM25)."""
    return [models.SparseVector(indices=e.indices.tolist(), values=e.values.tolist())
            for e in sparse_embedder().embed(texts)]


def sparse_query(text: str) -> models.SparseVector:
    """Requête : les racines de la question, poids 1 (l'IDF est appliqué par Qdrant)."""
    e = next(iter(sparse_embedder().query_embed(text)))
    return models.SparseVector(indices=e.indices.tolist(), values=e.values.tolist())


def qdrant() -> QdrantClient:
    return QdrantClient(url=QDRANT_URL)


# --- Module 9 : alias et bascule bleu-vert ----------------------------------------------

def alias_actuel(client: QdrantClient) -> str | None:
    """La collection servie (celle que vise l'alias), ou None."""
    return {a.alias_name: a.collection_name
            for a in client.get_aliases().aliases}.get(ALIAS)


def basculer_alias(client: QdrantClient, collection: str) -> None:
    """Déplace l'alias en UNE opération : supprimer puis recréer dans la même requête est
    atomique côté Qdrant, aucune requête ne voit un alias absent."""
    ops = []
    if alias_actuel(client):
        ops.append(models.DeleteAliasOperation(delete_alias=models.DeleteAlias(alias_name=ALIAS)))
    ops.append(models.CreateAliasOperation(create_alias=models.CreateAlias(
        collection_name=collection, alias_name=ALIAS)))
    client.update_collection_aliases(change_aliases_operations=ops)
