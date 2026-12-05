# Module 3 — Ingestion : parsing, chunking, pipelines

Partie A — RAG · jour 1 · 2,5 h · **statut : base posée**

Troisième maillon du fil rouge : le code du module 2, que les exercices transforment en
pipeline d'ingestion incrémental (hash par document, suppressions, masquage des données
personnelles, déduplication, CDC simulé sur des tickets).

```
module-03-ingestion-parsing-chunking/
├── cours.md             Cours 3 + exercices
├── Dockerfile           image du module (identique au module 2 : mêmes dépendances, e5-large)
├── docker-compose.yml   deux services : qdrant, rag
├── pyproject.toml       dépendances du module (+ uv.lock)
└── code/
    ├── commun.py        partagé : découpage, en-tête YAML, embeddings e5, client Qdrant
    ├── ingest.py        point de départ = module 2 ; devient incrémental (exercices 3.2, 3.5, 3.7)
    ├── ask.py           point de départ = module 2 ; + option --parent (exercice 3.4)
    ├── docs/            les 50 runbooks du Lab 1
    └── events/
        └── tickets.jsonl  flux CDC simulé : 8 événements de tickets (rejeu, retard,
                           suppression, données personnelles fictives), exercice 3.6
```

À écrire pendant les exercices : `stats.py` (3.1), `pii.py` (3.5), `cdc.py` (3.6).

## Objectifs

- Parser PDF, tableaux, HTML en conservant la structure
- Choisir une stratégie de chunking (taille fixe, structure, parent-document…)
- Ingestion incrémentale, CDC, déduplication, masquage PII, dérive

## Lancer le module

Ce module a son propre Qdrant sur le port 6333 : arrêter d'abord celui du module 2
(`docker compose down` dans son dossier ; son index est conservé dans son volume).

```bash
cd Formations/module-03-ingestion-parsing-chunking
docker compose up -d qdrant
docker compose build                       # rapide : couches partagées avec le module 2
docker compose run --rm rag code/ingest.py
docker compose run --rm rag code/ask.py --passages "Que signifie le code HZ-SEPA-404 et que faire ?"
```

## Livrable : pipeline d'ingestion incrémental

Pratique : **Lab 2**, adapté au corpus disponible (runbooks + flux de tickets).

- [ ] Ingestion incrémentale : un runbook inchangé n'est pas revectorisé (3.2)
- [ ] Un runbook modifié remplace l'ancien ; un runbook ou une section supprimés disparaissent (3.3)
- [ ] Relancer le job ne crée aucun doublon (3.3, 3.6)
- [ ] Aucun e-mail ni IBAN dans l'index (3.5)
- [ ] Flux de tickets : rejeu, retard et suppression traités sans résurrection (3.6)
- [ ] Doublon exact détecté (3.7)
- [ ] Parent-document : la section Résolution n'est plus perdue (3.4)

## Ce que le module 4 fera évoluer

- Recherche **hybride** (dense + BM25) pour les identifiants : `INC0041207`,
  `HZ-SEPA-404`, noms de jobs.
- **Reranker** pour réordonner les candidats, au lieu d'élargir k ou le contexte.

## Notes et décisions

_À remplir pendant les exercices (image `ia-projects/module-03:1.0.0`)._

| Exercice | Observation |
| --- | --- |
| 3.1 tokens par section (min / médiane / max) | |
| 3.3 bilans successifs | |
| 3.4 HZ-SEPA-404 avec et sans `--parent` | |
| 3.5 masquages | |
| 3.6 flux CDC, 1er et 2e passage | |
| 3.7 doublon RB-099 | |
