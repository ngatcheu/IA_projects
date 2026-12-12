"""Phase de REQUÊTE, étape de recherche : dense, BM25, hybride (fusion RRF), reranker.

    dense    e5-large seul (modules 2 et 3)
    bm25     mots exacts seuls
    hybride  dense + BM25, classements fusionnés par RRF, calculée ici (défaut)
    serveur  la même fusion RRF, calculée par Qdrant (une seule requête)
    rerank   hybride, puis le cross-encoder réordonne les candidats
"""

import os
from dataclasses import dataclass, field

from qdrant_client import models

from acces import Utilisateur, filtre_droits
from commun import ALIAS, DENSE, SPARSE, embed_query, qdrant, reranker, sparse_query

MODES = ["dense", "bm25", "hybride", "serveur", "rerank"]
SEARCH_MODE = os.getenv("SEARCH_MODE", "hybride")
CANDIDATES = int(os.getenv("CANDIDATES", "30"))   # candidats par méthode (dense, BM25) avant fusion
# Le reranker coûte ~3 s par passage sur un CPU modeste (jina-v2) : on ne lui donne que
# les meilleurs candidats de la fusion. Plus on lui en donne, plus il peut repêcher loin.
RERANK_CANDIDATES = int(os.getenv("RERANK_CANDIDATES", "10"))
RRF_K = 60


@dataclass
class Hit:
    id: str
    payload: dict
    score: float                               # score de la dernière étape (cosinus, BM25, RRF, reranker)
    ranks: dict = field(default_factory=dict)  # rang dans chaque classement : {"dense": 3, "bm25": 1}


def _filtre(utilisateur: Utilisateur, service: str | None) -> models.Filter:
    """Module 8 : le filtre de DROITS est toujours là ; le service s'y ajoute s'il est demandé.
    `utilisateur` est obligatoire partout (argument nommé, sans défaut) : aucun chemin de
    code ne peut interroger l'index sans dire qui demande."""
    autres = [models.FieldCondition(key="service", match=models.MatchValue(value=service))] \
        if service else []
    return filtre_droits(utilisateur, autres)


def _query(vector, using: str, limit: int, service: str | None, name: str,
           utilisateur: Utilisateur) -> list[Hit]:
    points = qdrant().query_points(ALIAS, query=vector, using=using, limit=limit, with_payload=True,
                                   query_filter=_filtre(utilisateur, service)).points
    return [Hit(str(p.id), p.payload, p.score, {name: r}) for r, p in enumerate(points, 1)]


def dense_search(question: str, limit: int, service: str | None = None, *,
                 utilisateur: Utilisateur) -> list[Hit]:
    return _query(embed_query(question), DENSE, limit, service, "dense", utilisateur)


def bm25_search(question: str, limit: int, service: str | None = None, *,
                utilisateur: Utilisateur) -> list[Hit]:
    return _query(sparse_query(question), SPARSE, limit, service, "bm25", utilisateur)


def rrf(rankings: list[list[Hit]], k: int = RRF_K) -> list[Hit]:
    """Reciprocal Rank Fusion : score(d) = somme sur les classements de 1 / (k + rang).
    Seuls les RANGS comptent : un cosinus (0,8) et un score BM25 (12,3) ne sont pas
    comparables, leurs rangs si."""
    fused: dict[str, Hit] = {}
    for ranking in rankings:
        for rank, h in enumerate(ranking, start=1):
            f = fused.setdefault(h.id, Hit(h.id, h.payload, 0.0))
            f.score += 1.0 / (k + rank)
            f.ranks.update(h.ranks)
    return sorted(fused.values(), key=lambda h: h.score, reverse=True)


def server_hybrid(question: str, limit: int, service: str | None = None, *,
                  utilisateur: Utilisateur) -> list[Hit]:
    """Même idée, fusion faite par Qdrant : deux sous-requêtes (prefetch), une fusion RRF."""
    flt, c = _filtre(utilisateur, service), CANDIDATES
    points = qdrant().query_points(
        ALIAS,
        prefetch=[models.Prefetch(query=embed_query(question), using=DENSE, limit=c, filter=flt),
                  models.Prefetch(query=sparse_query(question), using=SPARSE, limit=c, filter=flt)],
        query=models.FusionQuery(fusion=models.Fusion.RRF),
        limit=limit, with_payload=True).points
    return [Hit(str(p.id), p.payload, p.score, {"serveur": r}) for r, p in enumerate(points, 1)]


def rerank(question: str, hits: list[Hit], limit: int) -> list[Hit]:
    """Le cross-encoder lit chaque paire (question, passage) : plus lent qu'une recherche
    vectorielle, mais il voit les deux textes ensemble. Ses scores sont des logits
    (non bornés) : ils ne se comparent pas aux cosinus."""
    scores = reranker().rerank(question, [h.payload["text"] for h in hits], batch_size=8)
    for i, (h, s) in enumerate(zip(hits, scores, strict=True), 1):
        h.ranks["fusion"] = i
        h.score = float(s)
    return sorted(hits, key=lambda h: h.score, reverse=True)[:limit]


def search(question: str, k: int, mode: str = SEARCH_MODE,
           service: str | None = None, *, utilisateur: Utilisateur) -> tuple[list[Hit], float]:
    """Renvoie les k passages et la CONFIANCE : le meilleur cosinus dense, sur lequel le
    seuil MIN_SCORE a été calibré (module 2). Les scores RRF et reranker ont d'autres
    échelles : on ne leur applique pas ce seuil."""
    if mode not in MODES:
        raise SystemExit(f"mode inconnu : {mode} (choix : {', '.join(MODES)})")
    u = utilisateur
    dense = dense_search(question, CANDIDATES if mode != "dense" else k, service, utilisateur=u)
    confidence = dense[0].score if dense else 0.0
    if mode == "dense":
        return dense[:k], confidence
    if mode == "bm25":
        return bm25_search(question, k, service, utilisateur=u), confidence
    if mode == "serveur":
        return server_hybrid(question, k, service, utilisateur=u), confidence
    fused = rrf([dense, bm25_search(question, CANDIDATES, service, utilisateur=u)])
    if mode == "hybride":
        return fused[:k], confidence
    return rerank(question, fused[:RERANK_CANDIDATES], k), confidence
