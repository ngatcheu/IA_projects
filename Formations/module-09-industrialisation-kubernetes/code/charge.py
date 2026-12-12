"""Module 9 : mesurer l'API comme un client, sur les questions du golden set (gratuit :
/recherche n'appelle pas le modèle). Latence p50 et p95, erreurs, confiance moyenne.

    python code/charge.py                                 # API sur http://localhost:8000
    python code/charge.py --url http://rag-api.rag --utilisateur bruno --n 20
"""

import argparse
import statistics
import time
from pathlib import Path

import httpx
import yaml

from acces import emettre_jeton


def centile(valeurs: list[float], p: float) -> float:
    v = sorted(valeurs)
    return v[min(len(v) - 1, round(p / 100 * (len(v) - 1)))]


def main() -> None:
    p = argparse.ArgumentParser(description="Latence de l'API sur le golden set")
    p.add_argument("--url", default="http://localhost:8000")
    p.add_argument("--utilisateur", default="alice")
    p.add_argument("--n", type=int, default=50, help="nombre de questions")
    args = p.parse_args()

    golden = yaml.safe_load((Path(__file__).parent / "lab04.yaml").read_text(encoding="utf-8"))
    questions = [q["question"] for q in golden["questions"]][:args.n]
    entete = {"Authorization": f"Bearer {emettre_jeton(args.utilisateur)}"}
    durees, erreurs, confiances = [], 0, []
    with httpx.Client(base_url=args.url, headers=entete, timeout=60) as client:
        client.post("/recherche", json={"question": "échauffement"})   # 1re requête hors mesure
        for q in questions:
            t0 = time.perf_counter()
            r = client.post("/recherche", json={"question": q},
                            headers={"X-Request-ID": f"charge-{len(durees) + erreurs:03d}"})
            if r.status_code != 200:
                erreurs += 1
                continue
            durees.append(time.perf_counter() - t0)
            confiances.append(r.json()["confiance"])
    print(f"{len(durees)} requêtes réussies, {erreurs} en erreur ({args.url}, {args.utilisateur})")
    if durees:
        print(f"latence p50 {centile(durees, 50) * 1000:.0f} ms · p95 {centile(durees, 95) * 1000:.0f} ms"
              f" · max {max(durees) * 1000:.0f} ms")
        print(f"confiance moyenne {statistics.mean(confiances):.3f}")


if __name__ == "__main__":
    main()
