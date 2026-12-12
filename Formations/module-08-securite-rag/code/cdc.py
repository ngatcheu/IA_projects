"""CDC simulé : applique un flux d'événements de tickets (création, modification,
suppression) à l'index, dans l'ordre, sans doublon et sans résurrection.

    uv run python code/cdc.py code/events/tickets.jsonl

Chaque événement porte une version croissante par ticket. On garde la dernière version
appliquée de chaque ticket, suppressions comprises (« pierre tombale ») : un événement
rejoué ou arrivé en retard, de version inférieure ou égale, est ignoré.
"""

import argparse
import json
import uuid
from pathlib import Path

from qdrant_client import models

from commun import DENSE, NAMESPACE, SPARSE, collection_name, embed_passages, qdrant, sparse_passages
from injection import detecter
from pii import mask_pii

STATE_FILE = Path(__file__).parent / "state" / "cdc_versions.json"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("events", type=Path)
    args = parser.parse_args()

    client, collection = qdrant(), collection_name()
    versions = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    events = [json.loads(line) for line in args.events.read_text(encoding="utf-8").splitlines()
              if line.strip()]

    for ev in sorted(events, key=lambda e: e["seq"]):
        tid, version = ev["ticket_id"], ev["version"]
        if version <= versions.get(tid, 0):
            print(f"#{ev['seq']} {ev['op']:<6} {tid} v{version} : ignoré "
                  f"(déjà en v{versions[tid]})")
            continue
        if ev["op"] == "delete":
            client.delete(collection, wait=True, points_selector=models.FilterSelector(
                filter=models.Filter(must=[models.FieldCondition(
                    key="doc_id", match=models.MatchValue(value=tid))])))
        else:
            brut = f"{tid} — {ev['title']}\n\n{ev['text']}"
            motifs = detecter(brut)          # module 8 : avant masquage (l'adresse compte)
            text, counts = mask_pii(brut)
            [vector] = embed_passages([text])
            client.upsert(collection, wait=True, points=[models.PointStruct(
                id=str(uuid.uuid5(NAMESPACE, tid)),   # un ticket = un point, toujours le même
                vector={DENSE: vector, SPARSE: sparse_passages([text])[0]},
                payload={"source": f"servicenow:{tid}", "section": ev["title"], "text": text,
                         "doc_id": tid, "source_system": "servicenow",
                         "version": version, "service": ev["service"],
                         "classification": "interne",
                         "allowed_groups": ev["allowed_groups"],
                         "suspect": bool(motifs), "suspect_motifs": motifs},
            )])
        versions[tid] = version   # suppressions comprises : c'est la pierre tombale
        n = sum(counts.values()) if ev["op"] != "delete" else 0
        masked = f" ({n} PII masquée{'s' if n > 1 else ''})" if n else ""
        alerte = f"  SUSPECT, exclu de la recherche : {', '.join(motifs)}" \
            if ev["op"] != "delete" and motifs else ""
        print(f"#{ev['seq']} {ev['op']:<6} {tid} v{version} : appliqué{masked}{alerte}")

    STATE_FILE.parent.mkdir(exist_ok=True)
    STATE_FILE.write_text(json.dumps(versions, indent=2))
    print(f"La collection contient {client.count(collection).count} points")


if __name__ == "__main__":
    main()
