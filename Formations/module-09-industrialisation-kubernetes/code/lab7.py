"""Module 7 : comparer les variantes de contexte SANS appel payant.

    uv run python code/lab7.py            # tableau par variante et par type
    uv run python code/lab7.py --detail   # questions dont un fait manque au contexte

Une recherche par question (golden set du Lab 4) ; les quatre contextes sont construits
sur les mêmes passages. Mesures : part des faits attendus présents dans le contexte (si un
fait n'y est pas, aucun prompt ne le fera apparaître), taille du contexte, et coût
d'entrée estimé (~4 caractères par token, tarif de claude-opus-5-5).
"""

import argparse
import statistics
from collections import defaultdict

from eval import charger
from generation import PRICE_IN, normalize
from acces import ASTREINTE
from retrieval import search
from variantes import STRATEGIES, construire_contexte, taille


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--detail", action="store_true")
    args = parser.parse_args()

    questions = [q for q in charger()["questions"] if q["attendu"] == "reponse" and q["faits"]]
    faits = defaultdict(list)                     # stratégie -> part des faits par question
    tailles = defaultdict(list)
    par_type = defaultdict(lambda: defaultdict(int))
    manques = defaultdict(list)
    for q in questions:
        hits, _ = search(q["question"], 10, utilisateur=ASTREINTE)
        for s in STRATEGIES:
            ctx = construire_contexte(s, hits, ASTREINTE)
            lu = normalize(" ".join(h.payload["text"] for h in ctx))
            part = sum(normalize(f) in lu for f in q["faits"]) / len(q["faits"])
            faits[s].append(part)
            tailles[s].append(taille(ctx))
            par_type[q["type"]][s] += part == 1.0
            if part < 1.0:
                manques[s].append(q["id"])
        print(f"{q['id']}  " + "  ".join(f"{s} {faits[s][-1]:.1f}" for s in STRATEGIES)
              + f"  {q['question']}", flush=True)

    n = len(questions)
    print(f"\n{n} questions couvertes avec faits attendus\n")
    print(f"{'variante':10} {'faits':>7} {'complètes':>10} {'caractères':>11} {'~$ entrée':>10}")
    for s in STRATEGIES:
        car = statistics.mean(tailles[s])
        print(f"{s:10} {statistics.mean(faits[s]):7.3f} {n - len(manques[s]):6}/{n:<3} "
              f"{car:11.0f} {car / 4 * PRICE_IN / 1e6:10.4f}")
    print("\nQuestions complètes par type :")
    for t, v in par_type.items():
        print(f"  {t:17} " + "  ".join(f"{s} {v[s]}" for s in STRATEGIES))
    if args.detail:
        for s in STRATEGIES:
            print(f"\nfait manquant ({s}) : {', '.join(manques[s]) or 'aucun'}")


if __name__ == "__main__":
    main()
