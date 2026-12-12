"""Phase de REQUÊTE (en ligne) : question -> (réécriture) -> recherche -> génération
-> contrôle des citations.

    uv run python code/ask.py "HZ-DB-028 sur svc-sepa, que faire ?"
    uv run python code/ask.py --prompt "..."              # voir le prompt, sans appel payant
    uv run python code/ask.py --avant "Vault est scellé" "Et qui prévenir ?"
"""

import argparse
import json
import os

from qdrant_client import models

from acces import AccesRefuse, Utilisateur, filtre_droits, utilisateur_de_lab, verifier_jeton
from commun import ALIAS, qdrant
from generation import (REFUS, REGLES_JSON, Usage, build_prompt, generate, markers,
                        order_context, rewrite, stream, verify)
from retrieval import MODES, SEARCH_MODE, search

# Filtre GROSSIER, sur le meilleur cosinus dense : écarter le hors sujet évident sans payer
# un appel (« Coupe du monde » : 0,74). Au module 4, 0,82 refusait aussi des identifiants
# bien retrouvés (0,81). Entre les deux, c'est le modèle qui juge, sur le texte (règle 2).
MIN_SCORE = float(os.getenv("MIN_SCORE", "0.78"))


def expand_to_parents(hits: list, utilisateur: Utilisateur, max_docs: int = 2) -> list:
    """Parent-document : remplace les passages trouvés par TOUTES les sections de leurs
    runbooks (au plus max_docs, par ordre de meilleur score), dans l'ordre du document."""
    doc_ids = list(dict.fromkeys(h.payload["doc_id"] for h in hits))[:max_docs]
    parents = []
    for doc_id in doc_ids:
        records, _ = qdrant().scroll(
            ALIAS, limit=100, with_payload=True, with_vectors=False,
            scroll_filter=filtre_droits(utilisateur, [models.FieldCondition(
                key="doc_id", match=models.MatchValue(value=doc_id))]))
        parents += sorted(records, key=lambda r: r.payload.get("position", 0))
    return parents


def retrieve(question: str, k: int, mode: str = SEARCH_MODE, service: str | None = None,
             parent: bool = False, *, utilisateur: Utilisateur) -> tuple[list, float]:
    """Les passages dans l'ordre où le modèle les lira, et la confiance de la recherche."""
    hits, confidence = search(question, k, mode, service, utilisateur=utilisateur)
    # Un runbook entier se lit dans l'ordre ; des passages isolés, meilleurs aux extrémités.
    return (expand_to_parents(hits, utilisateur) if parent else order_context(hits)), confidence


def main() -> None:
    parser = argparse.ArgumentParser(description="RAG d'astreinte, génération ancrée (module 5)")
    parser.add_argument("question")
    parser.add_argument("-k", type=int, default=5, help="nombre de passages (défaut : 5)")
    parser.add_argument("--mode", choices=MODES, default=SEARCH_MODE)
    parser.add_argument("--service", help="limiter la recherche à un service (ex. svc-sepa)")
    parser.add_argument("--parent", action="store_true", help="fournir les runbooks entiers")
    parser.add_argument("--contexte", default=os.getenv("CONTEXTE", "voisins"),
                        choices=["passages", "k10", "voisins", "parent"],
                        help="ce que lit le modèle (défaut : voisins, ADR 0002)")
    parser.add_argument("--avant", action="append", default=[], metavar="QUESTION",
                        help="question précédente de la conversation (répétable)")
    parser.add_argument("--json", action="store_true", help="sortie brute pour une application")
    parser.add_argument("--stream", action="store_true", help="texte au fil de l'eau, sans extraits")
    parser.add_argument("--prompt", action="store_true", help="afficher le prompt sans appeler Claude")
    parser.add_argument("--recherche-seule", action="store_true", help="ne pas appeler Claude")
    # Module 8 : qui demande. En production, le jeton vient de l'en-tête HTTP Authorization.
    parser.add_argument("--jeton", default=os.getenv("JETON"), help="jeton signé (prioritaire)")
    parser.add_argument("--utilisateur", default="alice",
                        help="lab : émettre un jeton pour cet utilisateur (alice, bruno, chloe, david, eve)")
    args = parser.parse_args()
    sans_appel = args.prompt or args.recherche_seule
    if sans_appel and args.avant:
        parser.error("--avant demande un appel au modèle (réécriture de la question)")

    usage = Usage()
    question = rewrite(args.question, args.avant, usage)
    if question != args.question and not args.json:
        print(f"Question réécrite : {question}\n")

    # Module 7 (ADR 0002) : contexte « voisins » par défaut, chaque passage ± une section.
    from variantes import construire_contexte
    try:
        moi = verifier_jeton(args.jeton) if args.jeton else utilisateur_de_lab(args.utilisateur)
        hits, confidence = search(question, 2 * args.k, args.mode, args.service, utilisateur=moi)
    except AccesRefuse as e:
        raise SystemExit(f"Accès refusé : {e}") from None
    hits = construire_contexte("parent" if args.parent else args.contexte, hits, moi)

    if args.prompt:
        print(REGLES_JSON, "\n\n" + build_prompt(question, hits), sep="")
        return
    if args.recherche_seule:
        print(f"Passages (mode {args.mode}, meilleur cosinus dense {confidence:.2f}) :")
        for i, h in enumerate(hits, 1):
            print(f"  [{i}] {h.payload['source']} — {h.payload['section']}")
        return
    if not hits or confidence < MIN_SCORE:
        print(f"{REFUS} (hors sujet : cosinus {confidence:.2f} < {MIN_SCORE}, modèle non appelé)")
        return

    if args.stream:
        texte = stream(question, hits, usage)
        faux = sorted(n for n in markers(texte) if not 1 <= n <= len(hits))
        print("\nSources : " + ", ".join(f"[{n}] {hits[n - 1].payload['source']}"
                                         for n in sorted(markers(texte)) if n not in faux))
        if faux:
            print(f"ATTENTION : passages cités inexistants : {faux}")
        print(f"({usage})")
        return

    rep = generate(question, hits, usage)
    controle = verify(rep, hits)
    if args.json:
        sources = [{"n": i, "source": h.payload["source"], "section": h.payload["section"]}
                   for i, h in enumerate(hits, 1)]
        print(json.dumps({**rep.model_dump(), "citations_verifiees": controle.ok,
                          "problemes": controle.problemes, "sources": sources},
                         ensure_ascii=False, indent=2))
        return
    print(rep.reponse)
    if not rep.refus:
        print(f"\nPreuves ({len(controle.valides)} vérifiées, confiance {rep.confiance}) :")
        for c in controle.valides:
            p = hits[c.passage - 1].payload
            print(f"  [{c.passage}] {p['source']} — {p['section']} : « {c.extrait} »")
    for pb in controle.problemes:
        print(f"  NON VÉRIFIÉ : {pb}")
    print(f"\n({usage})")


if __name__ == "__main__":
    main()
