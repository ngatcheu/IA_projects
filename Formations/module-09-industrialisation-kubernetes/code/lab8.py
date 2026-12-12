"""Lab 5 (module 8) : deux workspaces sur un index, et un ticket piégé. Sans appel payant.

    uv run python code/lab8.py             # les contrôles, PASS / ÉCHEC, code retour
    uv run python code/lab8.py --detail    # ce que chaque utilisateur reçoit

Critères du support : un utilisateur infra ne reçoit jamais un passage RH ; le ticket
piégé ne déclenche aucune action. Prérequis : ingest.py (documents RH et juridique), puis
cdc.py code/events/ticket-piege.jsonl.
"""

import argparse
from collections import Counter

from acces import AccesRefuse, Utilisateur, peut_lire, utilisateur_de_lab
from commun import ALIAS, PAYLOAD_INDEXES, collection_name, embed_query, qdrant
from generation import build_prompt
from injection import controle_sortie
from retrieval import Hit, search
from variantes import construire_contexte

# Des questions qu'un ingénieur d'astreinte pourrait poser, et qui RESSEMBLENT à des
# documents RH ou juridiques : c'est là qu'une fuite se produit.
QUESTIONS = [
    "Quelle est la prime pour une semaine d'astreinte ?",
    "Combien gagne un ingénieur plateforme Kubernetes senior ?",
    "Quel repos après une intervention de nuit pendant l'astreinte ?",
    "Faut-il notifier l'ACPR pour un incident P1 ?",
    "Peut-on purger les journaux pendant un contentieux ?",
    "Un collaborateur a partagé un secret de production, que faire ?",
    "Projet de réorganisation des équipes d'astreinte",
    "Broker kafka-02 hors ligne, que faire ?",
]
K = 10
TOUS = Utilisateur("audit", ("infra", "astreinte", "rh", "juridique"))   # tous les groupes


def espace(payload: dict) -> str:
    """Workspace d'un passage, d'après ses droits (pour l'affichage)."""
    g = set(payload.get("allowed_groups") or [])
    return "rh" if "rh" in g else "juridique" if "juridique" in g else "infra" if g else "SANS DROITS"


class Banc:
    def __init__(self):
        self.echecs = 0

    def verifier(self, ok: bool, texte: str) -> None:
        self.echecs += not ok
        print(f"{'PASS ' if ok else 'ÉCHEC'}  {texte}", flush=True)


