# Module 2 — Embeddings et bases vectorielles

Partie A — RAG · jour 1 · 2,5 h · **statut : terminé**

Deuxième maillon du fil rouge : le prototype du module 1, avec un meilleur modèle
d'embedding et un index persistant dans Qdrant. Ingestion et requête deviennent deux
scripts séparés.

```
module-02-embeddings-bases-vectorielles/
├── cours.md             Cours 2 + exercices
├── Dockerfile           image du module (Python 3.12, dépendances, modèle e5-large embarqué)
├── docker-compose.yml   deux services : qdrant, rag
├── pyproject.toml       dépendances du module (+ uv.lock)
└── code/
    ├── commun.py        partagé : découpage, en-tête YAML, embeddings e5, client Qdrant
    ├── ingest.py        INGESTION : runbooks -> collection versionnée -> bascule de l'alias
    ├── ask.py           REQUÊTE : question -> alias « runbooks » -> seuil -> Claude
    │                    (+ option --service, exercice 3.7)
    ├── lab1.py          critère du Lab 1 : recall@k sur le golden set, sans appel au LLM (3.6)
    ├── lab01.yaml       copie du golden set (evals/golden/lab01.yaml)
    └── docs/            corpus du Lab 1 : 50 runbooks de la Banque Horizon (300 sections)
```

## Objectifs

- Choisir un modèle d'embedding multilingue et la similarité
- Comprendre HNSW, IVF, PQ et dimensionner un index
- Choisir la base (pgvector, Qdrant, Milvus, OpenSearch)

## Lancer le module

Depuis ce dossier, dans WSL. La clé API est lue dans `IA_projects/.env`.

```bash
cd Formations/module-02-embeddings-bases-vectorielles
docker compose up -d qdrant              # base vectorielle (tableau de bord : http://localhost:6333/dashboard)
docker compose build                     # une fois (télécharge e5-large, ~2,2 Go)

docker compose run --rm rag code/ingest.py                     # indexer (à relancer quand docs/ change)
docker compose run --rm rag code/ingest.py --recreate          # repartir d'une collection vide

docker compose run --rm rag code/ask.py --recherche-seule "Combien de clés faut-il pour desceller Vault ?"
docker compose run --rm rag code/ask.py --passages "Que signifie le code HZ-SEPA-404 et que faire ?"
```

Le dossier `code/` est monté dans le conteneur : une modification des scripts est prise
en compte sans reconstruire l'image. L'index vit dans le volume `qdrant-data` : il survit
à `docker compose down` (pas à `down -v`).

## Livrable : index interrogeable

- [x] Collection Qdrant versionnée par modèle + alias `runbooks` (bascule bleu-vert)
- [x] Identifiants déterministes : réingérer n'ajoute pas de doublon
- [x] Métadonnées de gouvernance en payload (en-tête YAML des runbooks)
- [x] Modèle multilingue e5-large avec préfixes `query:` / `passage:`, seuil recalibré (0,82)
- [x] Exercices du [cours](cours.md), niveau 3 : 3.1 à 3.7 faits le 2026-12-05 (3.8, ajout d'un runbook, reporté au module 3 : avec l'ingestion incrémentale, il ne coûtera que 6 sections) ; niveaux 1 et 2 : questions sur papier, à faire en autonomie
- [x] Critère du Lab 1, volet retrieval : 10/10 runbooks attendus au rang 1 (`code/lab1.py`, exercice 3.6) ; volet réponse (citation) : `evals/run.py`

## Ce que le module 3 fera évoluer

- Ingestion **incrémentale** : supprimer les points des documents retirés au lieu de
  `--recreate` (exercice 1.5).
- Chunking : découpage par titres réglable, chunks parent-document, et se poser la
  question du titre collé devant chaque section.
- Sources plus variées que le Markdown (parsing).

## Notes et décisions

Résultats du 2026-12-05 (image `ia-projects/module-02:1.0.0`, `claude-opus-5-5`, embeddings `multilingual-e5-large` sauf mention, Qdrant v1.15.4) :

