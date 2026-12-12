"""Variantes de CONTEXTE, du moins cher au plus cher. Toutes partent des mêmes passages
trouvés par la recherche hybride ; elles changent ce que le modèle lit.

    passages  les 5 meilleurs passages, ordonnés (module 5)          référence
    k10       les 10 meilleurs passages                               2x plus de texte
    voisins   chaque passage + la section avant et après dans son runbook
    parent    les 2 premiers runbooks en entier (module 3)

Et une variante CORRECTIVE (esprit CRAG / Self-RAG), dans eval.py --correctif : si le
modèle refuse alors que la recherche était confiante, on relance avec le contexte
« parent ». On ne paie le contexte long que sur les refus.

Mesure gratuite (eval.py --contexte X, sans --generation) : la part des faits attendus
présents dans le contexte, et sa taille. Si le fait n'est pas dans le contexte, aucun
prompt ne le fera apparaître.
"""

from qdrant_client import models

from acces import Utilisateur, filtre_droits
from ask import expand_to_parents
from commun import INDEX, qdrant
from generation import order_context
from retrieval import Hit

STRATEGIES = ["passages", "k10", "voisins", "parent"]
K = 5


def _sections(doc_id: str, utilisateur: Utilisateur) -> list:
    records, _ = qdrant().scroll(
        INDEX, limit=100, with_payload=True, with_vectors=False,
        scroll_filter=filtre_droits(utilisateur, [models.FieldCondition(
            key="doc_id", match=models.MatchValue(value=doc_id))]))
    return sorted(records, key=lambda r: r.payload.get("position", 0))


def voisins(hits: list, utilisateur: Utilisateur) -> list:
    """Chaque passage avec ses sections voisines, dans l'ordre du runbook. Le contexte
    d'une étape (« Diagnostic ») est souvent dans la section suivante (« Résolution »)."""
    cache, vus, contexte = {}, set(), []
    for h in hits:
        doc = h.payload["doc_id"]
        sections = cache.setdefault(doc, _sections(doc, utilisateur))
        pos = h.payload.get("position", 0)
        for s in sections:
            p = s.payload.get("position", 0)
            if abs(p - pos) <= 1 and (doc, p) not in vus:
                vus.add((doc, p))
                contexte.append(Hit(str(s.id), s.payload, 0.0))
    return contexte


def construire_contexte(strategie: str, hits: list, utilisateur: Utilisateur) -> list:
    """hits : le classement de la recherche (au moins 10 passages). Module 8 : les sections
    ajoutées (voisins, parent) passent par le MÊME filtre de droits que la recherche. Un
    runbook pourrait mélanger des sections de droits différents ; chaque requête filtre."""
    if strategie == "passages":
        return order_context(hits[:K])
    if strategie == "k10":
        return order_context(hits[:2 * K])
    if strategie == "voisins":
        return voisins(hits[:K], utilisateur)
    if strategie == "parent":
        return [Hit(str(r.id), r.payload, 0.0) for r in expand_to_parents(hits[:K], utilisateur)]
    raise SystemExit(f"contexte inconnu : {strategie} (choix : {', '.join(STRATEGIES)})")


def taille(contexte: list) -> int:
    """Caractères lus par le modèle (en français, ~4 caractères par token)."""
    return sum(len(h.payload["text"]) for h in contexte)
