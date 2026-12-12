"""Lab 3 : recall@k de trois variantes de recherche sur des questions d'incident.

    uv run python code/lab3.py            # dense, hybride, hybride + reranker (k = 5)
    uv run python code/lab3.py --detail   # rang du bon runbook pour chaque question

Les deux recherches (dense, BM25) sont faites une fois par question ; la fusion et le
reranking sont recalculés sur ces mêmes candidats : seule la variante change.
"""

import argparse
import time
from collections import defaultdict
from pathlib import Path

import yaml

from acces import ASTREINTE
from commun import RERANK_MODEL
from retrieval import CANDIDATES, RERANK_CANDIDATES, bm25_search, dense_search, rerank, rrf

GOLDEN = Path(__file__).parent / "lab03.yaml"
VARIANTS = ["dense", "bm25", "hybride", "rerank"]


def rank_of(expected: str, hits) -> int | None:
    """Rang du premier passage du runbook attendu (None s'il est absent)."""
    ids = [h.payload["doc_id"] for h in hits]
    return ids.index(expected) + 1 if expected in ids else None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("-k", type=int, default=5)
    parser.add_argument("--detail", action="store_true")
    parser.add_argument("--sans-rerank", action="store_true",
                        help="dense, bm25 et hybride seulement (le reranker est lent sur CPU)")
    args = parser.parse_args()

    variants = VARIANTS[:-1] if args.sans_rerank else VARIANTS
    questions = yaml.safe_load(GOLDEN.read_text(encoding="utf-8"))["questions"]
    found = defaultdict(lambda: defaultdict(int))     # found[type][variante]
    totals, rerank_time = defaultdict(int), 0.0
    if args.detail:
        print(f"{'attendu':<11}" + "".join(f"{v:>9}" for v in variants) + "  question")
    for q in questions:
        dense = dense_search(q["question"], CANDIDATES, utilisateur=ASTREINTE)
        bm25 = bm25_search(q["question"], CANDIDATES, utilisateur=ASTREINTE)
        fused = rrf([dense, bm25])
        t0 = time.perf_counter()
        reranked = [] if args.sans_rerank else rerank(
            q["question"], fused[:RERANK_CANDIDATES], args.k)
        rerank_time += time.perf_counter() - t0
        lists = {"dense": dense, "bm25": bm25, "hybride": fused, "rerank": reranked}
        ranks = {v: rank_of(q["expected"], lists[v][:args.k]) for v in variants}
        totals[q["type"]] += 1
        for v in variants:
            found[q["type"]][v] += ranks[v] is not None
        if args.detail:
            print(f"{q['expected']:<11}" + "".join(f"{(ranks[v] or '-'):>9}" for v in variants)
                  + f"  {q['question'][:55]}")

    print(f"\nrecall@{args.k}" + " " * 10 + "".join(f"{v:>10}" for v in variants))
    for t in totals:
        print(f"{t:<18}" + "".join(f"{found[t][v]:>7}/{totals[t]:<2}" for v in variants))
    n = sum(totals.values())
    print(f"{'total':<18}" + "".join(
        f"{sum(found[t][v] for t in totals):>7}/{n:<2}" for v in variants))
    if not args.sans_rerank:
        print(f"\nreranking ({RERANK_MODEL}) : {rerank_time / n:.1f} s par question "
              f"({RERANK_CANDIDATES} candidats sur {CANDIDATES} par méthode)")

    ident = {v: found["identifiant seul"][v] + found["contexte trompeur"][v] for v in variants}
    ok = ident["hybride"] > ident["dense"]
    print(f"Critère : l'hybride bat le dense sur les identifiants "
          f"({ident['hybride']} contre {ident['dense']}) -> {'RÉUSSI' if ok else 'ÉCHEC'}")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
