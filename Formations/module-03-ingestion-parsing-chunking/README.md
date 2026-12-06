# Module 3 — Ingestion : parsing, chunking, pipelines

Partie A — RAG · jour 1 · 2,5 h · **statut : terminé**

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
    ├── ingest.py        INGESTION INCRÉMENTALE : hash, suppressions, PII, doublons (3.2, 3.5, 3.7)
    ├── pii.py           masquage e-mail, IBAN, téléphone avant les embeddings (3.5)
    ├── cdc.py           CDC simulé : flux de tickets, versions, pierres tombales (3.6)
    ├── ask.py           REQUÊTE, + --service (module 2) et --parent (3.4)
    ├── stats.py         taille des sections en tokens e5 (3.1)
    ├── lab1.py          recall@k sur le golden set (module 2), + lab01.yaml
    ├── docs/            les 50 runbooks du Lab 1
    └── events/
        └── tickets.jsonl  flux CDC simulé : 8 événements de tickets (rejeu, retard,
                           suppression, données personnelles fictives), exercice 3.6
```

Les corrigés du niveau 3 sont en place (testés avec un Qdrant en mémoire et un faux
modèle) : les exercices consistent à les lire, les lancer et noter les résultats.
`code/state/` (versions du CDC) est généré et ignoré par Git.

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

- [x] Ingestion incrémentale : un runbook inchangé n'est pas revectorisé (3.2)
- [x] Un runbook modifié remplace l'ancien ; un runbook ou une section supprimés disparaissent (3.3)
- [x] Relancer le job ne crée aucun doublon (3.3, 3.6)
- [x] Aucun e-mail ni IBAN dans l'index (3.5)
- [x] Flux de tickets : rejeu, retard et suppression traités sans résurrection (3.6)
- [x] Doublon exact détecté (3.7)
- [x] Parent-document : la section Résolution n'est plus perdue (3.4, vérifié côté
  retrieval ; réponse de Claude avec `--parent` non testée)
- [x] Exercices du [cours](cours.md), niveau 3 : 3.1 à 3.7 faits le 2026-12-06 ;
  niveaux 1 et 2 : questions sur papier, à faire en autonomie

## Ce que le module 4 fera évoluer

- Recherche **hybride** (dense + BM25) pour les identifiants : `INC0041207`,
  `HZ-SEPA-404`, noms de jobs.
- **Reranker** pour réordonner les candidats, au lieu d'élargir k ou le contexte.

## Notes et décisions

Résultats du 2026-12-06 (image `ia-projects/module-03:1.0.0`, embeddings
`multilingual-e5-large`, Qdrant v1.15.4) :

| Exercice | Observation |
| --- | --- |
| 3.1 tokens par section (min / médiane / max) | 77 / 180 / 609 ; 13 sections au-delà de 512 (tronquées par e5), toutes Diagnostic ou Résolution (max RB-010 Diagnostic). Identique à la mesure de préparation du cours. |
| 1ʳᵉ ingestion e5-large, lots **triés** par longueur | **1 106 s** (18 min) contre 2 276 s non triés au module 2 : ×2,06. Bilan « ajoutés 50 · points écrits 300 », aucune donnée personnelle masquée. |
| 3.3 bilans successifs | a) inchangés 50, 0 point écrit, **3 s** (modèle non chargé) · b) RB-013 modifié : 6 écrits, 172 s (chargement du modèle compris) · c) RB-035 retiré : 6 retirés, 294 points, 2 s · d) Références de RB-001 supprimée : 5 écrits + 1 retiré, 293 points, 48 s · e) remise en place : ajoutés 1, modifiés 2, 18 écrits, 300 points, 159 s. Conforme au corrigé. |
| 3.4 HZ-SEPA-404 avec et sans `--parent` | k=3 : RB-005 Symptômes (0,86), **le ticket INC0041207** (0,85, versé par le CDC), RB-049 Résolution (0,85) : la Résolution de RB-005 est évincée par le ticket. `--parent` : les 6 sections de RB-005 dans l'ordre + le ticket (max 2 documents, RB-049 écarté) ; prompt de 1 875 à 4 934 caractères (×2,6). CrashLoopBackOff : k=3 sans Diagnostic ni Résolution ; `--parent` donne les 6 sections de RB-001 (prompt ×3). Réponse Claude non testée. |
| 3.5 masquages | RB-051 (temporaire) : 1 EMAIL, 1 IBAN, 2 TEL masqués avant l'embedding ; digest `@sha256`, « 1 000 virements » et « 10 secondes » intacts ; aucun `@` ni `FR76` dans les 302 payloads. Aucun masquage sur les 50 runbooks d'origine. RB-051 retiré ensuite : ses 2 points supprimés. |
| 3.6 flux CDC, 1er et 2e passage | 1er : #1 à #5 appliqués (6 PII masquées au total), #6 rejeu, #7 retard, #8 résurrection : ignorés ; 302 points (INC0041207 en v2, INC0041188). 2e : 8 événements ignorés. `ingest.py` relancé ensuite : inchangés 50, tickets conservés. `lab1.py` : toujours 10/10 à k=1. |
| 3.7 doublon RB-099 | « doublons ignorés 1 · doublon : RB-099 a le même contenu que RB-013 », non indexé. |

Ce qu'on retient :

- **L'ingestion incrémentale change l'économie d'e5-large** : 18 min pour tout
  vectoriser, 3 s pour constater que rien n'a changé, ~1 min par runbook modifié. Le
  hash par document (contenu + métadonnées + version du découpeur) décide seul.
- **Trier les lots par longueur divise le temps par 2** (2 276 s → 1 106 s) : moins de
  padding dans chaque lot.
- **Mesurer avec le vrai tokenizer, sans troncature** : 13 sections dépassent 512 tokens
  et perdent leur fin dans l'embedding, toutes des Diagnostic ou Résolution.
- **Chaque source possède ses points** (`source_system`) : sans ce filtre, `ingest.py`
  aurait supprimé les tickets du CDC comme « documents retirés ».
- **CDC : version par ticket + pierre tombale** : rejeu, retard et résurrection ignorés,
  un 2ᵉ passage n'écrit rien.
- **Masquer avant l'embedding**, sinon la donnée personnelle vit dans le payload et
  dans le vecteur.
- **Mélanger les sources modifie le top k** : le ticket INC0041207 évince la Résolution
  de RB-005. Parent-document la récupère au prix d'un prompt ×2,6 à ×3 ; le module 4
  (reranker, hybride) et le module 8 (filtres par source et par droits) traitent ce
  mélange.