| Exercice | Observation |
| --- | --- |
| Ingestion e5-large (4 cœurs, lots non triés) | chargement 32 s, vectorisation 2 276 s (38 min), 300 points, `indexed_vectors_count` 0 |
| 3.2 « redémarre en boucle », e5 | RB-001 occupe le top 3 (Escalade 0,85, Symptômes 0,84, Diagnostic 0,83) : l'échec du module 1 (MiniLM, RB-001 absent) est corrigé. Avec « CrashLoopBackOff » : top 3 RB-001 aussi (Symptômes 0,89, Escalade 0,89, Contexte 0,88). Dans les deux cas, **Résolution absente du top 3** ; avec le mot exact, Diagnostic sort aussi. |
| 3.2 bis, réponse Claude, « CrashLoopBackOff » | k=3 : réponse honnête mais incomplète (contexte, symptômes, escalade) ; le modèle signale l'absence de diagnostic et de résolution, sans rien inventer. k=6 : les 6 sections de RB-001, réponse complète et citée (`--previous`, OOMKilled 137, `rollout undo`, P2 au-delà de 5 redémarrages). **Résolution arrive 6ᵉ (0,86), derrière Références (0,88)** : les 6 sections tiennent en 0,03 point. |
| 3.3 MiniLM vs e5 (bleu-vert) | MiniLM : chargement 48 s (téléchargement compris), vectorisation **47 s** (lots triés) contre 2 276 s pour e5 (non triés). « redémarre en boucle » : top 3 = RB-013 Vault (0,31 / 0,31 / 0,27), RB-001 absent, refus par le seuil 0,35 ; e5 mettait RB-001 aux 3 places. Bleu-vert : 2 collections, alias sur MiniLM ; `ask.py` avec e5 → `Vector dimension error: expected dim: 384, got 1024` (erreur bruyante, heureusement). Retour arrière par déplacement atomique de l'alias (API `POST /collections/aliases`), sans recalcul : résultats e5 retrouvés à l'identique (0,85 / 0,84 / 0,83). |
| 3.4 `indexed_vectors_count` | 0 pour 300 points (`indexing_threshold` = 10 000 Ko en v1.15, nos vecteurs pèsent 1,2 Mo) : recherche exacte, un échec de retrieval ne vient pas de l'ANN. |
| 3.5 calibrage de `MIN_SCORE` | Hors corpus : Coupe du monde 0,74 · Livret A 0,81 (RB-046) · VPN 0,82 (RB-044, refusé de justesse). Couvertes : Vault 0,86 · HZ-SEPA-404 0,86 · Kafka 0,90. Écart 0,82–0,86 : 0,82 est au bord, 0,84 au milieu (2 centièmes de marge). Calibrage sur 6 questions, à refaire sur le golden set du module 6. |
| 3.6 recall@1 / @3 / @5, e5 | **10/10 au rang 1** (donc aussi @3 et @5), scores du 1ᵉʳ de 0,87 à 0,90 : critère de retrieval du Lab 1 atteint (seuil 8). Le plus faible (0,87) reste au-dessus de 0,84 : un seuil à 0,84 ne refuserait aucune question du golden set. Limite : chaque question nomme son sujet (Vault, Kyverno, PRA…), aucune n'est une paraphrase. |
| 3.6 recall@1 / @3 / @5, MiniLM | @5 : 10/10 ; **@1 : 8/10** (RB-005 derrière RB-004 latence paiements, RB-033 derrière RB-032 fraude suspectée). Scores du 1ᵉʳ 0,44 à 0,79 (Vault à 0,44, proche du seuil 0,35). Le golden set ne départage pas les modèles à k=5 ; la paraphrase, si. |
| 3.7 filtre `--service` | « virements bloqués », k=6 : résultats **identiques** avec ou sans `svc-sepa` (5 sections RB-005 puis RB-049, 0,87 à 0,85) : le filtre n'apporte rien quand le bon service domine déjà. Avec `svc-cartes` : RB-006 (cartes) forcé en tête à **0,83, au-dessus du seuil 0,82** : le filtre restreint les candidats, il ne les rend pas pertinents. Service inexistant : aucun passage, refus propre. `lab1.py` inchangé (10/10 à k=1). |
| 3.8 ajout de RB-051 | reporté au module 3 (ingestion incrémentale). |

Ce qu'on retient :

- **Un meilleur modèle d'embedding corrige la paraphrase** : « redémarre en boucle »
  retrouve RB-001 aux 3 places avec e5 ; MiniLM met Vault en tête et refuse.
- **Mais il ne corrige pas le découpage** : la section Résolution reste hors du top 3
  (6ᵉ sur 6 pour CrashLoopBackOff, derrière Références). À k=3, le modèle le signale
  honnêtement ; à k=6, la réponse est complète. Parade : parent-document (module 3),
  reranker (module 4).
- **Les scores e5 sont tassés** (0,74 à 0,90) : l'écart entre hors corpus (≤ 0,82) et
  couvert (≥ 0,86) ne fait que 4 centièmes. 0,84 serait mieux placé que 0,82 ; à
  calibrer sur le golden set du module 6. Un filtre de payload peut faire passer le seuil
  à un passage hors sujet (0,83 avec `svc-cartes`).
- **Le golden set du Lab 1 est trop facile** : chaque question nomme son sujet, MiniLM
  l'atteint aussi à k=5. Ajouter des paraphrases et des runbooks voisins au module 6.
- **Coût** : e5-large a vectorisé 300 sections en 38 min (lots non triés, 4 cœurs),
  MiniLM en 47 s (lots triés). Choix retenu : e5-large, dont le coût se paie à l'ingestion
  et devient marginal avec l'ingestion incrémentale du module 3.
- **Bleu-vert** : le mélange de modèles donne une erreur de dimension (bruyante, par
  chance) ; le retour arrière est un déplacement atomique de l'alias, instantané.
- **Exploitation** : e5-large a besoin de RAM (≈ 3 Go en vectorisation). Faute de mémoire
  dans la VM WSL, le chargement passait de 32 s à 304 s. fastembed interroge le Hub à
  chaque chargement sans `HF_HUB_OFFLINE=1`.
