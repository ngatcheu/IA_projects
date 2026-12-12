"""Lab 1 : le bon runbook est-il retrouvé ? (recall@k, sans appel au LLM)

    uv run python code/lab1.py -k 5 --mode rerank
"""

import argparse
from pathlib import Path

import yaml

from acces import ASTREINTE
from retrieval import MODES, SEARCH_MODE, search

GOLDEN = Path(__file__).parent / "lab01.yaml"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("-k", type=int, default=5)
    parser.add_argument("--mode", choices=MODES, default=SEARCH_MODE)
    args = parser.parse_args()

    spec = yaml.safe_load(GOLDEN.read_text(encoding="utf-8"))
    found = 0
    for item in spec["questions"]:
        hits, _ = search(item["question"], args.k, args.mode, utilisateur=ASTREINTE)
        ids = [h.payload["doc_id"] for h in hits]
        rank = ids.index(item["expected"]) + 1 if item["expected"] in ids else None
        found += rank is not None
        mark = f"rang {rank}" if rank else "ABSENT"
        print(f"{item['expected']}  {mark:<8} top1={ids[0]} ({hits[0].score:.2f})  "
              f"{item['question'][:60]}")

    ok = found >= spec["threshold"]
    print(f"\nrecall@{args.k} ({args.mode}) : {found}/{len(spec['questions'])} "
          f"(seuil {spec['threshold']}) -> {'RÉUSSI' if ok else 'ÉCHEC'}")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
