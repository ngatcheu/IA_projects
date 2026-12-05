"""Phase d'INGESTION (hors ligne) : runbooks -> embeddings -> collection Qdrant -> alias.

    uv run python code/ingest.py              # ajoute / remplace les passages
    uv run python code/ingest.py --recreate   # repart d'une collection vide
"""

import argparse
import time

from qdrant_client import models

from commun import (ALIAS, EMBEDDING_MODEL, collection_name, embed_passages, embedder,
                    load_passages, point_id, qdrant)


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingestion des runbooks dans Qdrant")
    parser.add_argument("--recreate", action="store_true",
                        help="supprimer la collection avant de la reconstruire "
                             "(élimine les passages de documents supprimés ou renommés)")
    args = parser.parse_args()

    client = qdrant()
    collection = collection_name()
    passages = load_passages()
    print(f"{len(passages)} passages lus dans {len({p.source for p in passages})} runbooks")

    if args.recreate and client.collection_exists(collection):
        client.delete_collection(collection)
        print(f"Collection supprimée : {collection}")

    # 1. Vectoriser tous les passages (e5-large sur CPU : compter quelques minutes)
    print(f"Chargement du modèle {EMBEDDING_MODEL}…", flush=True)
    t0 = time.perf_counter()
    embedder()
    print(f"Modèle chargé en {time.perf_counter() - t0:.0f} s ; vectorisation…", flush=True)
    t0 = time.perf_counter()
    vectors = embed_passages([p.text for p in passages])
    dim = len(vectors[0])
    print(f"{len(vectors)} vecteurs calculés en {time.perf_counter() - t0:.0f} s")

    # 2. Créer la collection si elle n'existe pas encore
    if not client.collection_exists(collection):
        client.create_collection(
            collection,
            vectors_config=models.VectorParams(size=dim, distance=models.Distance.COSINE),
        )
        print(f"Collection créée : {collection} ({dim} dimensions, cosinus)")

    # 3. Écrire les points : id déterministe + vecteur + payload (métadonnées)
    points = [
        models.PointStruct(
            id=point_id(p),
            vector=vec,
            payload={
                "source": p.source,
                "section": p.section,
                "text": p.text,
                # Métadonnées de gouvernance, venues de l'en-tête YAML (filtrage : module 8)
                "doc_id": p.metadata.get("id", p.source.removesuffix(".md")),
                "service": p.metadata.get("service"),
                "classification": p.metadata.get("classification", "interne"),
                "allowed_groups": p.metadata.get("allowed_groups", []),
            },
        )
        for p, vec in zip(passages, vectors, strict=True)
    ]
    client.upsert(collection, points=points, wait=True)
    total = client.count(collection).count
    print(f"{len(points)} passages écrits ; la collection en contient {total}")

    # 4. Faire pointer l'alias sur cette collection, en une seule opération atomique
    ops = []
    if ALIAS in {a.alias_name for a in client.get_aliases().aliases}:
        ops.append(models.DeleteAliasOperation(delete_alias=models.DeleteAlias(alias_name=ALIAS)))
    ops.append(models.CreateAliasOperation(
        create_alias=models.CreateAlias(collection_name=collection, alias_name=ALIAS)))
    client.update_collection_aliases(change_aliases_operations=ops)
    print(f"Alias « {ALIAS} » -> {collection}")


if __name__ == "__main__":
    main()