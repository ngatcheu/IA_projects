"""Phase d'INGESTION INCRÉMENTALE : seuls les runbooks ajoutés, modifiés ou supprimés
sont traités ; relancer le script sans changement ne recalcule rien.

Module 4 : chaque point porte un vecteur dense (e5) et un vecteur creux (BM25). Les
vecteurs denses déjà calculés par le module 3 (même modèle, même contenu) sont repris
de son ancienne collection au lieu d'être recalculés.

    uv run python code/ingest.py              # synchronise l'index avec code/docs/
    uv run python code/ingest.py --recreate   # repart d'une collection vide
    INDEX_VERSION=v2 uv run python code/ingest.py --sans-alias   # module 9 : collection candidate
"""

import argparse
import hashlib
import json
import re
import time
from collections import defaultdict

from qdrant_client import models

from commun import (ALIAS, DENSE, EMBEDDING_MODEL, SPARSE, collection_name,
                    create_hybrid_collection, create_payload_indexes, embed_passages,
                    alias_actuel, basculer_alias, load_passages, point_id, qdrant,
                    sparse_passages)
from injection import detecter
from pii import mask_pii

# À changer dès que le découpage change : tous les hash changent, tout est réindexé.
CHUNKER_VERSION = "sections-h2-v1"
# Ce pipeline ne gère que ses propres points (d'autres sources écrivent dans la collection).
SOURCE_SYSTEM = "runbooks"
def doc_id_of(p) -> str:
    return p.metadata.get("id", p.source.removesuffix(".md"))


def content_hash(passages) -> str:
    """Empreinte d'un document : son texte découpé, ses métadonnées et la version du
    découpage. Un seul caractère modifié change le hash."""
    h = hashlib.sha256(CHUNKER_VERSION.encode())
    h.update(json.dumps(passages[0].metadata, sort_keys=True, default=str).encode())
    for p in passages:
        h.update(p.text.encode())
    return h.hexdigest()


def normalized_hash(passages) -> str:
    """Empreinte du texte seul, normalisé (casse, espaces) : deux documents de même
    contenu ont la même, quels que soient leur nom et leur en-tête."""
    text = " ".join(p.text for p in passages).lower()
    return hashlib.sha256(re.sub(r"\s+", " ", text).strip().encode()).hexdigest()


def indexed_state(client, collection) -> dict[str, dict]:
    """Ce que ce pipeline a déjà écrit dans l'index : doc_id -> {hash, ids des points}.
    Seuls les points de SOURCE_SYSTEM sont lus : les tickets du CDC ne sont pas à nous."""
    state: dict[str, dict] = {}
    if not client.collection_exists(collection):
        return state
    mine = models.Filter(must=[models.FieldCondition(
        key="source_system", match=models.MatchValue(value=SOURCE_SYSTEM))])
    offset = None
    while True:
        points, offset = client.scroll(collection, scroll_filter=mine, limit=256, offset=offset,
                                       with_payload=["doc_id", "content_hash"],
                                       with_vectors=False)
        for pt in points:
            entry = state.setdefault(pt.payload["doc_id"],
                                     {"hash": pt.payload.get("content_hash"), "ids": set()})
            entry["ids"].add(str(pt.id))
        if offset is None:
            return state


def source_dense(client, collection: str) -> str | None:
    """Où reprendre des vecteurs denses déjà calculés par le MÊME modèle. Module 9 : la
    collection servie (une candidate v2 part de la v1) ; sinon celle du module 3."""
    base = collection_name(hybrid=False)   # le nom porte le modèle : même préfixe = même modèle
    servie = alias_actuel(client)
    if servie and servie != collection and servie.startswith(base):
        return servie
    return base if client.collection_exists(base) else None