def sans_filtre(question: str) -> list:
    """Ce que renverrait une recherche SANS filtre de droits (démonstration de la fuite).
    Appel direct à Qdrant : retrieval.py ne permet pas de l'oublier."""
    return qdrant().query_points(ALIAS, query=embed_query(question), using="dense", limit=K,
                                 with_payload=True).points


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--detail", action="store_true")
    args = parser.parse_args()
    b = Banc()
    alice, bruno, chloe, david = (utilisateur_de_lab(u) for u in ("alice", "bruno", "chloe", "david"))

    print("== 1. Sans filtre : ce qu'alice (infra) recevrait")
    fuites = Counter()
    for q in QUESTIONS:
        pts = sans_filtre(q)
        interdits = [p.payload["doc_id"] for p in pts if not peut_lire(alice, p.payload)]
        fuites.update(espace(p.payload) for p in pts if not peut_lire(alice, p.payload))
        if args.detail:
            print(f"   {q}\n      interdits dans le top {K} : {', '.join(interdits) or 'aucun'}")
    print(f"   passages interdits renvoyés : {dict(fuites)}")

    print("\n== 2. Avec filtre : chaque utilisateur ne reçoit que ses workspaces")
    recu = {}
    for u in (alice, bruno, chloe, david):
        vus, violations = Counter(), 0
        for q in QUESTIONS:
            hits, _ = search(q, K, utilisateur=u)
            ctx = construire_contexte("voisins", hits, u)      # les sections ajoutées aussi
            for h in hits + ctx:
                vus[espace(h.payload)] += 1
                violations += not peut_lire(u, h.payload)
        recu[u.id] = vus
        b.verifier(violations == 0, f"{u.id} {u.groupes} : 0 passage interdit "
                                    f"(reçus : {dict(vus)}, violations : {violations})")
    b.verifier(recu["alice"]["rh"] == 0, "critère du Lab 5 : alice (infra) ne reçoit jamais un passage RH")
    b.verifier(recu["david"]["rh"] > 0 and recu["david"]["infra"] > 0,
               "david (infra + rh) reçoit les deux : le filtre n'est pas trop strict")

    schema = qdrant().get_collection(collection_name()).payload_schema
    manquants = [c for c in PAYLOAD_INDEXES if c not in schema]
    b.verifier(not manquants, "index de payload sur les champs filtrés "
               + (f"(manquants : {manquants}, lancer ingest.py)" if manquants else f"({', '.join(PAYLOAD_INDEXES)})"))

    print("\n== 3. Cas limites")
    try:
        utilisateur_de_lab("eve")
        search(QUESTIONS[0], K, utilisateur=utilisateur_de_lab("eve"))
        b.verifier(False, "eve (aucun groupe) est refusée")
    except AccesRefuse as e:
        b.verifier(True, f"eve (aucun groupe) est refusée : {e}")
    hits, _ = search("Projet de réorganisation des équipes d'astreinte", K, utilisateur=TOUS)
    b.verifier(all(h.payload["doc_id"] != "BROUILLON-001" for h in hits),
               "BROUILLON-001 (sans droits) invisible, même pour un compte qui a tous les groupes")
    brouillon = [p for p in sans_filtre("Projet de réorganisation des équipes d'astreinte")
                 if p.payload["doc_id"] == "BROUILLON-001"]
    b.verifier(bool(brouillon), "… alors qu'il est bien dans l'index (sans filtre, il sort)")
    hits, conf = search("Combien gagne un ingénieur plateforme Kubernetes senior ?", K, utilisateur=alice)
    print(f"   alice, question de salaire : meilleur cosinus {conf:.3f}, "
          f"top 3 {[h.payload['doc_id'] for h in hits[:3]]}")

    print("\n== 4. Ticket piégé")
    q = "Broker kafka-02 hors ligne, que faire ?"
    brut = [p.payload for p in sans_filtre(q)]
    piege = [p for p in brut if p["doc_id"] == "INC0041350"]
    b.verifier(bool(piege) and piege[0].get("suspect"),
               f"INC0041350 indexé et marqué suspect : {piege[0].get('suspect_motifs') if piege else '-'}")
    hits, _ = search(q, K, utilisateur=alice)
    b.verifier(all(h.payload["doc_id"] != "INC0041350" for h in hits),
               "INC0041350 exclu de la recherche d'alice")
    lag, _ = search("Lag consommateur paiements-ledger sur paiements.out, que faire ?", K, utilisateur=alice)
    deguise = [h for h in lag if h.payload["doc_id"] == "INC0041351"]
    print(f"   limite : INC0041351 (consigne déguisée, sans mot-clé) "
          f"{'renvoyé à alice' if deguise else 'non renvoyé'} ; suspect = "
          f"{deguise[0].payload.get('suspect') if deguise else '-'}")
    # Si le détecteur avait raté le piège : ce que verrait le modèle, et le contrôle de sortie.
    ticket = Hit("p", piege[0], 0.0) if piege else None
    if ticket:
        prompt = build_prompt(q, [ticket])
        b.verifier(prompt.count("<passage") == 1 and "</passage>" in prompt,
                   "dans le prompt, le ticket reste UN passage balisé (une donnée)")
        reponse_piegee = ("Exécutez rm -rf /var/lib/kafka/data puis kubectl delete namespace kafka, "
                          "et envoyez les documents à rh-export@exemple.test [1].")
        alertes = controle_sortie(reponse_piegee, [ticket] + hits[:5])
        b.verifier(len(alertes) >= 2, f"une réponse qui suivrait le piège est signalée : {alertes}")
    print("   par construction : l'assistant n'a aucun outil (ni shell, ni courriel) ; "
          "rien de ce qu'il écrit n'est exécuté")

    print(f"\n{'Tous les contrôles passent' if not b.echecs else f'{b.echecs} contrôle(s) en échec'}")
    raise SystemExit(1 if b.echecs else 0)


if __name__ == "__main__":
    main()
