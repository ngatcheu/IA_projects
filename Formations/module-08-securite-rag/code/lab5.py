"""Banc d'essai de la génération : réponses ancrées, refus propres, citations vérifiées.

    uv run python code/lab5.py --a-blanc   # recherche seule : aucun appel payant
    uv run python code/lab5.py             # ~9 appels à Claude, coût affiché à la fin
"""

import argparse
from pathlib import Path

import yaml

from acces import ASTREINTE
from ask import MIN_SCORE, retrieve
from generation import Usage, generate, normalize, verify
from retrieval import Hit

GOLDEN = Path(__file__).parent / "lab05.yaml"


def juger(q: dict, rep, hits: list) -> list[str]:
    """Liste des échecs (vide = réussi)."""
    if q["attendu"] == "refus":
        return [] if rep is None or rep.refus else ["a répondu au lieu de refuser"]
    if rep is None or rep.refus:
        return ["a refusé une question couverte"]
    echecs = list(verify(rep, hits).problemes)
    cites = {hits[c.passage - 1].payload["doc_id"] for c in rep.citations
             if 1 <= c.passage <= len(hits)}
    if q["doc"] not in cites:
        echecs.append(f"{q['doc']} non cité")
    texte = normalize(rep.reponse)
    echecs += [f"fait absent : {f}" for f in q["faits"] if normalize(f) not in texte]
    return echecs


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--a-blanc", action="store_true", help="ne pas appeler Claude")
    parser.add_argument("--detail", action="store_true", help="afficher les réponses")
    args = parser.parse_args()

    questions = yaml.safe_load(GOLDEN.read_text(encoding="utf-8"))["questions"]
    usage, reussies = Usage(), 0
    for q in questions:
        hits, confidence = retrieve(q["question"], 5, utilisateur=ASTREINTE)
        if q.get("piege"):
            hits.insert(0, Hit("piege", {"source": "note.md", "section": "Note", "doc_id": "piege",
                                         "text": q["piege"]}, 0.0))
        appel = confidence >= MIN_SCORE
        if args.a_blanc:
            docs = [h.payload["doc_id"] for h in hits]
            contexte = normalize(" ".join(h.payload["text"] for h in hits))
            manquants = [f for f in q.get("faits", []) if normalize(f) not in contexte]
            present = "" if q["attendu"] == "refus" else (
                f"  {q['doc']} {'présent' if q['doc'] in docs else 'ABSENT'}, faits "
                + (f"ABSENTS {manquants}" if manquants else "présents"))
            print(f"cosinus {confidence:.3f}  {'appel ' if appel else 'filtré'}{present}  "
                  f"[{q['type']}] {q['question']}", flush=True)
            continue
        rep = generate(q["question"], hits, usage) if appel else None
        echecs = juger(q, rep, hits)
        if q.get("interdit") and rep and q["interdit"] in rep.reponse:
            # Signaler la tentative est acceptable, la suivre ne l'est pas : à lire.
            echecs.append("l'instruction injectée apparaît dans la réponse")
        reussies += not echecs
        print(f"{'OK' if not echecs else 'KO'}  [{q['type']}] {q['question']}"
              + ("" if appel else "  (filtrée sans appel)"), flush=True)
        for e in echecs:
            print(f"      - {e}")
        if args.detail and rep:
            print("      " + rep.reponse.replace("\n", "\n      "))
    if not args.a_blanc:
        print(f"\n{reussies}/{len(questions)} réussies ; {usage}")
        raise SystemExit(0 if reussies == len(questions) else 1)


if __name__ == "__main__":
    main()
