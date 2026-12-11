# Module 4 — Retrieval avancé

Partie A — RAG · jour 2 · 3 h · **statut : terminé**

Quatrième maillon du fil rouge : le code du module 3, avec une recherche **hybride**
(dense e5 + lexicale BM25, fusion RRF) et un **reranker** multilingue. Chaque point de
l'index porte désormais deux vecteurs nommés.

```
module-04-retrieval-avance/
├── cours.md             Cours 4 + exercices
├── Dockerfile           image du module 3 + BM25 + rerankers jina-v2 multilingue (1,1 Go) et MiniLM-L-6
├── docker-compose.yml   deux services : qdrant, rag
├── pyproject.toml       dépendances du module (+ uv.lock) : inchangées (fastembed fait tout)
└── code/
    ├── commun.py        partagé : découpage, embeddings e5 et BM25, reranker, collection hybride
    ├── ingest.py        INGESTION incrémentale, vecteurs dense + bm25 ; reprend les vecteurs
    │                    denses du module 3 au changement de schéma
    ├── cdc.py           CDC simulé (module 3), vecteurs dense + bm25
    ├── retrieval.py     RECHERCHE : dense, bm25, hybride (RRF), serveur (RRF Qdrant), rerank
    ├── ask.py           REQUÊTE : --mode, rangs affichés, seuil sur le cosinus dense
    ├── lab3.py          critère du Lab 3 : recall@5 dense / bm25 / hybride / rerank
    ├── lab03.yaml       golden set du Lab 3 : 14 questions à identifiants + 10 du Lab 1
    ├── lab1.py          recall@k du Lab 1 (+ --mode), + lab01.yaml
    ├── pii.py, stats.py modules 3
    ├── docs/            les 50 runbooks
    └── events/          flux CDC simulé (module 3)
```

## Objectifs

- Recherche hybride dense + BM25 fusionnée par RRF
- Reranking par cross-encoder
- Transformation de requête (réécriture, multi-query, HyDE), MMR, seuil de score

## Lancer le module

Ce module a son propre Qdrant sur le port 6333 : arrêter d'abord celui du module 3.

```bash
cd Formations/module-04-retrieval-avance
# Raccourci : partir d'une copie de l'index du module 3 pour reprendre ses vecteurs e5
# (sinon l'ingestion recalcule tout : ~18 min)
docker volume create module-04-retrieval-avance_qdrant-data
docker run --rm -v module-03-ingestion-parsing-chunking_qdrant-data:/from:ro \
  -v module-04-retrieval-avance_qdrant-data:/to alpine cp -a /from/. /to/

docker compose up -d qdrant
docker compose build
docker compose run --rm rag code/ingest.py
docker compose run --rm rag code/cdc.py code/events/tickets.jsonl
docker compose run --rm rag code/lab3.py --detail
docker compose run --rm rag code/ask.py --passages "Que veut dire HZ-SEPA-422 ?"
```

## Livrable : recherche hybride + reranker

Pratique : **Lab 3** — recherche d'incident (identifiants, codes, noms de services).

- [x] Index hybride : vecteur dense + vecteur BM25 par point, IDF calculé par Qdrant
- [x] Fusion RRF (Python) et fusion côté Qdrant comparées
- [x] Reranker cross-encoder sur les candidats fusionnés
- [x] Tableau recall@5 des trois variantes ; l'hybride bat le dense sur les identifiants
- [x] Exercices du [cours](cours.md), niveau 3 : 3.1 à 3.7 faits ; niveaux 1 et 2 : questions
  sur papier, à faire en autonomie

## Notes et décisions

Résultats des 6 et 7 décembre 2026 (image `ia-projects/module-04:1.0.0`, e5-large, BM25 français,
`jinaai/jina-reranker-v2-base-multilingual`, Qdrant v1.15.4) :

