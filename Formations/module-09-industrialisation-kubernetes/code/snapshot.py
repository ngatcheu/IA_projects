"""Module 9 : sauvegarde et restauration de l'index (snapshots Qdrant).

Un snapshot contient les points, vecteurs, payloads et index de payload d'une collection.
Restaurer évite de revectoriser (18 minutes sur CPU) : c'est ainsi qu'on amorce un
nouveau cluster, et c'est le TEST de la sauvegarde (une sauvegarde jamais restaurée
n'est pas une sauvegarde).

    python code/snapshot.py exporter /tmp/runbooks.snapshot       # collection servie -> fichier
    QDRANT_URL=http://localhost:6334 python code/snapshot.py importer /tmp/runbooks.snapshot
"""

import argparse
import sys
import time
from pathlib import Path

import httpx
from qdrant_client import QdrantClient

from commun import ALIAS, QDRANT_URL, alias_actuel, basculer_alias


def exporter(fichier: Path) -> None:
    # 5 s par défaut côté client : trop court pour create_snapshot(wait=True) sur une
    # machine chargée (mesuré : timeout pendant que kind tournait à côté).
    client = QdrantClient(url=QDRANT_URL, timeout=600)
    collection = alias_actuel(client)
    if not collection:
        sys.exit(f"Aucune collection derrière l'alias « {ALIAS} »")
    t0 = time.perf_counter()
    snap = client.create_snapshot(collection, wait=True)
    url = f"{QDRANT_URL}/collections/{collection}/snapshots/{snap.name}"
    with httpx.stream("GET", url, timeout=600) as r, fichier.open("wb") as f:
        r.raise_for_status()
        for bloc in r.iter_bytes(1 << 20):
            f.write(bloc)
    client.delete_snapshot(collection, snap.name, wait=True)   # ne pas remplir le disque
    print(f"{collection} ({client.count(collection).count} points) -> {fichier} "
          f"({fichier.stat().st_size / 1e6:.1f} Mo, {time.perf_counter() - t0:.1f} s)")
    # Le nom de la collection voyage avec le fichier : il porte modèle et version.
    fichier.with_suffix(".collection").write_text(collection, encoding="utf-8")


def importer(fichier: Path, collection: str | None) -> None:
    nom = collection or fichier.with_suffix(".collection").read_text(encoding="utf-8").strip()
    t0 = time.perf_counter()
    with fichier.open("rb") as f:
        r = httpx.post(f"{QDRANT_URL}/collections/{nom}/snapshots/upload",
                       params={"priority": "snapshot", "wait": "true"},
                       files={"snapshot": (fichier.name, f)}, timeout=600)
    r.raise_for_status()
    client = QdrantClient(url=QDRANT_URL, timeout=600)
    print(f"{fichier} -> {nom} ({client.count(nom).count} points, "
          f"{time.perf_counter() - t0:.1f} s) sur {QDRANT_URL}")
    if alias_actuel(client) != nom:
        basculer_alias(client, nom)
        print(f"Alias « {ALIAS} » -> {nom}")


def main() -> None:
    p = argparse.ArgumentParser(description="Snapshots de l'index (module 9)")
    p.add_argument("action", choices=["exporter", "importer"])
    p.add_argument("fichier", type=Path)
    p.add_argument("--collection", help="importer : nom de la collection (défaut : celui exporté)")
    args = p.parse_args()
    exporter(args.fichier) if args.action == "exporter" else importer(args.fichier, args.collection)


if __name__ == "__main__":
    main()
