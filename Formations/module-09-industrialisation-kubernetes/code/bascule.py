"""Module 9 : bascule bleu-vert de l'index. La nouvelle collection (vert) est construite à
côté de celle qui sert (bleu), évaluée sur le golden set, puis l'alias est déplacé.
L'ancienne collection reste en place : le retour arrière est un simple déplacement d'alias.

    python code/bascule.py                       # état : collections, alias, nombre de points
    python code/bascule.py <collection>          # évaluer la candidate (recherche, gratuit) puis basculer
    python code/bascule.py <collection> --sec    # évaluer seulement, sans basculer
    python code/bascule.py --retour              # revenir à la collection servie avant la dernière bascule

Avant l'évaluation : les points des autres sources (CDC) sont repris de la collection servie,
puis la COUVERTURE est vérifiée (aucun document servi ne doit disparaître sans le vouloir).

Code retour : 0 si l'alias vise la collection voulue, 1 si la candidate échoue
l'évaluation (l'alias ne bouge pas), 2 si la demande est invalide.
"""

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

from commun import ALIAS, alias_actuel, basculer_alias, collection_name, qdrant

# Qdrant ne stocke rien sur un alias : la collection servie avant la dernière bascule est
# notée dans une petite collection de service, sans vecteur, dans la même base.
HISTORIQUE = "_bascules"


def historique(client) -> list[dict]:
    if not client.collection_exists(HISTORIQUE):
        return []
    points, _ = client.scroll(HISTORIQUE, limit=1000, with_payload=True)
    return sorted((p.payload for p in points), key=lambda p: p["quand"])


def noter(client, avant: str | None, apres: str) -> None:
    from qdrant_client import models
    if not client.collection_exists(HISTORIQUE):
        client.create_collection(HISTORIQUE, vectors_config={})
    n = len(historique(client))
    client.upsert(HISTORIQUE, points=[models.PointStruct(
        id=n + 1, vector={}, payload={"quand": time.time(), "avant": avant, "apres": apres})])


def etat(client) -> None:
    servie = alias_actuel(client)
    print(f"Alias « {ALIAS} » -> {servie or '(aucune)'}")
    for c in sorted(c.name for c in client.get_collections().collections):
        if c.startswith(ALIAS):
            marque = "  <- servie" if c == servie else ""
            print(f"  {c:55} {client.count(c).count:5} points{marque}")
    if h := historique(client):
        d = h[-1]
        print(f"Dernière bascule : {d['avant']} -> {d['apres']} "
              f"({time.strftime('%Y-%m-%d %H:%M', time.localtime(d['quand']))})")


def documents(client, collection: str) -> set[tuple[str, str]]:
    """(source_system, doc_id) de chaque document d'une collection."""
    vus, offset = set(), None
    while True:
        points, offset = client.scroll(collection, limit=256, offset=offset,
                                       with_payload=["source_system", "doc_id"], with_vectors=False)
        vus |= {(p.payload.get("source_system", "?"), p.payload.get("doc_id", "?")) for p in points}
        if offset is None:
            return vus


def reprendre_autres_sources(client, servie: str, cible: str) -> int:
    """ingest.py ne reconstruit que SES documents (les runbooks). Les autres sources (tickets
    du CDC) sont recopiées de la collection servie, vecteurs compris : même modèle, donc
    mêmes vecteurs. Avec un autre modèle, il faudrait rejouer le CDC depuis le début."""
    from qdrant_client import models
    if not cible.startswith(collection_name(hybrid=False)) or not servie.startswith(collection_name(hybrid=False)):
        return 0
    autres = models.Filter(must_not=[models.FieldCondition(
        key="source_system", match=models.MatchValue(value="runbooks"))])
    copies, offset = 0, None
    while True:
        points, offset = client.scroll(servie, scroll_filter=autres, limit=128, offset=offset,
                                       with_payload=True, with_vectors=True)
        if points:
            client.upsert(cible, wait=True, points=[models.PointStruct(
                id=p.id, vector=p.vector, payload=p.payload) for p in points])
            copies += len(points)
        if offset is None:
            return copies


