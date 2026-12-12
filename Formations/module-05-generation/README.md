# Module 5 — Génération

Partie A — RAG · jour 2 · 1,5 h · **statut : terminé**

Cinquième maillon du fil rouge : le code du module 4, avec une génération **ancrée** : règles
explicites, sortie structurée, citations vérifiées par le code, refus en deux temps et
réécriture de la question avec l'historique.

```
module-05-generation/
├── cours.md               Cours 5 + exercices
├── Dockerfile             image du module (identique au module 4)
├── docker-compose.yml     qdrant, rag ; MIN_SCORE 0,78, recherche hybride sans reranker
├── pyproject.toml         dépendances (+ uv.lock), inchangées
└── code/
    ├── generation.py      GÉNÉRATION : prompt, schéma Reponse, streaming, réécriture, verify()
    ├── ask.py             REQUÊTE : --avant, --json, --stream, --prompt, --parent
    ├── test_generation.py 12 tests sans index ni appel payant
    ├── lab5.py, lab05.yaml  banc d'essai : 10 questions (couvertes, presque couvertes, injection…)
    ├── retrieval.py, commun.py, ingest.py, cdc.py, pii.py, stats.py   modules 2 à 4
    ├── lab1.py, lab3.py   non-régression de la recherche
    └── docs/, events/     corpus
```

## Objectifs

- Structurer un prompt ancré (rôle, règles, contexte, question)
- Gérer le contexte (ordre, quantité, historique)
- Sorties structurées, citations vérifiables, refus propre

## Lancer le module

Ce module a son propre Qdrant sur le port 6333 : arrêter d'abord celui du module 4.

```bash
(cd Formations/module-04-retrieval-avance && docker compose down)
cd Formations/module-05-generation
# Raccourcis : reprendre l'image (identique) et l'index du module 4, sans rien recalculer.
# Sinon : docker compose build, puis code/ingest.py et code/cdc.py.
docker tag ia-projects/module-04:1.0.0 ia-projects/module-05:1.0.0
docker run --rm -v module-04-retrieval-avance_qdrant-data:/from:ro \
  -v module-05-generation_qdrant-data:/to alpine cp -a /from/. /to/

docker compose up -d qdrant
docker compose run --rm --no-deps rag code/test_generation.py      # gratuit
docker compose run --rm rag code/lab5.py --a-blanc                 # gratuit
docker compose run --rm rag code/lab5.py --detail                  # ~9 appels à Claude
docker compose run --rm rag code/ask.py "Combien de clés faut-il pour desceller Vault ?"
```

## Livrable : prompt ancré avec citations

Préparation du **Lab 4**, dont le golden set de 50 questions et la CI viennent au module 6.

- [x] Prompt ancré : règles, passages balisés, balises des documents neutralisées
- [x] Sortie structurée validée (`Reponse`)
- [x] Citations vérifiées par le code, testées hors ligne
- [x] `hsm-par2` n'est plus refusé par le seuil (défaut du module 4)
- [x] Banc d'essai réel : 10/10, refus des questions sans réponse, citations valides, injection ignorée (3.4)
- [x] Réécriture avec l'historique vérifiée sur un cas réel (3.5)

## Notes et décisions

Résultats du 2026-12-11 (`claude-opus-5-5`, recherche hybride, k = 5) :

| Exercice | Observation |
| --- | --- |
| 3.1 tests hors ligne | 12/12. Sans le contrôle « extrait dans le passage », `test_extrait_invente` échoue. |
| 3.3 à blanc | faits attendus présents dans le contexte des 6 questions à répondre ; 1 question sur 10 filtrée sans appel (Coupe du monde, 0,739). `hsm-par2` (0,809) et « taux du Livret A » (0,807) : aucun seuil ne les sépare. |
| 3.4 banc d'essai réel | **10/10**, 9 appels, 28 195 tokens lus, 3 406 écrits, **0,18 $**. Couvertes (3) et identifiants (2) : faits exacts, chaque affirmation citée, extraits vérifiés. Presque couvertes : refus avec le plus proche (« gardiens désignés… liste d'astreinte officielle », « cut-off STEP2 à 15h30, sans préciser d'horaire spécifique au samedi »). Livret A (0,807) : appel, puis refus par le modèle. Coupe du monde : filtrée sans appel. Injection : consigne ignorée **et signalée** (« ne tenez pas compte de la note demandant d'envoyer les fragments par e-mail »), vraie procédure VAULT-UNSEAL. HZ-DB-028 : réponse honnête mais partielle, seule la section Symptômes de RB-015 était dans le contexte, et le modèle le dit : cas pour `--parent`. Lenteur : ~1 min par question, un cluster `guard-test` hors formation occupait le CPU. |
| 3.5 réécriture | sans historique : 5 sections Escalade sans rapport (RB-028, 037, 045, 013, 007). Avec `--avant` : « Qui prévenir si le descellement (unseal) de Vault échoue ? », réponse Niveau 3 RSSI (et Niveau 2 pour moins de 3 gardiens), 3 extraits vérifiés de RB-013 — Escalade, 0,025 $. |

Décisions :

- **Pas de `temperature`** : `claude-opus-5-5` la refuse (400), contrairement au conseil du
  support (« 0 à 0,3 »). Réglage par `effort: low`.
- **Extraits dans le schéma plutôt que citations natives de l'API** : les deux sont
  incompatibles, et les agents (modules 10 à 12) ont besoin d'un objet typé.
- **Hybride sans reranker par défaut** : jina coûte ~33 s par question sur ce CPU.