def reusable_dense(client, batch, source: str | None) -> dict[str, list[float]]:
    """Vecteurs denses d'une autre collection du même modèle, pour les passages dont le
    contenu n'a pas changé : changer le SCHÉMA de l'index (module 4) ou en construire une
    nouvelle version (module 9) ne doit pas coûter 18 minutes de vectorisation. Le hash
    du document et le texte garantissent le même contenu."""
    if not source:
        return {}
    wanted = {point_id(p): (h, text) for _, h, _, p, text in batch}
    ids, found = list(wanted), {}
    for i in range(0, len(ids), 128):
        for pt in client.retrieve(source, ids[i:i + 128], with_payload=["content_hash", "text"],
                                  with_vectors=True):
            h, text = wanted[str(pt.id)]
            if pt.payload.get("content_hash") == h and pt.payload.get("text") == text:
                # vecteur unique (module 3) ou vecteurs nommés (modules 4 et suivants)
                found[str(pt.id)] = pt.vector[DENSE] if isinstance(pt.vector, dict) else pt.vector
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingestion incrémentale des runbooks")
    parser.add_argument("--recreate", action="store_true",
                        help="supprimer la collection avant de la reconstruire")
    parser.add_argument("--sans-alias", action="store_true",
                        help="module 9 : construire sans déplacer l'alias (bascule bleu-vert)")
    args = parser.parse_args()

    client = qdrant()
    collection = collection_name()
    if args.recreate and client.collection_exists(collection):
        client.delete_collection(collection)
        print(f"Collection supprimée : {collection}")

    # 1. Les documents sources, regroupés par runbook
    docs = defaultdict(list)
    for p in load_passages():
        docs[doc_id_of(p)].append(p)

    # 2. Ce que contient l'index
    state = indexed_state(client, collection)

    # 3. Comparer : à écrire (ajouté ou modifié), inchangé, doublon
    to_write, unchanged, duplicates, seen_texts = {}, [], {}, {}
    for doc_id, passages in docs.items():
        norm = normalized_hash(passages)
        if norm in seen_texts:
            duplicates[doc_id] = seen_texts[norm]
            continue
        seen_texts[norm] = doc_id
        h = content_hash(passages)
        if state.get(doc_id, {}).get("hash") == h:
            unchanged.append(doc_id)
        else:
            to_write[doc_id] = (h, passages)
    removed = [d for d in state if d not in docs or d in duplicates]

    # 4. Masquer les données personnelles, puis vectoriser seulement ce qui change
    #    (si rien ne change, le modèle n'est même pas chargé)
    batch, pii_total = [], defaultdict(int)
    for doc_id, (h, passages) in to_write.items():
        for position, p in enumerate(passages):
            text, counts = mask_pii(p.text)
            for label, n in counts.items():
                pii_total[label] += n
            batch.append((doc_id, h, position, p, text))

    stale_ids = set()
    if batch:
        source = source_dense(client, collection)
        reused = reusable_dense(client, batch, source)
        todo = [i for i, (*_, p, _) in enumerate(batch) if point_id(p) not in reused]
        if reused:
            print(f"{len(reused)} vecteurs denses repris de {source}")
        dense = [reused.get(point_id(p)) for *_, p, _ in batch]
        if todo:
            t0 = time.perf_counter()
            print(f"Vectorisation de {len(todo)} passages ({EMBEDDING_MODEL})…", flush=True)
            for i, vec in zip(todo, embed_passages([batch[i][4] for i in todo]), strict=True):
                dense[i] = vec
            print(f"… en {time.perf_counter() - t0:.0f} s")
        t0 = time.perf_counter()
        sparse = sparse_passages([text for *_, text in batch])
        print(f"{len(sparse)} vecteurs BM25 en {time.perf_counter() - t0:.1f} s")
        if not client.collection_exists(collection):
            create_hybrid_collection(client, collection, len(dense[0]))
            print(f"Collection créée : {collection} ({DENSE} {len(dense[0])} dim. + {SPARSE})")
        points = [
            models.PointStruct(
                id=point_id(p),
                vector={DENSE: vec, SPARSE: sp},
                payload={
                    "source": p.source,
                    "section": p.section,
                    "text": text,
                    "position": position,          # ordre des sections (parent-document)
                    "doc_id": doc_id,
                    "source_system": SOURCE_SYSTEM,
                    "service": p.metadata.get("service"),
                    "classification": p.metadata.get("classification", "interne"),
                    "allowed_groups": p.metadata.get("allowed_groups", []),
                    # Module 8 : motifs d'injection, cherchés dans le texte AVANT masquage
                    "suspect_motifs": (motifs := detecter(p.text)), "suspect": bool(motifs),
                    # Traçabilité : avec quoi ce point a été calculé
                    "content_hash": h,
                    "chunker_version": CHUNKER_VERSION,
                    "embedding_model": EMBEDDING_MODEL,
                },
            )
            for (doc_id, h, position, p, text), vec, sp in zip(batch, dense, sparse, strict=True)
        ]
        client.upsert(collection, points=points, wait=True)
        # Un document modifié peut avoir perdu des sections : supprimer celles qui restent
        written = {str(pt.id) for pt in points}
        for doc_id in to_write:
            stale_ids |= state.get(doc_id, {}).get("ids", set()) - written

    # 5. Supprimer les documents retirés (et les doublons) et les sections disparues
    for doc_id in removed:
        stale_ids |= state[doc_id]["ids"]
    if stale_ids:
        client.delete(collection, points_selector=models.PointIdsList(points=list(stale_ids)),
                      wait=True)

    added = [d for d in to_write if d not in state]
    print(f"ajoutés {len(added)} · modifiés {len(to_write) - len(added)} · "
          f"inchangés {len(unchanged)} · supprimés {len(removed)} · "
          f"doublons ignorés {len(duplicates)} · points écrits {len(batch)} · "
          f"points retirés {len(stale_ids)}")
    for dup, original in duplicates.items():
        print(f"  doublon : {dup} a le même contenu que {original}")
    if pii_total:
        print("  données personnelles masquées : "
              + ", ".join(f"{n} {label}" for label, n in sorted(pii_total.items())))
    if client.collection_exists(collection):
        print(f"La collection contient {client.count(collection).count} points")
        # Module 8 : index de payload des champs filtrés (collections créées avant comprises)
        if crees := create_payload_indexes(client, collection):
            print(f"Index de payload créés : {', '.join(crees)}")

        # 6. Alias. Module 9 : --sans-alias construit la collection candidate SANS la servir ;
        # bascule.py l'évalue sur le golden set, puis déplace l'alias (bleu-vert).
        if args.sans_alias:
            print(f"Alias inchangé (--sans-alias) : évaluer puis basculer avec bascule.py {collection}")
        elif (avant := alias_actuel(client)) != collection:
            basculer_alias(client, collection)
            print(f"Alias « {ALIAS} » -> {collection}" + (f" (avant : {avant})" if avant else ""))


if __name__ == "__main__":
    main()