def couverture(client, servie: str, cible: str) -> list[tuple[str, str]]:
    """Les documents servis aujourd'hui qui manqueraient après la bascule. Le golden set ne
    les voit pas tous : mesuré, une v2 sans les 4 tickets du CDC tenait tous les seuils."""
    return sorted(documents(client, servie) - documents(client, cible))


def evaluer(collection: str) -> bool:
    """Le golden set sur la CANDIDATE (RAG_INDEX), recherche seule : gratuit et
    déterministe. Les seuils sont ceux d'eval.py ; une régression sur la référence du
    module 8 bloque aussi."""
    reference = Path(__file__).parent / "rapports" / "reference-recherche-m8.json"
    sortie = Path(os.getenv("RAPPORTS", "/tmp")) / f"bascule-{collection}.json"
    cmd = [sys.executable, str(Path(__file__).parent / "eval.py"),
           "--precedent", str(reference), "--sortie", str(sortie)]
    print(f"Évaluation de {collection} :", " ".join(cmd[1:]), flush=True)
    return subprocess.run(cmd, env={**os.environ, "RAG_INDEX": collection}).returncode == 0


def main() -> None:
    p = argparse.ArgumentParser(description="Bascule bleu-vert de l'index (module 9)")
    p.add_argument("collection", nargs="?", help="collection candidate (ex. "
                   f"{collection_name()}_v2)")
    p.add_argument("--sec", action="store_true", help="évaluer sans basculer")
    p.add_argument("--sans-eval", action="store_true",
                   help="basculer sans évaluer (urgence ; à tracer dans l'incident)")
    p.add_argument("--accepter-retraits", action="store_true",
                   help="basculer même si des documents servis manquent (retraits voulus)")
    p.add_argument("--retour", action="store_true", help="revenir à la collection précédente")
    args = p.parse_args()
    client = qdrant()
    servie = alias_actuel(client)

    if args.retour:
        h = historique(client)
        if not h or not h[-1]["avant"]:
            print("Aucune bascule à annuler.")
            sys.exit(2)
        cible = h[-1]["avant"]
        if not client.collection_exists(cible):
            print(f"La collection précédente {cible} n'existe plus : retour impossible.")
            sys.exit(2)
        t0 = time.perf_counter()
        basculer_alias(client, cible)   # pas d'évaluation : elle servait déjà, c'est l'urgence
        noter(client, servie, cible)
        print(f"Retour arrière : « {ALIAS} » -> {cible} (était {servie}) "
              f"en {time.perf_counter() - t0:.2f} s")
        return

    if not args.collection:
        etat(client)
        return
    if not client.collection_exists(args.collection):
        print(f"Collection inconnue : {args.collection}")
        sys.exit(2)
    if args.collection == servie:
        print(f"{args.collection} est déjà servie.")
        return
    if servie and (n := reprendre_autres_sources(client, servie, args.collection)):
        print(f"{n} points d'autres sources (CDC) repris de {servie}")
    if servie and (manquants := couverture(client, servie, args.collection)):
        print(f"ÉCHEC de couverture : {len(manquants)} documents servis absents de la candidate :")
        for source, doc in manquants[:20]:
            print(f"  {source}:{doc}")
        if not args.accepter_retraits:
            print(f"L'alias reste sur {servie} (--accepter-retraits si ces retraits sont voulus).")
            sys.exit(1)
    if not args.sans_eval and not evaluer(args.collection):
        print(f"ÉCHEC de l'évaluation : l'alias reste sur {servie}.")
        sys.exit(1)
    if args.sec:
        print("Évaluation réussie ; --sec : pas de bascule.")
        return
    basculer_alias(client, args.collection)
    noter(client, servie, args.collection)
    print(f"Bascule : « {ALIAS} » -> {args.collection} (était {servie}). "
          f"Retour arrière : python code/bascule.py --retour")


if __name__ == "__main__":
    main()
