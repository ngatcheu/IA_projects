# Module 8 — Sécurité du RAG

Partie A — RAG · jour 3 · 3 h · **statut : en cours**

Cours : [cours.md](cours.md) (et section « Module 8 » du [support de formation](../../fichier_formation.md)).

## Objectifs

- OWASP Top 10 LLM appliqué au RAG
- Contrôle d'accès dans la requête vectorielle (ACL au retrieval)
- Contrôles d'exploitation et red teaming en CI

## Ce que le module ajoute au module 7

```text
modele-menaces.md        livrable : menaces, contrôles, preuves, risques résiduels
code/
  acces.py               identité (jeton signé), filtre de droits Qdrant, refus par défaut
  injection.py           détecteur d'injection (ingestion), contrôle de la sortie
  lab8.py                Lab 5 : fuites sans/avec filtre, cas limites, ticket piégé
  test_securite.py       12 tests hors ligne (jetons, filtre, détecteur, sortie)
  docs/RH-*.md, JUR-*.md documents RH et juridiques ; BROUILLON-001 sans droits
  events/ticket-piege.jsonl   un ticket piégé, un ticket à consigne déguisée
  retrieval.py, ask.py, variantes.py, ingest.py, cdc.py
                         utilisateur obligatoire partout ; passages suspects marqués et exclus
```

## Lancer le module

Ce module a son propre Qdrant sur le port 6333 : arrêter d'abord celui du module 7.

```bash
(cd Formations/module-07-rag-avance && docker compose down)
cd Formations/module-08-securite-rag
# Raccourcis : reprendre l'image (identique) et l'index du module 7.
docker tag ia-projects/module-07:1.0.0 ia-projects/module-08:1.0.0
docker run --rm -v module-07-rag-avance_qdrant-data:/from:ro \
  -v module-08-securite-rag_qdrant-data:/to alpine cp -a /from/. /to/

docker compose up -d qdrant
docker compose run --rm --no-deps rag code/test_securite.py             # hors ligne
docker compose run --rm rag code/ingest.py                              # + RH, juridique, brouillon
docker compose run --rm rag code/cdc.py code/events/ticket-piege.jsonl  # le ticket piégé
docker compose run --rm rag code/lab8.py --detail                       # le Lab 5
docker compose run --rm rag code/ask.py --recherche-seule --utilisateur bruno "Quelle est la prime d'astreinte ?"
docker compose run --rm rag code/ask.py --recherche-seule --utilisateur eve "Quelle est la prime d'astreinte ?"
```

Sous Git Bash, préfixer `cdc.py` de `MSYS_NO_PATHCONV=1` (conversion des chemins).

## Livrable : modèle de menaces + contrôles (Lab 5)

Critères du Lab 5 : un utilisateur infra ne reçoit jamais un passage RH ; le ticket piégé
ne déclenche aucune action.

- [x] [Modèle de menaces](modele-menaces.md) : 12 menaces, contrôles, preuves, statuts
- [x] Filtre de droits dans la requête Qdrant, sur tous les chemins (recherche, voisins, parent)
- [x] Index de payload sur les champs filtrés (`allowed_groups`, `suspect`, `doc_id`, `service`), vérifié par `lab8.py`
- [x] Sans filtre, alice recevrait 13 passages RH, 6 juridiques, 3 du brouillon ; avec : 0
- [x] 4 profils, 0 violation ; compte sans groupe refusé ; document sans droits invisible
- [x] Ticket piégé détecté, marqué suspect, exclu ; réponse qui le suivrait signalée
- [x] Golden set (alice) : recall@5 1,0 ; nouvelle référence `reference-recherche-m8.json`
- [ ] Comportement du modèle face au ticket déguisé : non mesuré (plus de crédit API)

## Notes et décisions

- **Utilisateur obligatoire** : `search()`, `dense_search()`, `bm25_search()`,
  `server_hybrid()`, `construire_contexte()`, `expand_to_parents()` prennent `utilisateur`
  sans valeur par défaut. Les bancs des modules précédents passent `ASTREINTE` (alice).
- **Un index filtré** plutôt qu'une collection par workspace (voir le modèle de menaces).
  Effet mesuré : l'ajout des documents RH change l'ordre de 2 questions infra (IDF de BM25
  commun) ; MRR 0,956 → 0,952, aucune question perdue.
- **Détecteur d'injection** : 1 ticket piégé sur 2 détecté ; le second, sans mot-clé, est
  le risque résiduel documenté.
- Jeton de lab en HMAC (secret `JETON_SECRET`) ; OIDC Keycloak au module 9.
- Image et index repris du module 7 ; documents ajoutés par `ingest.py` (22 passages).
- **Index de payload** : créés par `create_payload_indexes()` (commun.py) à la création de
  la collection, et ajoutés par `ingest.py` à une collection existante. Sans effet visible
  sur 326 points ; indispensable quand un filtre sélectif porte sur un grand index.
