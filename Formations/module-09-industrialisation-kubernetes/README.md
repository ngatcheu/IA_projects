# Module 9 — Industrialisation sur Kubernetes

Partie A — RAG · jour 3 · 3 h · **statut : en cours**

Cours : [cours.md](cours.md) · section « Module 9 » du [support de formation](../../fichier_formation.md).

## Objectifs

- Composants et déploiement (ingestion, base vectorielle, API, passerelle)
- Versionnement et bascule bleu-vert des collections
- Observabilité OpenTelemetry, performance, incidents types

## Ce que le module ajoute au module 8

```text
code/
  api.py            API HTTP (FastAPI) : /recherche, /question, sondes /sante et /pret, /metrics,
                    traces OpenTelemetry par étape, identifiant de corrélation X-Request-ID
  bascule.py        bascule bleu-vert : reprise CDC, couverture, golden set, alias, --retour
  snapshot.py       sauvegarde / restauration de l'index (snapshots Qdrant)
  charge.py         latence p50 / p95 de l'API sur les 50 questions du golden set
  jeton.py          émettre un jeton de lab pour appeler l'API
  test_api.py       10 tests hors ligne (identité, sondes, corrélation, entrées)
  commun.py         INDEX (RAG_INDEX) et INDEX_VERSION ; alias_actuel(), basculer_alias()
  ingest.py         --sans-alias ; vecteurs denses repris de la collection servie
deploy/
  base/             Namespace (PSA restricted), ConfigMap, Qdrant (StatefulSet), API
                    (Deployment, Service, PDB, HPA), CronJob d'ingestion, NetworkPolicies
  overlays/lab/     un réplica, image locale (kind)
  flux/rag.yaml     GitRepository + Kustomization Flux (GitOps)
  jobs/bascule.yaml Job ponctuel : construire la v2, l'évaluer, basculer
```

## Lancer le module (Docker Compose)

```bash
(cd Formations/module-08-securite-rag && docker compose stop qdrant)
cd Formations/module-09-industrialisation-kubernetes
docker run --rm -v module-08-securite-rag_qdrant-data:/from:ro \
  -v module-09-industrialisation-kubernetes_qdrant-data:/to alpine cp -a /from/. /to/
docker compose build rag            # nouvelles dépendances : les modèles sont retéléchargés
docker compose up -d qdrant api     # API sur http://localhost:8000/docs (prête en ~35 s)

docker compose run --rm --no-deps rag code/test_api.py
docker compose exec api python code/charge.py                  # latence sur le golden set

# Bascule bleu-vert (sous Git Bash : MSYS_NO_PATHCONV=1 devant)
docker compose run --rm -e INDEX_VERSION=v2 rag code/ingest.py --sans-alias
docker compose run --rm -e RAPPORTS=/tmp rag code/bascule.py runbooks_emb-multilingual-e5-large_hybride_v2
docker compose run --rm rag code/bascule.py --retour
docker compose run --rm rag code/bascule.py                    # état
```

## Déployer sur Kubernetes

```bash
kubectl apply -k deploy/overlays/lab            # ou Flux : kubectl apply -f deploy/flux/rag.yaml
kubectl -n rag create secret generic rag-secrets \
  --from-literal=JETON_SECRET="$(openssl rand -hex 32)"   # + ANTHROPIC_API_KEY pour /question
```

Le Secret n'est jamais dans Git. Voir le [cours](cours.md), section 4, pour l'amorçage de
l'index par snapshot.

## Livrable : Déploiement GitOps (Lab 10, partie RAG)

- [x] API HTTP : identité par jeton, 401 / 403, entrées bornées, sondes, métriques, traces
- [x] Lancée en non-root, système de fichiers en lecture seule : prête en 34 s
- [x] Latence `/recherche` (50 questions) : p50 1,4 s · p95 2,5 s · 0 erreur
- [x] Bascule bleu-vert : v2 construite en 18 s (322 vecteurs repris), évaluée, basculée
- [x] Couverture : v2 sans les 4 tickets CDC passait le golden set ; désormais repris et vérifiés
- [x] Retour arrière : 0,14 s (alias) ; l'API suit l'alias sans redémarrer
- [x] Traces OpenTelemetry vérifiées (collecteur) : recherche 1,02 s, contexte 0,38 s, même trace
- [x] Manifests validés (kubeconform, Kubernetes 1.33) : 16 objets + 2 Flux
- [ ] Déploiement sur un cluster, depuis Git (Flux) ; retour arrière mesuré sur le cluster

## Notes et décisions

- **Index servi = alias** : l'API, l'ingestion et la bascule ne connaissent que `runbooks`.
  `RAG_INDEX` vise une collection candidate pour l'évaluer avant de la servir.
- **Réchauffement** : charger les modèles ne suffit pas ; mesuré, la 1re recherche prenait
  13,6 s (0,9 s ensuite). Le démarrage fait une inférence avant de se déclarer prêt.
- **Couverture avant bascule** : le golden set ne couvre pas tous les documents ; mesuré,
  une v2 sans les tickets CDC tenait tous les seuils. `bascule.py` refuse si un document
  servi manque (sauf `--accepter-retraits`).
- **Historique des bascules** dans la collection `_bascules` (sans vecteur) de Qdrant :
  Qdrant ne garde rien sur un alias, et `--retour` doit savoir où revenir.
- `X-Request-ID` repris seulement s'il est sain (`[A-Za-z0-9._-]{1,64}`) : un en-tête
  libre pourrait injecter de fausses lignes dans le journal JSON.
- Sous Git Bash, `curl -d '{"question": "…é…"}'` envoie un encodage non UTF-8 (400) :
  passer le corps par un fichier (`--data-binary @q.json`).