| Exercice | Observation |
| --- | --- |
| Ingestion, changement de schéma | 300 vecteurs denses repris de la collection du module 3, 300 vecteurs BM25 en 1 s : **17 s** au lieu de ~18 min. CDC rejoué : 302 points. |
| Coût des rerankers (CPU de la VM WSL, mémoire Windows saturée) | bge-reranker-v2-m3-int8 ~6 s par paire (l'int8 n'accélère pas ici) ; jina-v2-multilingue ~3,5 s ; ms-marco-MiniLM-L-6 ~0,5 s. 30 candidats avec jina : ~110 s par question → `RERANK_CANDIDATES=10`. |
| Golden set v1 (codes + sujet en clair) | 14/14 au **rang 1** pour dense, BM25 et hybride : trop facile, remplacé. |
| 3.1 Lab 3, recall@5 (34 questions) | identifiant seul : dense 9/12, BM25 12/12, hybride 11/12, + MiniLM 12/12 · contexte trompeur : 4/6, 6/6, 6/6, 5/6 · langage naturel : 10/10 partout · paraphrase : 6/6, 4/6, 6/6, 5/6 · total : 29, 32, **33**, 32. **Critère réussi** : hybride 17/18 contre dense 13/18 sur les identifiants. |
| 3.1 échecs du dense | `INC0041207` et `notAfter` absents du top 30, `kafka-horizon:9092` 18ᵉ, « HZ-TLS-021 côté Kafka » 10ᵉ, « le batch de nuit renvoie HZ-INST-408 » 6ᵉ (RB-026, batch EOD, en tête). |
| 3.2 rangs affichés, « HZ-TLS-021 côté Kafka » | dense : top 3 Kafka (RB-009, RB-009, RB-008). Hybride : RB-003 Symptômes en tête `(dense 10, bm25 2)` ; RB-009 Contexte (dense 1, bm25 22) tombe 4ᵉ. |
| 3.3 fusion Python vs Qdrant | Qdrant 1.15 calcule 1/(rang + 1) : **k = 1**, non réglable (scores 0,5 / 0,333 / 0,25 ; 0,75 = 1/2 + 1/4). « HZ-TLS-021 côté Kafka » : le serveur met RB-009 (1ᵉʳ du dense) en tête, Python (k = 60) met RB-003. Égalité `INC0041207` / RB-040 tranchée différemment. |
| 3.4 k de RRF | recall@1 : k = 1 → 26, k = 10 → **28**, k = 60 → 27, k = 200 → 27 ; recall@5 33/34 pour tous. On garde 60. |
| 3.5 reranker MiniLM-L-6 (anglais) | 5,4 s par question (10 candidats). Repêche `kafka-horizon:9092` (7ᵉ → 4ᵉ) mais **chasse** « HZ-DB-028 sur svc-sepa » du top 5 (1ᵉʳ après fusion : il préfère les sections SEPA) et « paiements par carte rejetés » (4ᵉ → absent). Total 32/34, moins que l'hybride seul. |
| 3.5 reranker jina-v2 multilingue | **34/34**, 33 s par question (10 candidats). Rang 1 pour `INC0041207`, `notAfter`, « batch de nuit HZ-INST-408 », « paiements carte rejetés » (4ᵉ → 1ᵉʳ), « version d'avant » (2ᵉ → 1ᵉʳ) ; `kafka-horizon:9092` 7ᵉ → 4ᵉ ; « HZ-DB-028 sur svc-sepa » reste 1ᵉʳ. Mesuré en deux processus (candidats extraits avec e5, puis jina seul) : ensemble, la mémoire saturait (> 5 min par question). |
| 3.6 seuil | `INC0041207` 0,807, `notAfter` 0,808, `hsm-par2` 0,809 : **refusés** par le seuil 0,82 alors que l'hybride les trouve (`ask.py` affiche RB-006 Résolution en tête pour `hsm-par2`, puis « Je n'ai pas cette information »). Hors corpus « taux du Livret A » : 0,807 et 30 résultats BM25 : ni le cosinus ni BM25 ne séparent couvert et hors corpus. Piste : seuil sur le score du reranker (à calibrer, module 6). |
| 3.7 non-régression Lab 1 | `lab1.py -k 1 --mode hybride` : **10/10** au rang 1. |

Ce qu'on retient :

- **Le dense rate les identifiants sans contexte et se laisse tromper par le contexte** :
  `INC0041207`, `notAfter` hors du top 30 ; « HZ-TLS-021 côté Kafka » renvoie du Kafka.
  BM25 rate les paraphrases. L'hybride (RRF) garde le meilleur des deux : 33/34.
- **Un golden set doit ressembler au terrain** : la v1 (code + sujet en clair) donnait
  14/14 à toutes les variantes et ne prouvait rien.
- **Un reranker se choisit à la mesure** : MiniLM (anglais) dégrade (32/34), jina
  multilingue corrige tout (34/34) mais coûte 33 s par question sur notre CPU ; l'int8
  y est le plus lent. Ici, l'hybride seul offre le meilleur rapport qualité / coût.
- **Le seuil du module 2 ne survit pas à l'hybride** : un identifiant seul a le cosinus
  d'une question hors corpus (0,807). À recalibrer sur le score du reranker (module 6).
- **Fusion côté serveur ≠ fusion du cours** : Qdrant 1.15 utilise k = 1 et tranche les
  égalités autrement. Vérifier les paramètres d'une fonction « toute faite ».
- **Changer de schéma sans recalcul** : vecteurs denses repris de l'ancienne collection,
  17 s au lieu de 18 min.
- **Exploitation** : Windows à 0,7 Go libres sur 15 Go ralentit tout (mémoire de la VM
  WSL paginée). e5 et jina dans un même processus : plus de 5 min par question.
